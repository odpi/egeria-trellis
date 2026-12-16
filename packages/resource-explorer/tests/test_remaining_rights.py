"""Actions that ask for a right, and the chat's answer cache (project owner, 2026-12-15).

Cancelling a Prefect flow run follows the rule for cancelling a run (`run_rights`); removing a schedule needs what saving
it needs, or an admin when what it is on is gone; clearing finished publish-queue rows is an admin's, as a retry is.
Turning a schedule off asks what removing it does.
A server's stored password goes with its stored host, port and user only, and a database's with its stored user. Replacing a
database's login needs the right to change the database. Egeria repair steps and the repository repairs are an admin's."""
from __future__ import annotations

import types
import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest

from resource_explorer import run_rights as rr
from tests.test_run_rights import (  # noqa: F401 - fixtures
    ME,
    OTHER,
    OWNER,
    as_user,
    client,
    private,
    registry,
    rule,
)

FLOW = str(uuid.UUID(int=7))
ADMIN = "ada"


@pytest.fixture(autouse=True)
def admins(monkeypatch):
    from resource_explorer.config import get_config

    monkeypatch.setattr(get_config().feedback, "admin_users", [ADMIN])
    monkeypatch.setattr(get_config().feedback, "admin_open_when_unconfigured", False)


# ── cancelling a flow run ───────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def prefect(monkeypatch):
    """A Prefect with one flow run, on repo `alpha`. `cancelled`: what it was asked to cancel."""
    from prefect.exceptions import ObjectNotFound

    got = types.SimpleNamespace(tags=["entity_type:repo", "slug:alpha", "step:x"], cancelled=[], down=False)

    async def read(run_id):
        if str(run_id) != FLOW:
            raise ObjectNotFound(Exception("no such run"))
        return types.SimpleNamespace(tags=got.tags)

    api = MagicMock(read_flow_run=read)
    api.__aenter__ = AsyncMock(return_value=api)
    api.__aexit__ = AsyncMock(return_value=False)

    def connect():
        if got.down:
            raise ConnectionError("no server")
        return api

    async def request_cancel(_client, run_id):
        got.cancelled.append(str(run_id))
        return types.SimpleNamespace(refused="", cancelled=True)

    monkeypatch.setattr("resource_explorer.web.routes.prefect_status.re_prefect_client", connect)
    monkeypatch.setattr("resource_explorer.surveyors.prefect_adapter.request_cancel", request_cancel)
    return got


def running(registry, slug="alpha", by=ME, kind="scouting_scan"):  # noqa: F811
    run_id = registry.enqueue_run(kind, {"slug": slug}, requested_by=by)
    with registry._conn() as conn:
        conn.execute("UPDATE runs SET state = 'running' WHERE id = ?", (run_id,))
    return run_id


def cancel(client, user=None, role="", flow=FLOW):  # noqa: F811
    return client.post(f"/api/prefect/flow-runs/{flow}/cancel", headers=as_user(user, role) if user else {})


@pytest.mark.parametrize("slug", ["alpha", "Alpha"])
def test_the_person_whose_run_it_goes_with_cancels_it(client, registry, rule, prefect, slug):  # noqa: F811
    running(registry, slug)
    rule.refused = {slug}
    assert cancel(client, ME).status_code == 200 and prefect.cancelled == [FLOW]


def test_someone_who_may_start_work_there_cancels_it_and_nobody_else(client, registry, rule, prefect):  # noqa: F811
    running(registry)
    rule.refused = {"alpha"}
    r = cancel(client, OTHER)
    assert r.status_code == 403 and r.json()["detail"].startswith(rr.NOT_YOURS) and not prefect.cancelled
    assert cancel(client, OTHER, "curator").status_code == 200
    rule.refused = set()
    assert cancel(client, OTHER).status_code == 200 and len(prefect.cancelled) == 2


