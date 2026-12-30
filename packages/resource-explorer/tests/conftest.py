"""Shared pytest configuration — real (non-mocked) integration test tier.

Neither Resource Explorer nor Egeria Advisor had any real test coverage of
their data-store code before this (both fully mock/manual-script-only) —
migration plan Phase 8 fixes that here. `requires_pgvector`-marked tests need
a live reachable Postgres/pgvector instance; they're auto-skipped (not
errored) when one isn't available, so the rest of the suite stays runnable
with no external services, exactly like every other test in this repo.

Integration tests never touch the real `resource_explorer` schema — that
holds real migrated production data (registry + vectors for the 7 real
projects). Everything here runs against a dedicated, throwaway
`resource_explorer_test` schema, dropped and recreated once per test
session.
"""
from __future__ import annotations

import os
import sys
import tempfile

import pytest

# Under pytest-xdist each worker gets its own registry schema,
# resource_explorer_xdist_<controller pid>_<worker>, wherever the URL settings
# point at `resource_explorer` (CI's service container), so concurrent workers
# and concurrent runs never share one. Created here and dropped at the worker's
# session teardown (fixture `xdist_worker_registry_schema`), only where tests
# really use it; see tests/xdist_registry_schema.py. Done before the imports
# below, because importing the app may build the first registry.
from tests import xdist_registry_schema  # noqa: E402

_XDIST_SCHEMA = xdist_registry_schema.apply(
    os.environ, os.environ.get("PYTEST_XDIST_WORKER", ""), xdist_registry_schema.run_id())

# Fail-closed guard against tests reaching the SHARED registry (incident
# 2026-10-02; see tests/shared_registry_guard.py and
# docs/design-notes/implemented/TEST-SHARED-REGISTRY-GUARD-IMPLEMENTED.md).
# Installed at import, before any probe below opens a connection, at the
# SQLAlchemy/psycopg2 connect choke point so a cached config cannot defeat it.
# Opt-in for a deliberate run: RE_TESTS_ALLOW_SHARED_REGISTRY=1.
from tests import live_egeria_tier, registry_template, shared_registry_guard, tracked_tree_guard

shared_registry_guard.install()
# A fresh SQLite registry file starts as a copy of one schema built per process
# (~170 ms of DDL per fresh registry otherwise); see tests/registry_template.py.
registry_template.install()

# Per-process, NOT a single shared name. The fixture below drops this schema
# CASCADE at session start and teardown, so a fixed name meant any two
# overlapping pytest runs destroyed each other's data mid-test — one session's
# startup DROP wiping the other's tables while it was still using them.
#
# That produced a flake with no stable signature: whichever test happened to be
# touching the schema when the DROP landed failed, so it looked like a different
# problem each time (test_alias_and_group_on_conflict_paths, then
# test_ingest_then_query..., then a fixture ERROR, then
# test_metrics_collector_portability) and passed on every re-run in isolation.
# Reproduced deliberately 2026-08-24 by starting a second run 45s into a full
# suite. CI runs one session so it never saw this; it is a local-development
# failure only, which is the kind that gets dismissed as noise.
_TEST_SCHEMA_PREFIX = "resource_explorer_test"
_TEST_SCHEMA = f"{_TEST_SCHEMA_PREFIX}_{os.getpid()}"


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except (OSError, ProcessLookupError, PermissionError) as exc:
        return isinstance(exc, PermissionError)  # exists, not ours
    return True


def _sweep_orphan_test_schemas(cur) -> list[str]:
    """Drop `<prefix>_<pid>` schemas whose process is gone.

    Per-process names fix the collision but leak on a hard crash, since the
    teardown that would drop them never runs. Swept at session start rather
    than accumulating — and only for dead PIDs, so a concurrent run is never
    the thing being cleaned up. The bare legacy name is included: it predates
    the suffix and cannot belong to a live session.
    """
    cur.execute(
        "SELECT schema_name FROM information_schema.schemata "
        "WHERE schema_name = %s OR schema_name LIKE %s",
        (_TEST_SCHEMA_PREFIX, f"{_TEST_SCHEMA_PREFIX}\_%"),
    )
    dropped = []
    for (name,) in list(cur.fetchall()):
        if name == _TEST_SCHEMA:
            continue
        suffix = name[len(_TEST_SCHEMA_PREFIX) + 1:]
        suffix = suffix.split("_", 1)[0]   # `<pid>_v<n>` per-test scratch schemas
        if name != _TEST_SCHEMA_PREFIX and not suffix.isdigit():
            continue    # not a session schema at all — `..._backup` is someone's
                        # deliberate copy, and destroying data this fixture does
                        # not own is precisely the bug being fixed here
        if suffix.isdigit() and _pid_alive(int(suffix)):
            continue                       # a live concurrent session — leave it
        cur.execute(f'DROP SCHEMA IF EXISTS "{name}" CASCADE')
        dropped.append(name)
    return dropped


def _pgvector_reachable() -> bool:
    try:
        import psycopg2
        from resource_explorer.config import get_config

        cfg = get_config().pgvector
        conn = psycopg2.connect(
            host=cfg.host, port=cfg.port, dbname=cfg.dbname,
            user=cfg.db_user, password=cfg.password, connect_timeout=2,
        )
        conn.close()
        return True
    except Exception:
        return False


def _pg_password_supplied() -> bool:
    """TR-12: there is no built-in password; the Postgres tier needs one supplied (shell or pgvector.env)."""
    try:
        from resource_explorer.config import get_config

        return bool(get_config().pgvector.password)
    except Exception:
        return False


_PG_PASSWORD_SUPPLIED = _pg_password_supplied()
#: TR-12 R1: the skip reason when no password is supplied (never an error).
PG_PASSWORD_SKIP_REASON = "PGVECTOR_PASSWORD not set (TR-12)"
_PGVECTOR_AVAILABLE = _PG_PASSWORD_SUPPLIED and _pgvector_reachable()


# The test suite must never CLAIM rows from the shared registry's run queue.
# `tests/test_process_roles.py` calls `run_worker()` for real, and the worker
# role starts a queue-claim loop — pointed, by default, at the same Postgres
# several sessions and the developer's own running server share. A unit test
# that picked up someone's queued architecture survey and executed it would be
# a genuinely destructive accident, and an intermittent one.
#
# Set here rather than per-test so it cannot be forgotten by the next test that
# starts a worker. The run-queue tests that DO need consumption turn it back on
# for the single call they are asserting about (see test_run_queue.py).
# Enqueueing, reading and reconciling are unaffected — only claiming.
os.environ.setdefault("EXPLORER_RUN_QUEUE_ENABLED", "false")

