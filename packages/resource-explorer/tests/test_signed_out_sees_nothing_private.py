"""A signed-out caller sees nothing private.

Before this, a request with no identity resolved to "" (``SHARED_USER_ID``), the service identity that sees every
investigation, private ones included; privacy on RE's reads rested entirely on the sign-in in front of RE. That gate is
off on an install without sign-in (``EXPLORER_REQUIRE_LOGIN=false``), with ``*_ANONYMOUS_READ`` for GETs, and for an
anonymous A2A caller.

Pinned:
- ``viewer_user_id``: a signed-out web request and an anonymous caller read as ``SIGNED_OUT_VIEWER``; a call with no
  caller and no web request behind it (a background job, maintenance) is still the service identity;
- the registry's own reads, with no ``user_id`` passed, show a signed-out web caller no private investigation, no work
  list linked to one and no decision under one, while shared and ownerless ones stay visible;
- ``/api/investigations`` (every route), an investigation's journal, its ratings, notes and feedback state answer a
  signed-out caller 401 with words, and the decision list already did;
- a signed-in non-owner still sees what ``_may_see_investigation`` allows, and the owner their own;
- the service path still sees everything.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from resource_explorer import decision_log as dl
from resource_explorer.a2a_auth import ANONYMOUS, CallerIdentity, current_caller, signed_out_request
from resource_explorer.registry import (
    SHARED_USER_ID,
    SIGNED_OUT_VIEWER,
    ProjectRegistry,
    viewer_user_id,
)

OWNER, OTHER = "owen", "olive"
WORDS = "Sign in to see investigations."


def _as(user):
    return CallerIdentity(user_id=user, egeria_token="t", auth_source="app-jwt", role="user")


@pytest.fixture
def reg(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'so.db'}"
    monkeypatch.setenv("REGISTRY_DATABASE_URL", url)
    r = ProjectRegistry(database_url=url)
    r._init_schema()
    token = current_caller.set(_as(OWNER))
    try:
        r.create_investigation("Open study", project_classification="StudyProject")
        r.create_investigation("Secret study", project_classification="StudyProject",
                               visibility=ProjectRegistry.VISIBILITY_CREATOR_ONLY)
        with dl.decision(r, "define", "edit", entity_type="investigation", entity_slug="secret-study",
                         root=dl.Root("investigation", "secret-study", dl.CREATOR_ONLY), offer=dl.NOT_RECORDED,
                         choice={"display_name": {"old": "a", "new": "b"}}):
            pass
    finally:
        current_caller.reset(token)
    for slug in ("open-study", "secret-study"):
        r.add_working_set_member(r.get_or_create_working_set(slug)["slug"], "repo", "crm")
    with r._conn() as c:
        c.execute("INSERT INTO work_lists (slug, display_name, entity_type, investigation, created_by, created_at) "
                  "VALUES ('secret-list', 'L', 'repo', 'secret-study', ?, '2026-01-01T00:00:00+00:00')", (OWNER,))
    return r


@pytest.fixture
def signed_out_web():
    """What the web identity middleware publishes for a request with no identity."""
    a, b = current_caller.set(None), signed_out_request.set(True)
    try:
        yield
    finally:
        signed_out_request.reset(b)
        current_caller.reset(a)


def test_who_a_read_takes_its_view_from():
    a = current_caller.set(None)
    try:
        assert viewer_user_id() == SHARED_USER_ID, "no caller and no web request: the service (a job, maintenance)"
        b = signed_out_request.set(True)
        try:
            assert viewer_user_id() == SIGNED_OUT_VIEWER
        finally:
            signed_out_request.reset(b)
    finally:
        current_caller.reset(a)
    for who, want in ((ANONYMOUS, SIGNED_OUT_VIEWER), (_as(OTHER), OTHER)):
        t = current_caller.set(who)
        try:
            assert viewer_user_id() == want
        finally:
            current_caller.reset(t)
    assert SIGNED_OUT_VIEWER != SHARED_USER_ID and "\x00" not in SIGNED_OUT_VIEWER


def test_the_registrys_own_reads_show_a_signed_out_caller_nothing_private(reg, signed_out_web):
    from resource_explorer.work_lists import WorkLists

    assert reg.get_investigation("secret-study") is None
    assert reg.get_investigation("open-study") is not None
    assert {i["slug"] for i in reg.list_investigations()} == {"open-study"}
    assert {i["investigation_slug"] for i in reg.find_entity_investigations("repo", "crm")} == {"open-study"}
    assert "secret-list" not in {w["slug"] for w in WorkLists(reg).list_all()}
    assert not [d for d in dl.list_decisions(reg, limit=100) if d["root_slug"] == "secret-study"]


def test_an_ownerless_creator_only_investigation_is_hidden_from_a_signed_out_caller(reg, signed_out_web):
    """The F56 migration made older investigations creator-only; the ones made before scoping have no creator. Signed in,
    an ownerless row stays visible to all (unchanged); signed out, a creator-only row is never shown."""
    token = current_caller.set(_as(OWNER))
    try:
        reg.create_investigation("Old personal", project_classification="PersonalProject",
                                 visibility=ProjectRegistry.VISIBILITY_CREATOR_ONLY)
    finally:
        current_caller.reset(token)
    with reg._conn() as c:
        c.execute("UPDATE investigations SET created_by = '' WHERE slug = 'old-personal'")
    assert reg.get_investigation("old-personal") is None
    assert "old-personal" not in {i["slug"] for i in reg.list_investigations()}
    assert reg.get_investigation("old-personal", user_id=OTHER) is not None, "signed in: ownerless is visible, as before"
    assert reg.get_investigation("old-personal", user_id=SHARED_USER_ID) is not None


def test_an_anonymous_caller_sees_nothing_private_either(reg):
    t = current_caller.set(ANONYMOUS)
    try:
        assert reg.get_investigation("secret-study") is None
        assert {i["slug"] for i in reg.list_investigations()} == {"open-study"}
    finally:
        current_caller.reset(t)


def test_the_service_path_still_sees_everything(reg):
    t = current_caller.set(None)
    try:
        assert {i["slug"] for i in reg.list_investigations()} == {"open-study", "secret-study"}
        assert reg.get_investigation("secret-study") is not None
    finally:
        current_caller.reset(t)


def test_signed_in_people_see_what_they_saw_before(reg):
    for who, want in ((OWNER, {"open-study", "secret-study"}), (OTHER, {"open-study"})):
        t = current_caller.set(_as(who))
        try:
            assert {i["slug"] for i in reg.list_investigations()} == want
        finally:
            current_caller.reset(t)


@pytest.fixture
def client(reg, monkeypatch):
    from resource_explorer.web import app as web_app
    from resource_explorer.web.routes import curate, investigations

    monkeypatch.setattr(investigations, "_registry", lambda: reg)
    monkeypatch.setattr(curate, "_registry", lambda: reg)
    monkeypatch.setattr("resource_explorer.auth.get_current_user", lambda request: None)
    return TestClient(web_app.app)


@pytest.mark.parametrize("path", [
    "/api/investigations/",
    "/api/investigations/open-study",
    "/api/investigations/secret-study",
    "/api/investigations/open-study/members",
    "/api/investigations/open-study/dispositions",
    "/api/journal/investigation/open-study",
    "/api/journal/investigation/secret-study",
    "/api/curate/feedback/investigation/secret-study",
    "/api/curate/notes/investigation/secret-study",
    "/api/curate/feedback-state/investigation/secret-study",
    "/api/v1/decisions",
])
def test_a_signed_out_request_is_refused_with_words(client, path):
    out = client.get(path)
    assert out.status_code == 401, (path, out.status_code, out.text[:200])
    if "secret-study" not in path:
        assert "secret-study" not in out.text, "a refusal names nothing private"
    assert "Sign in" in out.json()["detail"]


def test_the_words_for_investigations(client):
    assert client.get("/api/investigations/").json()["detail"] == WORDS


def test_a_signed_in_non_owner_is_told_404_for_a_private_one_and_sees_the_shared(client, monkeypatch):
    monkeypatch.setattr("resource_explorer.auth.get_current_user", lambda request: {"user_id": OTHER})
    assert client.get("/api/investigations/secret-study").status_code == 404
    assert client.get("/api/journal/investigation/secret-study").status_code == 404
    assert client.get("/api/curate/notes/investigation/secret-study").status_code == 404
    assert client.get("/api/investigations/open-study").status_code == 200
    assert "secret-study" not in {i["slug"] for i in client.get("/api/investigations/").json()}


def test_the_owner_still_reads_their_own(client, monkeypatch):
    monkeypatch.setattr("resource_explorer.auth.get_current_user", lambda request: {"user_id": OWNER})
    assert client.get("/api/investigations/secret-study").status_code == 200
    assert client.get("/api/journal/investigation/secret-study").status_code == 200


def test_holding_investigations_shows_a_signed_out_caller_no_private_holder(reg):
    """The sub-resource options read (``sub_resources.parent_investigations``) asks this with the request's caller."""
    from resource_explorer.resource_rights import holding_investigations

    names = {i["investigation_slug"] for i in holding_investigations(reg, "repo", "crm", None)}
    assert names == {"open-study"}
    assert {i["investigation_slug"] for i in holding_investigations(reg, "repo", "crm", ANONYMOUS)} == {"open-study"}
    assert {i["investigation_slug"] for i in holding_investigations(reg, "repo", "crm", _as(OWNER))} == {
        "open-study", "secret-study"}