def test_with_two_runs_there_the_right_is_needed_on_both(client, registry, rule, prefect):  # noqa: F811
    running(registry)
    running(registry, by=OTHER)
    rule.refused = {"alpha"}
    assert cancel(client, ME).status_code == 403 and not prefect.cancelled


@pytest.mark.parametrize("tags", [["entity_type:repo", "slug:alpha"], [], ["something else"]])
def test_one_that_goes_with_no_run_is_a_curators_or_an_admins(client, registry, rule, prefect, tags):  # noqa: F811
    prefect.tags = tags
    running(registry, "beta")
    registry.enqueue_run("scouting_scan", {"slug": "alpha"}, requested_by=ME)        # waiting: it started nothing yet
    r = cancel(client, ME)
    assert r.status_code == 403 and r.json()["detail"].startswith(rr.NOT_YOURS_UNTIED) and not prefect.cancelled
    for role in ("curator", "admin"):
        assert cancel(client, OTHER, role).status_code == 200


@pytest.mark.parametrize("own", [True, False])
def test_while_a_run_cannot_be_read_only_a_curator_or_an_admin_may(client, registry, rule, prefect, own):  # noqa: F811
    if own:
        running(registry)
    unreadable = running(registry, "beta", by=OTHER)
    with registry._conn() as conn:
        conn.execute("UPDATE runs SET target = 'not json' WHERE id = ?", (unreadable,))
    r = cancel(client, ME)
    assert r.status_code == 403 and r.json()["detail"].startswith(rr.NOT_READABLE) and not prefect.cancelled
    for role in ("curator", "admin"):
        assert cancel(client, OTHER, role).status_code == 200
    if own:
        private(registry, "repo", "alpha")
        for role in ("", "curator"):
            assert cancel(client, OTHER, role).status_code == 404
    assert len(prefect.cancelled) == 2


def test_one_on_a_private_resource_reads_as_an_unknown_one(client, registry, rule, prefect):  # noqa: F811
    running(registry)
    private(registry, "repo", "alpha")
    other = str(uuid.UUID(int=8))
    for role in ("", "curator"):
        r, unknown = cancel(client, OTHER, role), cancel(client, OTHER, role, flow=other)
        assert r.status_code == unknown.status_code == 404 and r.text.replace(FLOW, other) == unknown.text
    assert cancel(client, OTHER, flow="not-an-id").status_code == 404 and not prefect.cancelled
    assert cancel(client, OWNER).status_code == 200


def test_signed_out_is_asked_to_sign_in_before_prefect_is_asked(client, registry, prefect):  # noqa: F811
    prefect.down = True
    r = cancel(client)
    assert r.status_code == 401 and r.json()["detail"] == rr.SIGN_IN
    assert cancel(client, ME).status_code == 502


# ── removing a schedule ─────────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def schedule(registry, monkeypatch):  # noqa: F811
    from resource_explorer.web.routes import schedules

    monkeypatch.setitem(schedules._RESOURCE_LOOKUP, "repo", lambda reg, slug: None if slug == "gone" else slug)

    def save(slug="alpha", target_kind="analysis", entity_type="repo"):
        registry.save_schedule(entity_type=entity_type, entity_slug=slug, analysis_id="x", schedule="daily", enabled=True,
                               target_kind=target_kind, created_by=ME)
    return save


def remove(client, user=None, slug="alpha", role="", entity_type="repo"):  # noqa: F811
    return client.delete(f"/api/schedules/{entity_type}/{slug}/x", headers=as_user(user, role) if user else {})


@pytest.mark.parametrize("target_kind,asks", [("analysis", ["publish"]), ("survey", ["start_action", "publish"])])
def test_removing_a_schedule_needs_what_saving_it_needs(client, registry, rule, schedule, target_kind, asks):  # noqa: F811
    schedule(target_kind=target_kind)
    rule.refused = {"alpha"}
    r = remove(client, OTHER)
    assert r.status_code == 403 and r.json()["detail"] == "zone draft does not grant it"
    assert remove(client).status_code == 401 and len(registry.get_schedules("repo", "alpha")) == 1
    rule.refused, rule.asked[:] = set(), []
    assert remove(client, OTHER).status_code == 200 and registry.get_schedules("repo", "alpha") == []
    assert [write for _t, _s, write in rule.asked] == asks
    assert remove(client, OTHER).status_code == 404