# RE has no code default for its service account (config.EgeriaConfig.user_id is blank when RE_DAEMON_USER_ID is unset
# and every path that needs it refuses). The tests that act as the daemon get an explicit test account here.
#
# Clearly fake, non-person values, and ONLY when the live tier is off: an env var outranks the package .env
# (pydantic-settings), so setting these under `--live-egeria-reads/-writes` (or RE_LIVE_EGERIA_READS) would hide the
# real service account from the live fixtures. The live tier reads the real .env instead.
def _live_tier_requested() -> bool:
    flag = any(a.startswith("--live-egeria") for a in sys.argv[1:])
    env = os.environ.get("RE_LIVE_EGERIA_READS", "").strip().lower() not in ("", "0", "false", "no")
    return flag or env


if not _live_tier_requested():
    os.environ.setdefault("RE_DAEMON_USER_ID", "re-test-service-account")
    os.environ.setdefault("RE_DAEMON_USER_PASSWORD", "re-test-password")


def _egeria_reachable() -> bool:
    """Same posture as _pgvector_reachable() — a real Egeria platform is an
    external dependency this test suite must run without. Only checks basic
    HTTP reachability (a 401/403 is still "reachable"); the actual
    requires_egeria-marked tests do their own bearer-token auth."""
    try:
        import httpx
        from resource_explorer.config import get_config

        cfg = get_config().egeria
        resp = httpx.get(f"{cfg.platform_url}/servers", timeout=2, verify=False)
        return resp.status_code < 500
    except Exception:
        return False


#: Probed lazily and only when a live tier was opted into (see
#: tests/live_egeria_tier.py): a default run must not contact the platform.
_egeria_probe_cache: list[bool] = []


def _egeria_available() -> bool:
    if not _egeria_probe_cache:
        _egeria_probe_cache.append(_egeria_reachable())
    return _egeria_probe_cache[0]


@pytest.fixture
def mock_egeria_client_connections(monkeypatch):
    """Make every pyegeria client construction fail FAST, instead of the real
    ~30s `check_connection()` handshake `pyegeria.core._base_server_client.
    BaseServerClient.__init__` does synchronously against `cfg.platform_url`
    on every `ProjectManager`/`CollectionManager`/`MetadataExpert`/etc.
    construction.

    Root-caused 2026-09-27, `re/tests-fail-fast-without-egeria`: a cluster of
    ~29 tests across test_investigation_routes.py, test_investigation_
    reclassification.py, test_curate_blueprints_route.py, test_web.py's Curate
    router tests, test_cli_workflow_commands.py's TestCurateCommand and
    test_dependency_support.py::TestAgainstLiveEgeria each took 30 or 60
    seconds (one or two unmocked client constructions) whenever Egeria was
    unreachable — accumulating to ~18.5 minutes of pure dead time, enough on
    its own to push a CI run over its 30-minute job timeout (Slice 21a's run
    36290350357, investigated and found unrelated to that slice's own diff;
    see docs/Backlog.md).

    These tests already inject a stub `project_manager`/`collection_manager`
    at their own call sites (see `_StubPM`/`_StubCM` in
    test_investigation_routes.py) — but `_apply_investigation_marker` and
    similar helper functions construct their OWN `MetadataExpert` (or
    equivalent) directly, bypassing that injection entirely. The Egeria call
    these tests reach is not what any of them actually test (they assert on
    registry state and error message text) — mocking the client boundary
    rather than the many individual call sites is Slice 12/17's own established
    pattern for "this dependency isn't the point of the test."

    Patches the SHARED base class every pyegeria client inherits from
    (`BaseServerClient.check_connection`), not each client class individually
    — a construction site added later automatically gets the same fast-fail
    rather than silently reintroducing this hang. Raises
    `PyegeriaConnectionException` (pyegeria's own real exception for "could
    not connect"), which every call site in `resource_explorer` already
    catches via a broad `except Exception` — mirroring what a genuinely
    fast-refused connection raises, so the test still exercises the SAME
    error-handling path as it does against a real (reachable or refused)
    Egeria, just without the 30s wait when the platform is not merely refused
    but actually unreachable.

    Fixtures/tests that need a REAL platform check use `requires_egeria`
    (auto-skipped by `pytest_collection_modifyitems` above) instead — this
    fixture is for tests where the point is registry/CLI/route behavior with
    Egeria incidentally in the call graph.
    """
    from pyegeria.core._base_server_client import BaseServerClient
    from pyegeria.core._exceptions import PyegeriaConnectionException

    def _fail_fast(self) -> str:
        raise PyegeriaConnectionException()

    monkeypatch.setattr(BaseServerClient, "check_connection", _fail_fast)

# Load the phase-4 live-write fixtures (`live_egeria_write_target` and
# friends) as a plugin so `tests/` doesn't have to import them per-module.
# `tests/` is a package (has __init__.py), so this resolves the same way any
# other `tests.*` import does. See tests/live_egeria_write_fixtures.py for
# what it provides and its own coordination-note docstring.
pytest_plugins = ["tests.live_egeria_write_fixtures"]


def pytest_addoption(parser):
    parser.addoption(
        "--corpus", action="store_true", default=False,
        help="run tests that assert over the live shared registry's actual "
             "contents (skipped by default — a concurrent survey in another "
             "session can turn them red in files nobody touched)",
    )
    parser.addoption(
        "--live-egeria-reads", action="store_true", default=False,
        help="run the live READ tier (requires_egeria / live_egeria) against "
             "the shared dev Egeria platform (or set RE_LIVE_EGERIA_READS=1). "
             "Skipped by default even when Egeria is reachable; run it after "
             "a peer round. Never runs in CI.",
    )
    parser.addoption(
        "--live-egeria-writes", action="store_true", default=False,
        help="ALSO needs RE_LIVE_EGERIA_WRITES_CLEARED=<who>/<UTC time> "
             "naming the peer round, else the tier is skipped. Implies reads. "
             "run tests marked live_egeria_writes, which perform real "
             "catalogue/delete writes against the shared dev Egeria platform "
             "(skipped by default even when Egeria is reachable — this is a "
             "bigger commitment than requires_egeria's read-only reachability "
             "check, and needs live-peer coordination before every run; see "
             "tests/live_egeria_write_fixtures.py)",
    )


def pytest_sessionstart(session):
    """Fingerprint the tracked tree so pytest_sessionfinish can prove the run left it alone."""
    if hasattr(session.config, "workerinput"):  # xdist worker: the controller checks
        return
    session.config._tracked_tree_before = tracked_tree_guard.snapshot()