# ── the scan: a route that resolves identity refuses a signed-out caller, or says why it need not ──────────────────

#: How a route body resolves who is calling.
RESOLVES = ("caller()", "current_user_id(", "viewer_user_id(", "get_current_user(", "_signed_in_user(")
#: How a route body refuses a signed-out caller (401, or a refusal with words before it reads or writes).
REFUSES = ("signed_in_user_id(", "visible_investigation_or_404(", "visible_work_list_or_404(", "_require_author(",
           "_signed_in_author(", "_require_change(", "caller_refusal(", "change_rights(", "owner_rights(",
           "delete_rights(", "status_code=401", "_investigation_read(", "_check_investigation(", "_delete_context(")
#: A module's own helper that refuses (the same name elsewhere may not: schedules' ``_signed_in_user`` returns "").
REFUSES_IN = {"open_data": ("_signed_in_user(",), "analytics": ("require_caller(",)}
#: What an exempt route must not read: investigation-scoped data.
INVESTIGATION_READS = ("get_investigation(", "list_investigations(", "find_entity_investigations(",
                       "holding_investigations(", "list_decisions(", "Journal(", ".list_all(")

#: Routes that resolve identity and do NOT refuse a signed-out caller, each with why. None may read investigation data.
EXEMPT = {
    "auth.auth_me": "says who is signed in, or that nobody is: part of signing in",
    "auth.auth_logout": "signing out",
    "start.get_start_card": "a resource's card; the caller only decides whether a private investigation's take-out "
                            "action is theirs (never for nobody: start_summary._private_kind_problem)",
    "start.withdraw_publish_wait": "refuses everyone but the wait's person, its owner or an admin (403 with words)",
    "filesystems.make_sub_resource": "refuses a signed-out press (403 with words, resource_rights.refusal)",
    "filesystems.start_filesystem_hash_beyond_limits": "refuses a signed-out press first (403 with words, "
                                                      "resource_rights.refusal in hash_override.start)",
    "filesystems.cancel_filesystem_hash_beyond_limits": "refuses a signed-out cancel (403 with words, "
                                                       "resource_rights.refusal in hash_override.cancel)",
    "filesystems.filesystem_hash_beyond_limits_offer": "says why: a signed-out caller gets can_press false with "
                                                       "\"Sign in to …\" (hash_override.offer); it reads no investigation",
    "projects.curate_commit": "the identity authenticates the Egeria write; no investigation read",
    "projects.raise_gap_rfa": "the identity names who raised the request; no investigation read",
    "databases.register_database": "the identity attributes the registration in the activity row",
    "aliases.add_alias": "the identity attributes the alias",
    "egeria.get_publish_state": "the identity is the Egeria reader of a resource's publish state",
    "catalogue_scope.read_commit_preview": "the identity is the Egeria reader of a resource's commit preview",
    "doc_sources.add_doc_source": "the identity attributes the source",
    "schedules.save_schedule": "the identity is who a timer run runs as",
    "feedback.submit_answer_feedback": "the identity attributes a rating of a chat answer",
    "quality_batch.run": "the identity is who the batch runs as",
}
#: Exempt routes that do read investigation data, only through reads scoped to the viewer (signed out: nothing private).
READS_SCOPED_BY_VIEWER = {
    "discovery.import_status": "an import's progress: run_rights.Viewer hides every row on a private resource from a "
                               "signed-out caller",
    "filesystems.sub_resource_options": "names the parent's holding investigations through "
                                        "resource_rights.holding_investigations, which reads a signed-out caller as "
                                        "nobody (pinned above)",
}