@pytest.mark.parametrize("entity_type", ["repo", "work_list"])
def test_one_on_something_gone_is_an_admins_to_remove(client, registry, rule, schedule, entity_type):  # noqa: F811
    schedule("gone", entity_type=entity_type)
    assert remove(client, ME, "gone", "curator", entity_type).status_code == 403
    assert len(registry.get_schedules(entity_type, "gone")) == 1
    assert remove(client, ADMIN, "gone", entity_type=entity_type).status_code == 200 and not rule.asked


def turn_off(client, user, **more):  # noqa: F811
    return client.post("/api/schedules/repo/alpha", headers=as_user(user),
                       json={"analysis_id": "x", "schedule": "daily", "enabled": False, **more})


@pytest.mark.parametrize("target_kind,asks", [("analysis", ["publish"]), ("survey", ["start_action", "publish"])])
def test_turning_one_off_needs_what_removing_it_needs_and_keeps_its_creator(client, registry, rule, schedule,  # noqa: F811
                                                                            target_kind, asks):
    schedule(target_kind=target_kind)
    rule.refused = {"alpha"}
    assert turn_off(client, OTHER).status_code == 403
    (row,) = registry.get_schedules("repo", "alpha")
    assert row["enabled"] and row["created_by"] == ME and row["target_kind"] == target_kind
    rule.refused, rule.asked[:] = set(), []
    assert turn_off(client, OTHER, target_kind=target_kind).status_code == 200
    assert [write for _t, _s, write in rule.asked] == asks
    (row,) = registry.get_schedules("repo", "alpha")
    assert not row["enabled"] and row["created_by"] == ME


def test_a_surveys_schedule_asks_a_surveys_rights_whatever_the_save_calls_it(client, registry, rule, schedule):  # noqa: F811
    schedule(target_kind="survey")
    turn_off(client, OTHER, target_kind="analysis")
    assert [write for _t, _s, write in rule.asked] == ["start_action", "publish"]


# ── a server's connection, a database's login ───────────────────────────────────────────────────────────────────────

STORED = ("db.example.invalid", 5999, "keeper")


@pytest.fixture
def server(registry, monkeypatch):  # noqa: F811
    """A registered server; the list is what a connection was opened with."""
    import contextlib

    from resource_explorer.registry import DatabaseServer
    from resource_explorer.surveyors.database import connection

    registry.register_server(DatabaseServer(slug="pg", display_name="PG", db_type="postgresql", host=STORED[0],
                                            port=STORED[1], db_user=STORED[2], db_password="kept-fake-pw"))
    opened = []

    @contextlib.contextmanager
    def connect(host, port, user, password, _type):
        opened.append((host, port, user, password))
        yield types.SimpleNamespace(execute_query=lambda q: [{"version": "16"}], list_databases=list)

    monkeypatch.setattr(connection, "server_connection", connect)
    return opened


def try_server(client, user=ME, role="curator", **asked):  # noqa: F811
    return client.post("/api/db-servers/pg/test", json=asked, headers=as_user(user, role) if user else {})


@pytest.mark.parametrize("asked", [{}, {"host": STORED[0]}, {"host": STORED[0], "port": STORED[1], "db_user": STORED[2]}])
def test_the_stored_password_goes_with_the_stored_connection(client, server, asked):  # noqa: F811
    assert try_server(client, **asked).json()["status"] == "ok" and server == [(*STORED, "kept-fake-pw")]