def pytest_sessionfinish(session, exitstatus):
    if hasattr(session.config, "workerinput"):
        return
    before = getattr(session.config, "_tracked_tree_before", None)
    touched = tracked_tree_guard.changed(before, tracked_tree_guard.snapshot())
    if touched:
        print("\n\nTEST RUN MODIFIED THE WORKING TREE under packages/resource-explorer "
              "(tests must write to tmp_path, never to tracked files):\n  "
              + "\n  ".join(touched))
        session.exitstatus = 1


def pytest_report_header(config):
    """One line naming the live Egeria tier when it is ON: URL and user id only."""
    decision = getattr(config, "_live_egeria_decision", None)
    if decision is None:   # header prints before collection: decide now, same inputs
        decision = live_egeria_tier.decide(
            os.environ,
            reads_flag=config.getoption("--live-egeria-reads"),
            writes_flag=config.getoption("--live-egeria-writes"),
            reachable=_egeria_available,
        )
        config._live_egeria_decision = decision
    if not decision.reads_on:
        return None
    from resource_explorer.config import get_config

    cfg = get_config().egeria
    return live_egeria_tier.banner(decision, cfg.platform_url, cfg.user_id)


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "requires_pgvector: needs a live reachable Postgres/pgvector instance "
        "(auto-skipped when one isn't available)",
    )
    config.addinivalue_line(
        "markers",
        "requires_egeria: the live READ tier. OPT-IN since 2026-10-05: skipped "
        "by default even when Egeria is reachable; run with --live-egeria-reads "
        "(or RE_LIVE_EGERIA_READS=1) after a peer round. Never runs in CI. "
        "Also skipped when the platform is unreachable. Read-only-safe: this "
        "only certifies reachability, never that the test writes anything. A test "
        "that writes to dev Egeria — even throwaway writes — must additionally "
        "carry live_egeria_writes below; requires_egeria alone is not enough "
        "of a gate for that.",
    )
    config.addinivalue_line(
        "markers",
        "anchor_rule_default: run with RE_ANNOTATION_ANCHOR_RULE unset (private findings held), not the "
        "'report' rule every other test runs with (annotation_anchor_rule_is_report)",
    )
    config.addinivalue_line(
        "markers",
        "fresh_registry_schema: build this test's SQLite registries from an empty "
        "file, not from the per-process template (for tests about what "
        "_init_schema does to an empty database; see tests/registry_template.py)",
    )
    config.addinivalue_line(
        "markers",
        "corpus: asserts over whatever the LIVE shared registry happens to "
        "contain (skipped by default; --corpus to run)",
    )
    config.addinivalue_line(
        "markers",
        "live_egeria_writes: performs REAL writes (catalogue, then delete) "
        "against the shared dev Egeria platform. Skipped by default even when "
        "Egeria is reachable — needs --live-egeria-writes AND "
        "RE_LIVE_EGERIA_WRITES_CLEARED=<who>/<UTC time> (non-empty; the flag "
        "alone skips the tier) naming the peer round: another session's done "
        "is a statement about itself, never a clearance from the others; the "
        "peer round is a question to every live peer, and the answer set is "
        "what goes in the variable. Get live-peer coordination first (see tests/live_egeria_write_fixtures.py "
        "and the coordinate-shared-writes skill). Deliberately separate from, "
        "and stricter than, requires_egeria — see that marker's own docstring.",
    )
    config.addinivalue_line(
        "markers",
        "live_egeria: pre-existing, narrower marker used only by "
        "test_dependency_support.py::TestAgainstLiveEgeria — read-only "
        "(queries Egeria technology types), and does its own manual "
        "pytest.skip() rather than being wired into the auto-skip mechanism "
        "below. Registered here only to silence the unknown-marker warning; "
        "left as-is by the phase-4 harness work as a pre-existing, out-of-scope "
        "inconsistency (see PHASE-4-LIVE-HARNESS-IMPLEMENTED.md) rather than "
        "folded into requires_egeria or live_egeria_writes without a separate "
        "decision to do so.",
    )


def _live_egeria_writes_should_skip(egeria_available: bool, flag_enabled: bool) -> bool:
    """Pure gate logic for the `live_egeria_writes` marker — pulled out of
    `pytest_collection_modifyitems` so it can be unit-tested directly (with
    both inputs mocked) without needing a real Egeria or a real pytest run.

    Skip whenever EITHER input says no: unreachable Egeria must never be
    papered over by the flag (that would turn --live-egeria-writes into "try
    to write and get a connection error" instead of a clean skip), and a
    reachable Egeria must never be enough **by itself** (that is exactly the
    gap requires_egeria leaves open — see its docstring in pytest_configure).
    """
    return not (egeria_available and flag_enabled)


#: Set in CI. Auto-skipping is right on a developer laptop with no services
#: running — but it means a CI job whose Postgres service failed to start, or
#: whose credentials are wrong, reports a green suite having silently run none
#: of the integration tier. That is the same blind spot the tier exists to
#: close, one level up: the tests that check production behaviour quietly not
#: running is indistinguishable from them passing.
#:
#: With RE_REQUIRE_POSTGRES=1 an unreachable instance is a hard error instead.
_REQUIRE_POSTGRES = os.environ.get("RE_REQUIRE_POSTGRES", "").strip() not in ("", "0", "false")


def pytest_collection_modifyitems(config, items):
    if _REQUIRE_POSTGRES and not _PGVECTOR_AVAILABLE:
        marked = sum(1 for i in items if "requires_pgvector" in i.keywords)
        why = (PG_PASSWORD_SKIP_REASON + " (source ~/.re-gate/secrets/pgvector.env or export it)"
               if not _PG_PASSWORD_SUPPLIED else "Postgres is not reachable at the configured host:port")
        pytest.exit(
            f"RE_REQUIRE_POSTGRES is set but {why}, so {marked} requires_pgvector test(s) would "
            f"have been silently skipped. Check the service container and the "
            f"PGVECTOR_* environment variables.",
            returncode=1,
        )

    #: Corpus tests assert over whatever the live shared registry HOLDS, not
    #: over fixtures. That is their value — `security_features` rendering as a
    #: bare empty card on 58 of 60 real repos is a fact no fixture would have
    #: produced — and it is also why they cannot run by default now that five
    #: sessions share one Postgres.
    #:
    #: Measured 2026-08-30: a peer session surveying `egeria_workspaces_git`
    #: caught it mid-run, in a state the security-features reader classifies
    #: into none of its three causes, and turned this suite red in a file that
    #: session had never touched. The worktree split partitions FILES; the
    #: registry is still shared, so data contention is untouched by it.
    #:
    #: Skipped rather than deleted, and opt-in rather than removed: run them
    #: with `--corpus` when the corpus is quiet, which is exactly when their
    #: answer means anything.
    skip_corpus = pytest.mark.skip(
        reason="asserts over the live shared registry — run with --corpus when "
               "no other session is surveying"
    )
    run_corpus = config.getoption("--corpus")

    skip_pgvector = pytest.mark.skip(
        reason=PG_PASSWORD_SKIP_REASON if not _PG_PASSWORD_SUPPLIED
        else "pgvector/Postgres not reachable at the configured host:port")
    decision = live_egeria_tier.decide(
        os.environ,
        reads_flag=config.getoption("--live-egeria-reads"),
        writes_flag=config.getoption("--live-egeria-writes"),
        reachable=_egeria_available,
    )
    config._live_egeria_decision = decision
    skip_egeria = pytest.mark.skip(reason=decision.read_skip_reason or "")
    skip_live_writes = pytest.mark.skip(reason=decision.write_skip_reason or "")
    should_skip_live_writes = _live_egeria_writes_should_skip(decision.reads_on, decision.writes_on)

    for item in items:
        if not _PGVECTOR_AVAILABLE and "requires_pgvector" in item.keywords:
            item.add_marker(skip_pgvector)
        if not decision.reads_on and (
                "requires_egeria" in item.keywords or "live_egeria" in item.keywords):
            item.add_marker(skip_egeria)
        if not run_corpus and "corpus" in item.keywords:
            item.add_marker(skip_corpus)
        if should_skip_live_writes and "live_egeria_writes" in item.keywords:
            item.add_marker(skip_live_writes)


