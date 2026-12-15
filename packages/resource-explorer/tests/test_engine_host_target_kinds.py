"""The kind of each engine action's target, resolved in one place for databases, repositories and file systems.

A file system was not looked up for privacy, so an action on a private one was claimed and completed, and Egeria was told
what it is registered as. A private target of any kind is now left unclaimed and nothing is written."""
from __future__ import annotations

import json

import pytest

from resource_explorer.registry import DatabaseEntity, FileSystemEntity, Project
from tests.test_engine_host_e4 import (  # noqa: F401 - fixtures and helpers reused
    DB_GUID,
    UNKNOWN_GUID,
    _daemon_user,
    _restart,
    _rows_raw,
    _run_queue_once,
    _sweep,
    egeria,
    no_connection,
    reg,
)

GUID = "0a1b2c3d-0000-4000-8000-0000000000a7"
KINDS = ["database", "repo", "filesystem"]
DB_STEP = "re-db-derived"
REPO_STEP = "re-repo-arch-coupling"


def _register(reg, kind: str, slug: str, guid: str = GUID) -> None:
    if kind == "database":
        reg.register_database(DatabaseEntity(slug=slug, display_name=slug, db_type="postgresql", host="h", port=5432,
                                             database_name=slug, egeria_asset_guid=guid))
    elif kind == "repo":
        reg.add(Project(slug=slug, display_name=slug, github_url=f"https://github.com/a/{slug}", egeria_asset_guid=guid))
    else:
        reg.register_filesystem(FileSystemEntity(slug=slug, display_name=slug, local_mount_point="/tmp",
                                                 egeria_asset_guid=guid))


def _make_private(reg, kind: str, slug: str) -> None:
    from resource_explorer.a2a_auth import CallerIdentity, current_caller

    reset = current_caller.set(CallerIdentity(user_id="alice", egeria_token=None, auth_source="app-jwt"))
    try:
        inv = reg.create_investigation("Alice's own", project_classification="PersonalProject")
        reg.add_working_set_member(reg.get_or_create_working_set(inv["slug"])["slug"], kind, slug)
    finally:
        current_caller.reset(reset)
    assert reg.private_owner_for_entity(kind, slug) == "alice"


def _writes(egeria) -> list[str]:
    reads = ("get_", "find_", "list_")
    return [method for _cls, method, _who in egeria.calls if not method.startswith(reads)]


def _done(egeria, guid: str) -> dict:
    return egeria.actions[guid]["completion"]


# ── a private target of any kind ────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("request_type", [DB_STEP, REPO_STEP])
@pytest.mark.parametrize("kind", KINDS)
def test_a_private_target_stays_unclaimed_and_nothing_is_written(reg, egeria, kind, request_type):
    _register(reg, kind, "alice_thing")
    _make_private(reg, kind, "alice_thing")
    egeria.add_action("ea-priv", request_type=request_type, target=GUID)
    swept = _sweep(reg)
    assert swept.claimed == [] and swept.skipped.get("private_target") == ["ea-priv"]
    assert egeria.actions["ea-priv"]["processingEngineUserId"] is None
    assert _writes(egeria) == [] and _rows_raw(reg) == []


@pytest.mark.parametrize("kind", KINDS)
def test_a_private_target_beside_a_public_one_stays_unclaimed(reg, egeria, kind):
    _register(reg, kind, "alice_thing")
    _make_private(reg, kind, "alice_thing")
    egeria.add_action("ea-mixed", target=[DB_GUID, GUID])
    assert _sweep(reg).skipped.get("private_target") == ["ea-mixed"]
    assert _writes(egeria) == []


@pytest.mark.parametrize("public, private", [("database", "filesystem"), ("repo", "filesystem"), ("filesystem", "filesystem"),
                                             ("database", "database")])
def test_every_resource_registered_with_the_asset_is_asked(reg, egeria, public, private):
    """Two registrations of one asset: the public one, first by name, does not speak for the private one."""
    _register(reg, public, "a_public")
    _register(reg, private, "z_private")
    _make_private(reg, private, "z_private")
    egeria.add_action("ea-two", target=GUID)
    assert _sweep(reg).skipped.get("private_target") == ["ea-two"]
    assert _writes(egeria) == []


def test_a_file_system_that_went_private_after_the_claim_is_completed_once(reg, egeria):
    _register(reg, "filesystem", "alice_thing")
    _make_private(reg, "filesystem", "alice_thing")
    egeria.add_action("ea-went", status="ACTIVATING", claimed_by=_daemon_user(), target=GUID)
    assert _restart(reg).completed == ["ea-went"]
    done = _done(egeria, "ea-went")
    assert done["guards"] == ["survey-invalid"] and "now private to its owner" in done["message"]
    assert "filesystem" not in done["message"] and "file system" not in done["message"]