@pytest.mark.parametrize("asked", [
    {"host": "other.example.invalid"}, {"port": 6000}, {"db_user": "someone"}, {"host": "DB.example.invalid."},
    {"host": "other.example.invalid", "port": 6000, "db_user": "someone"}])
def test_a_different_host_port_or_user_comes_with_its_own_password(client, server, asked):  # noqa: F811
    from resource_explorer.web.routes.db_servers import STORED_CONNECTION_ONLY

    r = try_server(client, **asked)
    assert r.status_code == 400 and r.json()["detail"] == STORED_CONNECTION_ONLY and not server
    assert try_server(client, **asked, db_password="typed-fake-pw").json()["status"] == "ok"
    assert [p for *_rest, p in server] == ["typed-fake-pw"]


def test_testing_a_server_needs_the_right_to_change_it(client, server):  # noqa: F811
    for user, code in ((OTHER, 403), (None, 401)):
        for asked in ({}, {"db_password": "typed-fake-pw"}):
            assert try_server(client, user, "", **asked).status_code == code
    assert not server and try_server(client, OTHER, "admin").json()["status"] == "ok"


def test_replacing_a_databases_login_needs_the_right_to_change_it(client, registry, rule, monkeypatch):  # noqa: F811
    from resource_explorer import credential_check
    from resource_explorer.registry import DatabaseEntity

    registry.register_database(DatabaseEntity(slug="alpha", display_name="A", db_type="postgresql", host=STORED[0], port=5999,
                                              database_name="a", db_user="before", db_password="old-fake-pw"))
    tested = []
    monkeypatch.setattr(credential_check, "check_database_credential", lambda db, user, pw: tested.append(user))

    def replace():
        return client.patch("/api/databases/alpha/credentials", headers=as_user(OTHER),
                            json={"db_user": "after", "db_password": "new-fake-pw"})
    rule.refused = {"alpha"}
    assert replace().status_code == 403 and not tested and registry.get_database("alpha").db_user == "before"
    rule.refused = set()
    assert replace().status_code == 200 and tested == ["after"] and registry.get_database("alpha").db_user == "after"


@pytest.mark.parametrize("asked,used", [
    ({}, ("keeper", "kept-fake-pw")), ({"db_user": "keeper"}, ("keeper", "kept-fake-pw")), ({"db_user": "someone"}, None),
    ({"db_user": "someone", "db_pwd": "typed-fake-pw"}, ("someone", "typed-fake-pw"))])
def test_publishing_as_a_different_database_user_comes_with_its_own_password(client, registry, rule, monkeypatch,  # noqa: F811
                                                                             asked, used):
    from resource_explorer.registry import DatabaseEntity
    from resource_explorer.surveyors.database.egeria_database_surveyor import EgeriaDatabaseSurveyor
    from resource_explorer.web.routes.databases import STORED_USER_ONLY

    registry.register_database(DatabaseEntity(slug="alpha", display_name="A", db_type="postgresql", host=STORED[0], port=5999,
                                              database_name="a", db_user="keeper", db_password="kept-fake-pw"))
    monkeypatch.setattr(type(registry), "latest_measured_database_survey", lambda self, slug: {"survey_data": "{}"})
    monkeypatch.setattr(EgeriaDatabaseSurveyor, "__init__", lambda self, **k: None)
    published = []
    monkeypatch.setattr(EgeriaDatabaseSurveyor, "publish_local_survey", lambda self, **k: published.append(
        (k["db_user"], k["db_pwd"])) or {"server_guid": "s", "asset_guid": "a", "report_guid": "r", "annotation_count": 1})
    r = client.post("/api/databases/alpha/publish", json=asked, headers=as_user(ME))
    if used:
        assert r.status_code == 200 and published == [used]
    else:
        assert r.status_code == 400 and r.json()["detail"] == STORED_USER_ONLY and not published