@pytest.fixture(scope="session")
def pg_test_schema():
    """The throwaway schema name integration tests write to — created fresh
    (drop-then-create) once per test session, dropped again at teardown."""
    if not _PGVECTOR_AVAILABLE:
        pytest.skip(PG_PASSWORD_SKIP_REASON if not _PG_PASSWORD_SUPPLIED else "pgvector/Postgres not reachable")

    import psycopg2
    from resource_explorer.config import get_config

    cfg = get_config().pgvector
    conn = psycopg2.connect(
        host=cfg.host, port=cfg.port, dbname=cfg.dbname,
        user=cfg.db_user, password=cfg.password,
    )
    conn.autocommit = True
    with conn.cursor() as cur:
        orphans = _sweep_orphan_test_schemas(cur)
        if orphans:
            print(f"\n[conftest] swept {len(orphans)} orphaned test schema(s): "
                  f"{', '.join(orphans)}")
        cur.execute(f'DROP SCHEMA IF EXISTS "{_TEST_SCHEMA}" CASCADE')
        cur.execute(f'CREATE SCHEMA "{_TEST_SCHEMA}"')
    conn.close()

    yield _TEST_SCHEMA

    conn = psycopg2.connect(
        host=cfg.host, port=cfg.port, dbname=cfg.dbname,
        user=cfg.db_user, password=cfg.password,
    )
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(f'DROP SCHEMA IF EXISTS "{_TEST_SCHEMA}" CASCADE')
    conn.close()


@pytest.fixture
def pg_store(pg_test_schema):
    """A PgVectorStore pointed at the throwaway test schema — never the real
    resource_explorer schema."""
    from resource_explorer.vector_store_pg import PgVectorStore

    store = PgVectorStore(schema=pg_test_schema)
    store.connect()
    yield store
    store.disconnect()


@pytest.fixture
def pg_registry(pg_test_schema):
    """A ProjectRegistry backed by the throwaway test schema — uses the
    database_url override (added for this fixture; see registry.py) rather
    than the real config default, so it never touches production data."""
    from resource_explorer.config import get_config
    from resource_explorer.registry import ProjectRegistry

    cfg = get_config().pgvector
    url = (
        f"postgresql://{cfg.db_user}:{cfg.password}@{cfg.host}:{cfg.port}/{cfg.dbname}"
        f"?options=-csearch_path%3D{pg_test_schema}"
    )
    return ProjectRegistry(database_url=url)


# RE requires login as of 2026-09-04 (docs/runtime-architecture-plan.md §4),
# and `LoginRequiredMiddleware` 401s every `/api/` route without a token. The
# ~300 route tests in this suite predate that and are about route behaviour,
# not about authentication — so the gate is off for the suite by default and
# the tests that ARE about it turn it back on for exactly the app object they
# assert against (`test_login_and_identity.py`, which reloads
# `resource_explorer.web.app` under the policy it wants).
#
# The same shape as `EXPLORER_RUN_QUEUE_ENABLED` above, and for the same
# reason: a cross-cutting behaviour that would otherwise have to be defeated,
# identically, in every one of three hundred fixtures. Set at import rather
# than in a fixture because the policy is resolved once, when the middleware is
# constructed at `web/app.py` import — which happens the first time any test
# module imports the app, before any fixture has run.
os.environ.setdefault("EXPLORER_REQUIRE_LOGIN", "false")

# A JWT secret for the whole session, so a test that mints a token and a test
# that verifies one agree. A test that unsets it gets a key
# made and kept in a folder of the test session's own, never in the developer's.
os.environ.setdefault("RE_JWT_SECRET", "resource-explorer-test-secret")
os.environ["TRELLIS_KEY_DIR"] = tempfile.mkdtemp(prefix="re-test-keys-")

# Import the app ONCE, here, before any test has patched anything. Route modules
# bind `get_current_user` by name (`from ..auth import get_current_user`) at their
# FIRST import, and the first import used to happen inside whichever test fixture
# got there first — several of which monkeypatch `resource_explorer.auth.get_current_user`
# just before `from resource_explorer.web.app import app`. The route modules then kept
# that fixture's lambda for the rest of the process (tests/test_curate.py's
# "peterprofile" answered a later test that expected the signed-in "dan").
# Importing here makes every route module bind the real function; a test that
# wants a different caller patches it with monkeypatch, which is undone at teardown.
import resource_explorer.web.app  # noqa: E402,F401


@pytest.fixture(scope="session", autouse=True)
def xdist_worker_registry_schema():
    """Drop this worker's registry schema at session teardown (see the top of this file)."""
    yield _XDIST_SCHEMA
    xdist_registry_schema.teardown(_XDIST_SCHEMA)


@pytest.fixture(scope="session", autouse=True)
def registry_schema_template(tmp_path_factory):
    """Build the per-process registry template before the first test (per xdist worker)."""
    return registry_template.build(tmp_path_factory.mktemp("registry-template"))


@pytest.fixture(autouse=True)
def fresh_registry_schema_marker(request, registry_schema_template):
    """`@pytest.mark.fresh_registry_schema` tests get the original empty-file schema setup."""
    fresh = request.node.get_closest_marker("fresh_registry_schema") is not None
    registry_template.suspended(fresh)
    yield
    registry_template.suspended(False)