# ── a step given the wrong kind ─────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("request_type, kind, words", [
    (DB_STEP, "filesystem", "not a database registered in Resource Explorer (it is registered as a filesystem)"),
    (DB_STEP, "repo", "not a database registered in Resource Explorer (it is registered as a repo)"),
    (REPO_STEP, "filesystem", "not a repository registered in Resource Explorer (it is registered as a filesystem)"),
    (REPO_STEP, "database", "not a repository registered in Resource Explorer (it is registered as a database)"),
])
def test_a_step_given_the_wrong_kind_names_the_kind_it_needs(reg, egeria, no_connection, request_type, kind, words):
    _register(reg, kind, "thing")
    egeria.add_action("ea-wrong", request_type=request_type, target=GUID)
    assert _sweep(reg).claimed == ["ea-wrong"]
    _run_queue_once(reg)
    done = _done(egeria, "ea-wrong")
    assert done["guards"] == ["survey-invalid"] and f"{GUID}: {words}" in done["message"], done["message"]


def test_a_repository_step_on_a_repository_keeps_its_own_reason(reg, egeria, no_connection):
    _register(reg, "repo", "thing")
    egeria.add_action("ea-repo", request_type=REPO_STEP, target=GUID)
    _sweep(reg)
    _run_queue_once(reg)
    message = _done(egeria, "ea-repo")["message"]
    assert "repository step repo_arch_coupling" in message and "not a repository" not in message


def test_an_unregistered_target_says_so(reg, egeria, no_connection):
    egeria.add_action("ea-unknown", target=UNKNOWN_GUID)
    _sweep(reg)
    _run_queue_once(reg)
    assert f"{UNKNOWN_GUID}: not registered in Resource Explorer" in _done(egeria, "ea-unknown")["message"]


# ── the run row carries the kind ────────────────────────────────────────────────────────────────────────────────────

def test_the_run_row_says_which_kind_the_step_needs(reg, egeria):
    _register(reg, "repo", "thing")
    egeria.add_action("ea-db")
    egeria.add_action("ea-repo", request_type=REPO_STEP, target=GUID)
    _sweep(reg)
    rows = {t["engine_action_guid"]: t for t in (json.loads(r["target"]) if isinstance(r["target"], str) else r["target"]
                                                 for r in _rows_raw(reg))}
    assert (rows["ea-db"]["entity_type"], rows["ea-db"]["asset_guid"]) == ("database", DB_GUID) and rows["ea-db"]["slug"]
    assert (rows["ea-repo"]["entity_type"], rows["ea-repo"]["slug"]) == ("repo", "")


def test_the_registry_answers_every_kind_databases_first(reg):
    for kind, slug in (("filesystem", "c"), ("repo", "b"), ("database", "a")):
        _register(reg, kind, slug)
    assert reg.resources_for_asset_guid(f" {GUID} ") == [("database", "a"), ("repo", "b"), ("filesystem", "c")]
    assert reg.resources_for_asset_guid("") == [] == reg.resources_for_asset_guid(UNKNOWN_GUID)


# ── nothing about a private target gets out: not in the log, not in what Egeria is told ─────────────────────────────

NOW_PRIVATE = "target is now private to its owner"
NOT_CHECKED = "whether a target is private could not be checked"


def _told(egeria) -> str:
    """Everything the run told Egeria about its actions and their targets."""
    return json.dumps([{k: v for k, v in a.items() if k not in ("requesterUserId",)} for a in egeria.actions.values()],
                      default=str)


def _says_nothing(text: str, *slugs: str) -> None:
    for word in ("alice", *slugs):
        assert word not in text, text


def _break_the_check(monkeypatch, reg) -> None:
    def fail(self, entity_type, slug):
        raise RuntimeError(f"no answer about {slug}, held by alice")

    monkeypatch.setattr(type(reg), "private_owner_for_entity", fail)


@pytest.mark.parametrize("kind", KINDS)
def test_the_log_of_a_private_target_left_alone_does_not_name_it(reg, egeria, caplog, kind):
    caplog.set_level("DEBUG")
    _register(reg, kind, "alice_thing")
    _make_private(reg, kind, "alice_thing")
    egeria.add_action("ea-priv", target=GUID)
    caplog.clear()
    _sweep(reg)
    assert "left engine action ea-priv unclaimed (private_target" in caplog.text
    _says_nothing(caplog.text, "alice_thing")


def test_the_log_of_a_check_that_failed_names_nothing(reg, egeria, caplog, monkeypatch):
    _register(reg, "database", "thing_x")
    egeria.add_action("ea-check", target=GUID)
    _break_the_check(monkeypatch, reg)
    caplog.set_level("DEBUG")
    caplog.clear()
    assert _sweep(reg).skipped.get("screen_failed") == ["ea-check"]
    assert NOT_CHECKED in caplog.text
    _says_nothing(caplog.text, "thing_x")