def _routes():
    from fastapi.routing import APIRoute

    from resource_explorer.web.app import app

    for item in app.routes:
        if isinstance(item, APIRoute):
            yield item.path, item.endpoint, item.dependencies
        elif hasattr(item, "effective_route_contexts"):      # an included router (FastAPI keeps it whole)
            for c in item.effective_route_contexts():
                yield c.path, c.endpoint, c.dependencies


def test_every_api_route_that_resolves_identity_refuses_a_signed_out_caller_or_says_why():
    import inspect

    from resource_explorer.web.visibility import require_signed_in

    unrefused, seen, n = [], set(), 0
    for path, endpoint, deps in _routes():
        if not path.startswith("/api") or endpoint is None:
            continue
        n += 1
        if any(getattr(d, "dependency", None) is require_signed_in for d in deps):
            continue
        try:
            src = inspect.getsource(endpoint)
        except (OSError, TypeError):
            continue
        module = endpoint.__module__.rsplit(".", 1)[-1]
        key = f"{module}.{endpoint.__name__}"
        if not any(t in src for t in RESOLVES):
            continue
        if any(t in src for t in REFUSES + REFUSES_IN.get(module, ())):
            continue
        seen.add(key)
        if key in READS_SCOPED_BY_VIEWER:
            continue
        if key in EXEMPT:
            reads = [t for t in INVESTIGATION_READS if t in src]
            assert not reads, f"{key} is exempt but reads investigation data ({reads}): it must refuse a signed-out caller"
            continue
        unrefused.append(f"{path} [{key}]")
    assert not unrefused, (f"routes that resolve identity but do not refuse a signed-out caller: {unrefused}. Refuse "
                           "(web.visibility.signed_in_user_id) or add the route to EXEMPT with its reason.")
    stale = (set(EXEMPT) | set(READS_SCOPED_BY_VIEWER)) - seen
    assert not stale, f"EXEMPT names routes that no longer need it: {stale}"
    assert n > 300, "the scan found fewer /api routes than the app has: is it reading the included routers?"


def test_every_investigations_route_carries_the_sign_in_refusal():
    from resource_explorer.web.visibility import require_signed_in

    paths = [(p, deps) for p, _e, deps in _routes() if p.startswith("/api/investigations")]
    assert len(paths) >= 25
    assert all(any(getattr(d, "dependency", None) is require_signed_in for d in deps) for _p, deps in paths)