@pytest.fixture(autouse=True)
def identity_context_restored_after_each_test():
    """Every test leaves RE's identity ContextVars as it found them.

    `cli.session.activate()` sets `a2a_auth.current_caller` and never resets it: that is right for a CLI process, where
    there is no next request to leak into. A test that runs a CLI command in-process (typer's CliRunner) would otherwise
    leave that person as the caller for the rest of the pytest worker, and a later per-user test (working-set hiding,
    for one) then reads or writes as the wrong person. Found by gate b501: TR-61's login test before test_web's
    TestProjectsRouter gave exactly its 4 failures."""
    from resource_explorer import a2a_auth, egeria_clients

    tokens = [(var, var.set(var.get())) for var in (a2a_auth.current_caller, egeria_clients._acting, egeria_clients._scope)]
    yield
    for var, token in reversed(tokens):
        var.reset(token)


@pytest.fixture(autouse=True)
def report_held_answers_start_empty():
    """`report_held` keeps Egeria's last answer about a report for some seconds: never across tests."""
    mod = sys.modules.get("resource_explorer.report_held")
    if mod is not None:
        mod.forget()
    yield


@pytest.fixture(autouse=True)
def survey_run_rate_window_starts_empty():
    """TR-1's per-user run-POST backstop (`survey_definitions._run_posts`) is process memory. Without this, the
    eleventh run POST of a whole test session would be refused 429 in whichever test sent it."""
    mod = sys.modules.get("resource_explorer.web.routes.survey_definitions")
    if mod is not None:
        mod._run_posts.clear()
    yield


@pytest.fixture(autouse=True)
def api_reference_fetch_workers_finish():
    """After each test, wait for API-reference fetch workers it left running.

    `api_reference.live.fetch_openapi` stops waiting at its deadline but its
    worker thread lives on, holding one of `_FETCH_SLOTS` (a process-wide cap of
    MAX_FETCH_THREADS) until its blocked read or resolver returns. Several tests
    exist to provoke exactly that (test_api_reference_hostile's resolver sleeps
    5 s). The NEXT test in the same process then started with slots held, and
    `TestThreadCap`'s exact counts, or a route answering TOO_BUSY, failed.

    Serially, enough other tests ran in between that the workers had always
    ended; under pytest-xdist (2026-10-29) a worker reached test_api_reference_r3
    seconds after the hostile tests and five tests failed. Each test now leaves
    every slot free, as it found it. Costs nothing when no slot is held.
    """
    yield
    live = sys.modules.get("resource_explorer.api_reference.live")
    if live is None:
        return
    import time

    deadline = time.monotonic() + 15
    while True:
        taken = 0
        while taken < live.MAX_FETCH_THREADS and live._FETCH_SLOTS.acquire(blocking=False):
            taken += 1
        for _ in range(taken):
            live._FETCH_SLOTS.release()
        if taken == live.MAX_FETCH_THREADS or time.monotonic() > deadline:
            return
        time.sleep(0.05)


@pytest.fixture(autouse=True)
def issue_117_block_off_for_legacy_delete_path_tests(request, monkeypatch):
    """The ISSUE-117 hard block (RE_ISSUE_117_BLOCK_OFF) stops every archive and delete RE could
    send to Egeria. The older catalogue tests exercise that frozen path against the fake and keep doing so
    with the switch off; ONLY tests/test_catalogue_issue117_block.py runs with it on (the shipped state)."""
    if request.module.__name__.endswith("test_catalogue_issue117_block"):
        return
    # A lifespan run under TestClient reads the platform's origin once at start: never a live call from a test.
    from resource_explorer import catalogue_gateway as _gw0
    monkeypatch.setattr(_gw0, "read_platform_origin", lambda timeout=3.0: "")
    monkeypatch.setenv("RE_ISSUE_117_BLOCK_OFF", "tests/legacy-delete-path-fixture")
    # The shipped block is lifted for ONE database slug and expires; these older tests use many slugs and bare
    # "clearance" strings, so they keep the old meaning (any non-empty value = off) through this stand-in. The
    # shipped rules are tested, un-stubbed, in tests/test_catalogue_issue117_block.py and nowhere else.
    import os
    from resource_explorer import catalogue_gateway as _gw
    monkeypatch.setattr(_gw, "_shipped_issue_117_blocked", _gw.issue_117_blocked, raising=False)   # for tests that need the real rules
    monkeypatch.setattr(_gw, "issue_117_blocked", lambda slug="", *, scope="": not (os.environ.get(_gw.ISSUE_117_ENV) or "").strip())


@pytest.fixture(scope="session", autouse=True)
def workspace_installed_steps_are_not_installed():
    """The suite's normal state is "no reference step installed", whatever the venv holds.

    Since R19 the reference steps are uv workspace members, so a root `uv sync` installs them (CI syncs only this
    package and has none). Tests that assert a step is absent, or that install one on the fly (tests/
    library_step_install.py), must not depend on which of the two venvs they run in: discovery skips any
    `trellis-step-*` distribution living in the interpreter's own site-packages, and the steps the app attached when it
    was imported (above) are attached again without them. A step a test installs lives under its tmp_path, so it is
    still found.
    """
    import sysconfig
    from pathlib import Path
    from trellis_analytics import discovery

    from resource_explorer.surveyors import survey_step_host

    site = Path(sysconfig.get_paths()["purelib"]).resolve()
    real = discovery._entry_points

    def _without_workspace_steps():
        for group, ep in real():
            dist = getattr(ep, "dist", None)
            path = getattr(dist, "_path", None)
            if dist and (dist.name or "").startswith("trellis-step-") and path and Path(path).resolve().parent == site:
                continue
            yield group, ep

    mp = pytest.MonkeyPatch()
    mp.setattr(discovery, "_entry_points", _without_workspace_steps)
    survey_step_host.refresh("database")
    survey_step_host.refresh("filesystem")
    yield
    mp.undo()


_ephemeral_prefect_settings: dict = {}