@pytest.mark.parametrize("targets", [GUID, [DB_GUID, GUID]])
def test_a_target_that_went_private_in_the_queue_is_not_worked_on(reg, egeria, no_connection, caplog, targets):
    _register(reg, "database", "thing_x")
    egeria.add_action("ea-queued", target=targets)
    assert _sweep(reg).claimed == ["ea-queued"]
    _make_private(reg, "database", "thing_x")
    before = len(egeria.calls)
    caplog.set_level("DEBUG")
    caplog.clear()
    _run_queue_once(reg)
    done = _done(egeria, "ea-queued")
    assert done["guards"] == ["survey-invalid"]
    assert done["message"] == f"Resource Explorer did not run {DB_STEP}: {NOW_PRIVATE}"
    sent = [m for _c, m, _w in egeria.calls[before:] if not m.startswith(("get_", "find_", "list_"))]
    assert "update_engine_action_status" not in sent and set(sent) <= {"update_action_target_status",
                                                                       "record_completion_status"}
    _says_nothing(_told(egeria), "thing_x")
    _says_nothing(caplog.text, "thing_x")


def test_a_wrong_kind_that_went_private_in_the_queue_is_not_described(reg, egeria, no_connection):
    _register(reg, "filesystem", "thing_x")
    egeria.add_action("ea-fs", target=GUID)
    _sweep(reg)
    _make_private(reg, "filesystem", "thing_x")
    _run_queue_once(reg)
    message = _done(egeria, "ea-fs")["message"]
    assert NOW_PRIVATE in message and "filesystem" not in message


def test_a_check_that_fails_at_the_run_stops_it_and_names_nothing(reg, egeria, no_connection, caplog, monkeypatch):
    _register(reg, "database", "thing_x")
    egeria.add_action("ea-check", target=GUID)
    _sweep(reg)
    _break_the_check(monkeypatch, reg)
    caplog.set_level("DEBUG")
    caplog.clear()
    _run_queue_once(reg)
    done = _done(egeria, "ea-check")
    assert done["guards"] == ["survey-failed"]
    assert done["message"] == f"Resource Explorer did not run {DB_STEP}: {NOT_CHECKED}"
    _says_nothing(_told(egeria), "thing_x")
    _says_nothing(caplog.text, "thing_x")


def test_a_target_that_goes_private_while_its_step_runs_is_not_named(reg, egeria, caplog, monkeypatch):
    from resource_explorer import engine_host

    _register(reg, "database", "thing_x")
    egeria.add_action("ea-mid", target=GUID)
    _sweep(reg)

    def step(registry, target, *a, **k):
        _make_private(reg, "database", "thing_x")
        return engine_host._outcome("survey-failed", "db_derived failed on thing_x: held by alice")

    monkeypatch.setattr(engine_host, "_decide_one", step)
    caplog.set_level("INFO", logger="resource_explorer.engine_host")
    caplog.clear()
    _run_queue_once(reg)
    done = _done(egeria, "ea-mid")
    assert done["guards"] == ["survey-failed"] and NOW_PRIVATE in done["message"]
    _says_nothing(_told(egeria), "thing_x")
    _says_nothing(caplog.text, "thing_x")


def test_the_publish_refusal_of_a_private_database_keeps_its_words_here(reg, monkeypatch):
    from resource_explorer import engine_host
    from resource_explorer.egeria_clients import Daemon, DaemonReason, acting_as
    from resource_explorer.private_publish import PrivateKindNotSupported
    from resource_explorer.surveyors.database.egeria_database_surveyor import EgeriaDatabaseSurveyor

    _register(reg, "database", "thing_x")

    def refuse(self, *a, **k):
        raise PrivateKindNotSupported("database", "thing_x", "alice")

    monkeypatch.setattr(EgeriaDatabaseSurveyor, "__init__", lambda self, **k: None)
    monkeypatch.setattr(EgeriaDatabaseSurveyor, "publish_engine_action_report", refuse)
    with acting_as(Daemon(DaemonReason.ENGINE_HOST, requested_by="bob")):
        outcome = engine_host._publish(reg, {"slug": "thing_x", "request_type": DB_STEP, "engine_action_guid": "ea"}, [])
    assert outcome["guard"] == "survey-invalid" and NOW_PRIVATE in outcome["message"]
    _says_nothing(json.dumps(outcome), "thing_x")


def test_a_stored_outcome_sent_later_does_not_name_a_target_that_went_private(reg, egeria):
    from resource_explorer import engine_host

    _register(reg, "database", "thing_x")
    egeria.add_action("ea-late", target=GUID)
    _sweep(reg)
    row = _rows_raw(reg)[0]
    reg.fail_queued_run(row["id"], "stopped")
    reg.merge_run_target(row["id"], {"outcome": engine_host._outcome("survey-failed", "db_derived failed on thing_x")})
    _make_private(reg, "database", "thing_x")
    assert _restart(reg).completed == ["ea-late"]
    assert NOW_PRIVATE in _done(egeria, "ea-late")["message"]
    _says_nothing(_told(egeria), "thing_x")