# ── repairs ─────────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("path,body,does", [
    ("/api/egeria/resync/apply", {"steps": ["x"]}, "egeria_resync.EgeriaResync.apply"),
    ("/api/admin/repair/repos/alpha/rename", {"new_slug": "b"}, "repair.rename_repo"),
    ("/api/admin/repair/repos/alpha/github-url", {"new_url": "u", "confirm": True}, "repair.change_github_url"),
    ("/api/admin/repair/repos/alpha/collections/enable", {"collection_type": "pdfs"}, "repair.enable_collection"),
    ("/api/admin/repair/repos/alpha/memberships/repoint", {"from_investigation": "a", "to_investigation": "b"},
     "repair.repoint_investigation_member")])
def test_a_repair_is_an_admins(client, monkeypatch, path, body, does):  # noqa: F811
    did = MagicMock(return_value=MagicMock(old_slug="a", new_slug="b", renamed_collections=[], tables_touched=[],
                                           unchanged_shared_collections=[]) if does.endswith("rename_repo") else {})
    monkeypatch.setattr(f"resource_explorer.{does}", did)
    for headers in ({}, as_user(ME), as_user(ME, "curator")):
        assert client.post(path, json=body, headers=headers).status_code == 403
    assert not did.called
    assert client.post(path, json=body, headers=as_user(ADMIN)).status_code == 200 and did.called


# ── the publish queue ───────────────────────────────────────────────────────────────────────────────────────────────

def test_clearing_finished_rows_is_an_admins(client, registry, monkeypatch):  # noqa: F811
    cleared = []
    monkeypatch.setattr(type(registry), "purge_outbox_completed", lambda self, older_than_days: cleared.append(1) or 3)
    for headers in ({}, as_user(ME), as_user(ME, "curator")):
        assert client.post("/api/outbox/purge", headers=headers).status_code == 403
    assert not cleared
    assert client.post("/api/outbox/purge", headers=as_user(ADMIN)).json()["removed"] == 3


# ── the chat's answer cache ─────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def chat(monkeypatch):
    """RAGSystem with everything but its cache stubbed: an answer names who it was written for."""
    from resource_explorer import rag_system
    from resource_explorer.query_cache import QueryCache
    from resource_explorer.registry import viewer_user_id

    rag = rag_system.RAGSystem.__new__(rag_system.RAGSystem)
    rag.cache, rag.written = QueryCache(max_size=10, ttl_seconds=60), []
    monkeypatch.setattr(rag, "_track", lambda *a, **k: None, raising=False)
    monkeypatch.setattr(rag, "_route", lambda q, intent, slug: (rag.written.append(intent) or f"for {viewer_user_id()}", []),
                        raising=False)
    return rag


def _ask(rag, user, intent, how):
    from tests.test_activity_privacy import acting

    rag.processor = types.SimpleNamespace(classify=lambda q: intent)
    return acting(user, lambda: rag.query("what happened?", "alpha") if how == "query"
                  else next(iter(rag.stream("what happened?", "alpha"))))


@pytest.mark.parametrize("how", ["query", "stream"])
def test_one_persons_answer_is_never_served_to_another(chat, how):
    from resource_explorer.query_processor import QueryIntent

    for intent in (i for i in QueryIntent if i != QueryIntent.GENERAL):
        for user in (OWNER, OTHER, OWNER):
            assert _ask(chat, user, intent, how) == f"for {user}"
        times = 3 if intent == QueryIntent.SURVEY_META else 2
        assert chat.written.count(intent) == times, "kept for the person who asked, and a survey answer not at all"


def test_an_answer_kept_before_the_person_was_part_of_the_key_is_not_found():
    from resource_explorer.query_cache import QueryCache
    from tests.test_activity_privacy import acting

    cache = QueryCache(max_size=10, ttl_seconds=60)
    super(QueryCache, cache).set("q", "an old answer", scope="alpha", intent="general")
    for user in ("", OWNER):
        assert acting(user, lambda: cache.get("q", "alpha", "general")) is None