@pytest.fixture(autouse=True)
def ephemeral_prefect(monkeypatch):
    """Force Prefect to run flows in-process, ignoring any configured server.

    Prefect's client honours PREFECT_API_URL, and it loads that from `.env`
    itself — so clearing os.environ is not enough, and a checkout whose .env
    points at a Prefect server that is not running fails every Prefect test
    with "Failed to reach API at http://localhost:4200/api/", which says
    nothing about the behaviour under test.

    Found exactly that way on 2026-08-27: the same tests passed in one checkout
    and failed in another, on ambient environment alone. Both the flow tests
    and the older integration tests depended on it.

    This is `autouse` deliberately. It was opt-in until 2026-08-31, via
    `pytestmark = pytest.mark.usefixtures("ephemeral_prefect")` per module — and
    four Prefect-touching modules never opted in (`test_prefect_dispatch`,
    `test_prefect_status_routes`, `test_survey_card_parity`,
    `test_no_silent_success`). A guard that only works when every future module
    remembers to ask for it is the same shape as the orphaned-slug ratchet: it
    reports safety it is not providing. Autouse removes the opt-in step rather
    than asking people to remember it.

    The surviving `pytestmark` lines are redundant now, not wrong; they are left
    so that `git log -S` on them still leads here.

    **The `prefect` import below is load-bearing in a way its position hides.**
    It sits in the fixture body, and autouse means every test in the suite now
    imports Prefect — including the ~2,900 with nothing to do with it. That is
    free today, since `prefect` is a declared dependency and always installed.
    It stops being free in a slimmer environment: a subset run without Prefect
    installed would fail in *every* test rather than only the Prefect ones, and
    the traceback would not obviously point at an autouse fixture. If that ever
    happens, this is why. Raised in review of the autouse change.

    Note what this does NOT fix: an intermittent failure of
    `test_prefect_integration.py::...::test_local_flow_execution_fallback`
    observed once on 2026-08-31 and not reproduced on rerun. The leading
    hypothesis — that a non-opted-in module poisons Prefect's cached client
    first — was tested and falsified: it predicts a deterministic failure under
    `-p no:randomly`, and two fixed-order runs disagreed. See Backlog.
    """
    from prefect.settings import (
        PREFECT_API_URL,
        PREFECT_SERVER_EPHEMERAL_ENABLED,
    )

    for var in ("PREFECT_API_URL", "PREFECT_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    # resource_explorer/__init__.py forces PREFECT_SERVER_EPHEMERAL_ENABLED=false
    # process-wide (2026-09-04 fix for a real leak — see its docstring): 13
    # orphaned `prefect.server.api.server:create_app` subprocess servers were
    # found on this machine, spawned exactly the way this fixture's own docstring
    # describes ("Prefect's client... loads that from `.env`") whenever no real
    # API was reachable. That guard is correct for the *app*, but this fixture's
    # actual job — proving Prefect's own flow-engine orchestration (topological
    # order, guards, joins; see test_prefect_survey_flow.py) — genuinely needs
    # a Prefect API to talk to, and ephemeral is the only sane one in a test.
    #
    # This must be an explicit `temporary_settings` update, NOT an env var
    # (`monkeypatch.setenv` alone does not work here — found live 2026-09-04
    # debugging why this exact fixture still failed after adding it).
    # `prefect.context` bakes a frozen `GLOBAL_SETTINGS_CONTEXT` at its own
    # *first import*, reading the environment as it stood then — which, in
    # this suite, is already after `resource_explorer/__init__.py`'s
    # `os.environ.setdefault("PREFECT_SERVER_EPHEMERAL_ENABLED", "false")` ran
    # (package import happens at collection, before any test body). Every
    # later `temporary_settings(...)` call derives its settings via
    # `context.settings.copy_with_update(updates=...)` — copying from that
    # already-frozen base and applying only the keys named in `updates`, never
    # re-reading `os.environ` for the rest — so an env var set after Prefect's
    # first import cannot reach this field at all; only passing it in
    # `updates` (as done below) can.
    #
    # The derived Settings object is built once and reused: `copy_with_update`
    # is a full pydantic validation (~16 ms, measured 2026-10-29), paid by
    # every one of ~14,000 tests for an identical result. It is a pure
    # function of the base settings (model_validate, no env read), so it is
    # rebuilt whenever the base context is a different object. Entering it is
    # exactly what `temporary_settings` does after building it.
    import prefect.context

    context = prefect.context.get_settings_context()
    cached = _ephemeral_prefect_settings.get("entry")
    if cached is None or cached[0] is not context.settings:
        new_settings = context.settings.copy_with_update(updates={
            PREFECT_API_URL: None,
            PREFECT_SERVER_EPHEMERAL_ENABLED: True,
        })
        cached = (context.settings, new_settings)
        _ephemeral_prefect_settings["entry"] = cached
    with prefect.context.SettingsContext(profile=context.profile, settings=cached[1]):
        yield


class ProbeLaunchedInTest(BaseException):
    """Raised by the guard below. A BaseException on purpose: the probe's callers catch `Exception` (a probe must never
    break a press), and a guard that is swallowed there would let an accidental launch pass."""


@pytest.fixture(autouse=True)
def no_live_reachability_probe(request, monkeypatch):
    """Since Files step 2 (fix round 1) the file system reachability probe launches NOTHING in Egeria: it is a
    mounted-prefix check. This guard makes any code path that still reaches the old CHECK_ASSET engine-action launch (a
    Folder Survey launch is a WRITE to Egeria) FAIL the test, uncatchably by `except Exception`. Tests of the legacy
    `reachability` module install their own `_get_clients` fake after this runs. Live-tier tests are left alone.

    The same fixture keeps the prefix map out of the real docker and the real quickstart compose file: with no
    configured pairs it is empty ("Egeria's mounts unknown"), and a test that wants pairs passes them in."""
    from resource_explorer import egeria_mounts

    egeria_mounts.reset_for_tests()

    if not request.node.get_closest_marker("requires_egeria"):
        def _refuse(*_a, **_k):
            raise ProbeLaunchedInTest("the reachability probe must not launch an engine action; pass nothing to Egeria")

        monkeypatch.setattr("resource_explorer.reachability._get_clients", _refuse)

        import inspect as _inspect

        real_docker = egeria_mounts.docker_inspect_mounts
        monkeypatch.setattr(egeria_mounts, "_REAL_DOCKER_INSPECT", real_docker, raising=False)   # for tests of its parsing

        def _no_docker(*_a, **_k):
            raise egeria_mounts.DockerUnavailable("docker is not used in tests")

        _no_docker.__signature__ = _inspect.signature(real_docker)      # so an autospec of it binds the real signature

        monkeypatch.setattr(egeria_mounts, "docker_inspect_mounts", _no_docker)
        monkeypatch.setattr(egeria_mounts, "DEFAULT_COMPOSE_FILE", "no-such-quickstart-compose.yaml")
    yield
    egeria_mounts.reset_for_tests()


@pytest.fixture(autouse=True)
def clear_survey_definition_reader_caches():
    """Clear survey_definition_reader's module-level caches before every test.

    `survey_definition_reader.py` keeps four process-lifetime caches
    (`_question_guid_cache`, `_candidates_cache`, `_fetch_cache`,
    `_process_guid_cache`) behind a single `clear_caches()` testing hook. That
    hook already existed and was already called by hand at the top of
    `test_survey_definition_reader.py`'s own tests — but three tests in
    `test_survey_definitions_routes.py::TestListCandidates`
    (`test_returns_step_detail_for_valid_candidate`,
    `test_egeria_step_enriched_with_produced_annotation_types`,
    `test_egeria_native_processes_excludes_delete_kind`) never called it, and
    `patch()` on the reader's own method cannot see a hit that was already
    served from `_candidates_cache` — a real call earlier in the suite
    populates it keyed by `(full_scan, technology_type, survey_kind)`, and
    whichever of these three tests runs after that call in the same process
    gets the stale cached candidates instead of exercising its own patched
    behavior. Order-dependent, passes every one of the three in isolation.

    Autouse removes the opt-in step (the same reasoning `ephemeral_prefect`
    above gives for its own autouse switch) rather than trusting every test
    module that touches this reader to remember to call `clear_caches()`
    itself.

    **A second, separate process-lifetime singleton, found 2026-09-28 while
    investigating why the SAME three tests were still red in CI after this
    fixture landed.** `web/routes/survey_definitions.py` keeps its own
    module-level `_tech_type_catalog` (a lazily-constructed
    `EgeriaTechTypeCatalog`, built once and reused — see that module's own
    comment on why: "callers should share one instance rather than refetch
    per request"). Right for production, wrong for a test process: once any
    test's route call constructs it for real, every LATER test — including
    one that patches `EgeriaTechTypeCatalog.get_produced_annotation_types`
    on the class — still calls through the SAME pre-existing instance, whose
    own internal `_all_types_cache`/`_detail_cache` (instance attributes,
    not module globals, so `clear_caches()` above never touched them) may
    already hold a real-or-empty answer from before the patch was ever
    applied. Reset here too, by the same reasoning as the reader's caches:
    a process-lifetime singleton is a production optimisation, not a test
    contract, and every test should see a fresh one.
    """
    from resource_explorer.surveyors.survey_definition_reader import clear_caches

    clear_caches()
    yield
    clear_caches()


@pytest.fixture(autouse=True)
def clear_tech_type_catalog_singleton():
    """Reset `web.routes.survey_definitions`'s module-level `EgeriaTechTypeCatalog`
    singleton before and after every test — see
    `clear_survey_definition_reader_caches`'s docstring above for why this is
    a second instance of the exact same problem in a different module.
    """
    import resource_explorer.web.routes.survey_definitions as survey_definitions_route

    survey_definitions_route._tech_type_catalog = None
    yield
    survey_definitions_route._tech_type_catalog = None


@pytest.fixture(autouse=True)
def isolate_database_url_settings(tmp_path, monkeypatch):
    """Point every setting that defaults to the SHARED Postgres at a throwaway
    SQLite file, so a test that forgets to override one cannot leak into it.

    Found 2026-10-05: test_ingest_then_query_returns_real_retrieved_content
    patched the registry and vector store but not MetricsCollector, whose
    METRICS_DATABASE_URL has its own shared default; every local run with
    pgvector reachable wrote 'fixtureproj' rows into the shared query_log.

    A value that is unset, or that already addresses the shared registry (a
    developer's exported URL), is replaced. A deliberate override (a temp
    SQLite path, a resource_explorer_test* schema) is left alone, and so is
    CI, whose service container deliberately IS the registry. A test overrides
    afterwards with its own monkeypatch.setenv.
    """
    import resource_explorer.config as _config_module

    shared_registry_guard.isolate_url_settings(os.environ, monkeypatch.setenv, tmp_path)
    _config_module._config = None
    yield


@pytest.fixture(autouse=True)
def reset_cached_config():
    """Drop `resource_explorer.config._config` before and after every test.

    `get_config()` caches the first `ExplorerConfig` for the life of the
    process, so a test that sets `REGISTRY_DATABASE_URL` (or any env var) in a
    fixture was silently ignored once anything had called it earlier, and the
    test fell through to the SHARED registry (incident 2026-10-02). Resetting
    makes a per-test `monkeypatch.setenv` effective. The connect-time guard in
    tests/shared_registry_guard.py is the backstop for URLs that arrive by any
    other route.
    """
    import resource_explorer.config as _config_module

    _config_module._config = None
    yield
    _config_module._config = None


_scratch_counter = {"n": 0}


@pytest.fixture(autouse=True)
def isolate_pgvector_schema(monkeypatch, isolate_database_url_settings, reset_cached_config):
    """Point PGVECTOR_SCHEMA at a per-test scratch schema, never the shared one.

    The guard's raw-psycopg2 allowance cannot see a default `PgVectorStore()`:
    it qualifies tables by schema NAME, so it would read and write the shared
    `resource_explorer` schema. This sets PGVECTOR_SCHEMA to
    `resource_explorer_test_<pid>_v<n>` (a test's own override still wins), and
    shared_registry_guard refuses a store built on the shared name.

    LAZY: setting the env var connects to nothing. The schema is created by the
    store itself (CREATE SCHEMA IF NOT EXISTS on connect) and dropped here at
    teardown only if a store was actually built on it AND pgvector is
    reachable, so a run without pgvector never attempts it.
    """
    _scratch_counter["n"] += 1
    scratch = f"{_TEST_SCHEMA_PREFIX}_{os.getpid()}_v{_scratch_counter['n']}"
    monkeypatch.setenv("PGVECTOR_SCHEMA", scratch)
    # Read the connection settings NOW, before the test runs. A test may remove the password, change the host or
    # chdir away from the .env that names it (test_db_password_fail_closed's bare_env does all three), and
    # monkeypatch only undoes that AFTER this teardown. Reading them at teardown connected to the test's
    # environment, not the run's: gate b421a, "connection to server at localhost (::1) ... refused".
    drop_with = None
    if _PGVECTOR_AVAILABLE:
        from resource_explorer.config import PgVectorConfig

        cfg = PgVectorConfig()
        drop_with = dict(host=cfg.host, port=cfg.port, dbname=cfg.dbname, user=cfg.db_user, password=cfg.password)
    yield scratch
    if scratch in shared_registry_guard._state["vector_schemas_built"]:
        shared_registry_guard._state["vector_schemas_built"].discard(scratch)
        if drop_with is not None:
            import psycopg2

            conn = psycopg2.connect(**drop_with)
            conn.autocommit = True
            try:
                with conn.cursor() as cur:
                    cur.execute(f'DROP SCHEMA IF EXISTS "{scratch}" CASCADE')
            finally:
                conn.close()


# ── Brief I: who an Egeria call acts as, for tests that fake the clients ─────
# Nothing falls back to the service account any more: a code path that builds an Egeria client
# with no signed-in caller and no declared daemon job raises NoCallerIdentity. Tests whose point
# is NOT identity opt in to one of these, explicitly, per module or per test.

@pytest.fixture
def no_owner_recorded(monkeypatch):
    """Egeria answers every element read of the Ownership writers with an element that has no owner, so an owner is
    written (one already recorded is kept, and an unreadable one means none is written)."""
    from types import SimpleNamespace

    reader = SimpleNamespace(get_metadata_element_by_guid=lambda guid, *a, **k: {
        "elementGUID": guid, "elementProperties": {"propertyValueMap": {}}})
    monkeypatch.setattr("resource_explorer.egeria_identity._metadata_client", lambda identity=None: reader)


@pytest.fixture
def signed_in_caller():
    """A signed-in person with an Egeria token, as the web middleware would publish them."""
    from resource_explorer.a2a_auth import CallerIdentity, current_caller

    reset = current_caller.set(CallerIdentity(user_id="test-caller", egeria_token="tok-test-caller",
                                              auth_source="app-jwt"))
    try:
        yield "test-caller"
    finally:
        current_caller.reset(reset)


@pytest.fixture
def as_daemon():
    """A declared daemon job (the scheduler's), as a worker loop would declare it."""
    from resource_explorer.egeria_clients import Daemon, DaemonReason, acting_as

    with acting_as(Daemon(DaemonReason.SCHEDULER)) as identity:
        yield identity


# ── Brief I round 2: no test reaches a real Egeria platform ─────────────────
_LIVE_MARKERS = ("requires_egeria", "live_egeria", "live_egeria_writes")


class RealEgeriaBlocked(RuntimeError):
    """A test tried to send a request to a real Egeria platform without a live marker."""


def _is_pyegeria_client(cls) -> bool:
    """A real pyegeria client class: a subclass of pyegeria's client bases (or the Egeria* facades,
    which compose clients rather than inherit). By class, not by `__module__` text."""
    import inspect

    if not inspect.isclass(cls):
        return False
    from pyegeria.core._base_platform_client import BasePlatformClient
    from pyegeria.core._base_server_client import BaseServerClient

    if issubclass(cls, (BasePlatformClient, BaseServerClient)):
        return True
    # The REAL facades, from their own modules (a test may have patched `pyegeria.EgeriaTech`).
    from pyegeria.egeria_cat_client import EgeriaCat
    from pyegeria.egeria_config_client import EgeriaConfig
    from pyegeria.egeria_tech_client import EgeriaTech

    return issubclass(cls, (EgeriaTech, EgeriaCat, EgeriaConfig))


@pytest.fixture(autouse=True)
def no_real_egeria(request, monkeypatch):
    """Every pyegeria client comes from `egeria_clients` (the ban test enforces it), so this
    guards there: the factory refuses to construct a REAL pyegeria class. Fakes (any class not
    from pyegeria) pass untouched.
    A test marked requires_egeria / live_egeria / live_egeria_writes is left alone."""
    if any(request.node.get_closest_marker(m) for m in _LIVE_MARKERS):
        yield
        return
    from resource_explorer import egeria_clients

    def guarded_build(cls, *args):
        # A real pyegeria class is refused BEFORE it is constructed: some pyegeria constructors
        # already call the platform (`/api/about`). Fakes and mocks pass through.
        if _is_pyegeria_client(cls):
            raise RealEgeriaBlocked(
                f"a test tried to build a real {cls.__name__} (it would reach a real Egeria "
                "platform); mark it requires_egeria / live_egeria_writes, or fake the client")
        return cls(*args)

    monkeypatch.setattr(egeria_clients, "_build", guarded_build)
    yield


#: Platforms existing test fixtures hard-code. Allowed in tests only, so a fixture that names
#: the old default `https://localhost:9443` keeps working whatever EGERIA_PLATFORM_URL the run
#: sets; the guard above still refuses to build any REAL client, so nothing is sent anywhere.
_FIXTURE_PLATFORMS = ("https://localhost:9443", "http://localhost:9443",
                      "https://host.docker.internal:9443")


@pytest.fixture(autouse=True)
def allow_fixture_platforms(request, monkeypatch):
    if any(request.node.get_closest_marker(m) for m in _LIVE_MARKERS):
        return
    from resource_explorer import egeria_clients

    real = egeria_clients.allowed_platforms
    monkeypatch.setattr(egeria_clients, "allowed_platforms",
                        lambda: real() | {egeria_clients.origin_of(u) for u in _FIXTURE_PLATFORMS})


@pytest.fixture
def allow_example_platform(monkeypatch):
    """For tests whose fake entities name `https://egeria.example`: allow that origin, as a
    deployment would with EGERIA_ALLOWED_PLATFORM_URLS (Brief I round 2)."""
    from resource_explorer import egeria_clients

    real = egeria_clients.allowed_platforms
    monkeypatch.setattr(egeria_clients, "allowed_platforms",
                        lambda: real() | {egeria_clients.origin_of("https://egeria.example")})


@pytest.fixture(autouse=True)
def fresh_zone_controls_report(monkeypatch):
    """The start-up zone check's answer (`egeria_identity._zone_controls_state`) is per-process; each test starts
    with it unasked, so one test's "ok" or "blocked" never decides another's publish."""
    from resource_explorer import egeria_identity

    monkeypatch.setattr(egeria_identity, "_zone_controls_state", None)


@pytest.fixture(autouse=True)
def no_live_publish_readback(request, monkeypatch):
    """The run's "published as <identity>" is ONE read of the SurveyReport by GUID (`presser_hold.read_published_by`).
    A test that fakes the publish has no Egeria to read, and the real read would reach for a platform: here it says
    "could not tell" (''). ONLY `test_queued_run_publishes_as_presser` exercises the real function, with the pyegeria
    boundary faked."""
    if request.module.__name__.endswith("test_queued_run_publishes_as_presser"):
        return
    from resource_explorer import presser_hold

    monkeypatch.setattr(presser_hold, "read_published_by", lambda report_guid: "")


@pytest.fixture(autouse=True)
def annotation_anchor_rule_is_report(monkeypatch, request):
    """The private-publish tests written before odpi/egeria #9499 model a platform that anchors a report's findings to
    the report, so they run with `RE_ANNOTATION_ANCHOR_RULE=report`. The default (unset: private findings held) is
    tested in tests/test_private_findings_anchor_rule.py, whose tests carry `@pytest.mark.anchor_rule_default`."""
    if request.node.get_closest_marker("anchor_rule_default") is None:
        monkeypatch.setenv("RE_ANNOTATION_ANCHOR_RULE", "report")
    else:
        monkeypatch.delenv("RE_ANNOTATION_ANCHOR_RULE", raising=False)
    yield
