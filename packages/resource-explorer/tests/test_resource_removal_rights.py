"""Who may remove a registered resource (``resource_rights``): one rule, asked by every removal route before it writes.

The project owner's rule (2026-12-14, "b1", amending "b"): a member of ResourceExplorerCurators or ResourceExplorerAdmins, OR someone who can change EVERY
investigation that holds the resource, private ones included. A resource in no investigation can only be removed by an
admin or curator. Signed out: refused.

Pinned here, for every removal route:
- an admin and a curator may remove; the owner of every investigation holding the resource may; a signed-in person who
  owns no holding investigation may not; nobody but an admin or curator may remove a resource in no investigation;
  a caller who is not signed in may not;
- owning one holder is not enough when another person's investigation (shared or private) also holds it, and the
  words name no private investigation;
- a refusal is 403 with the words, and NOTHING changes (the row is read back);
- `children=remove` checks the file system AND every part first: one refused part refuses the whole request, names
  it, and nothing is removed;
- P1's press keeps rule "b" (any holder the caller can change) and its words;
- the read route the screens ask (`GET /api/resource-rights/{kind}/{slug}/removal`) gives the same words;
- a scan of the app: a NEW DELETE route that removes a resource without asking fails this file until it asks, or is
  named in EXEMPT with its reason.
"""
from __future__ import annotations

import asyncio
import inspect
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from resource_explorer import resource_rights as rr
from resource_explorer.a2a_auth import CallerIdentity, current_caller
from resource_explorer.registry import (
    DatabaseEntity,
    DatabaseServer,
    FileSystemEntity,
    Project,
    ProjectRegistry,
)

OWNER, OTHER, CURATOR, ADMIN = "owen", "olive", "cora", "ada"
INV = "holding-study"


def _identity(user: str, role: str = "user") -> CallerIdentity:
    return CallerIdentity(user_id=user, egeria_token="tok", auth_source="app-jwt", role=role)


CALLERS = {
    "admin": lambda: _identity(ADMIN, "admin"),
    "curator": lambda: _identity(CURATOR, "curator"),
    "owner": lambda: _identity(OWNER),
    "non_owner": lambda: _identity(OTHER),
    "signed_out": lambda: None,
}


@pytest.fixture
def reg(tmp_path, monkeypatch):
    r = ProjectRegistry(database_url=f"sqlite:///{tmp_path / 'r.db'}")
    r._init_schema()
    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, *a, **k: setattr(self, "__dict__", r.__dict__) or None)
    r.add(Project(slug="crm", display_name="CRM", github_url="https://github.com/x/crm", collections=[]))
    r.register_database(DatabaseEntity(slug="sales", display_name="Sales", db_type="postgresql", host="localhost",
                                       port=5432, database_name="sales"))
    r.register_filesystem(FileSystemEntity(slug="share", display_name="Share", local_mount_point="/tmp/rr-share"))
    r.register_server(DatabaseServer(slug="pg-main", display_name="PG main"))
    r.create_discovery_source("cncf", "CNCF", "list", {"urls": ["https://github.com/x/y"]})
    from resource_explorer.open_data.store import OpenDataStore

    OpenDataStore(r).add_portal(slug="data-gov", display_name="Data gov", api_kind="CKAN",
                                base_url="https://catalog.example.org")
    return r


def _as(who):
    return current_caller.set(who)


def _hold(reg, *members, owner=OWNER, name="Holding study"):
    """An investigation owned by `owner` that holds `members` [(kind, slug)]: shared, so everyone can see it."""
    token = _as(_identity(owner))
    try:
        inv = reg.create_investigation(name, project_classification="StudyProject",
                                       visibility=ProjectRegistry.VISIBILITY_SHARED)
        ws = reg.get_or_create_working_set(inv["slug"])
        for kind, slug in members:
            reg.add_working_set_member(ws["slug"], kind, slug)
    finally:
        current_caller.reset(token)
    return inv["slug"]


def _call(fn, *args, **kwargs):
    out = fn(*args, **kwargs)
    return asyncio.run(out) if inspect.iscoroutine(out) else out


def _portal_request(who):
    return SimpleNamespace(who=who)


@pytest.fixture
def signed_in_portal(monkeypatch):
    """`remove_portal` reads the session itself (this router answers 401 signed out): follow the caller set here."""
    from resource_explorer.a2a_auth import caller

    monkeypatch.setattr("resource_explorer.auth.get_current_user",
                        lambda request: ({"user_id": caller().user_id} if caller() else None))


# (name, entity kind, slug, holdable, remove(), exists())
def _routes(reg):
    from resource_explorer.open_data.store import OpenDataStore
    from resource_explorer.web.routes import databases, db_servers, discovery, filesystems, open_data, projects

    reg.catalog_sub_resource("repo", "crm", "docs", "folder")
    return [
        ("filesystem", "filesystem", "share", True,
         lambda: filesystems.delete_filesystem("share"), lambda: reg.filesystem_exists("share")),
        ("database", "database", "sales", True,
         lambda: databases.remove_database("sales"), lambda: reg.get_database("sales", allow_unreadable=True)),
        ("repo", "repo", "crm", True,
         lambda: projects.remove_project("crm"), lambda: reg.get("crm")),
        ("repo_part", "repo", "crm", True,
         lambda: projects.uncatalog_sub_resource("crm", "docs"), lambda: reg.list_sub_resources("repo", "crm")),
        ("server", "server", "pg-main", False,
         lambda: db_servers.remove_server("pg-main"), lambda: reg.get_server("pg-main")),
        ("discovery_source", "discovery_source", "cncf", False,
         lambda: discovery.delete_discovery_source("cncf"), lambda: reg.get_discovery_source("cncf")),
        ("portal", "portal", "data-gov", False,
         lambda: open_data.remove_portal("data-gov", _portal_request(None)),
         lambda: OpenDataStore(reg).get_portal("data-gov")),
    ]


ROUTE_NAMES = ["filesystem", "database", "repo", "repo_part", "server", "discovery_source", "portal"]


def _route(reg, name):
    return next(r for r in _routes(reg) if r[0] == name)


def _run_as(who, remove):
    token = _as(who)
    try:
        with patch("resource_explorer.vector_store_pg.MultiCollectionStore"):
            return _call(remove)
    finally:
        current_caller.reset(token)


def _expect_refused(who, remove, exists, words):
    with pytest.raises(HTTPException) as e:
        _run_as(who, remove)
    status = e.value.status_code
    if who is None and words is None:            # the portal router answers 401 signed out, before the rule
        assert status == 401
    else:
        assert status == 403 and e.value.detail == words
    assert exists(), "a refused removal changed something"


@pytest.mark.parametrize("name", ROUTE_NAMES)
@pytest.mark.parametrize("who", ["admin", "curator"])
def test_an_admin_or_curator_may_remove(reg, signed_in_portal, name, who):
    _, kind, slug, holdable, remove, exists = _route(reg, name)
    if holdable:
        _hold(reg, (kind, slug))
    _run_as(CALLERS[who](), remove)
    assert not exists()


@pytest.mark.parametrize("name", [n for n in ROUTE_NAMES if n not in ("server", "discovery_source", "portal")])
def test_the_owner_of_an_investigation_holding_it_may_remove(reg, name):
    _, kind, slug, _h, remove, exists = _route(reg, name)
    _hold(reg, (kind, slug))
    _run_as(CALLERS["owner"](), remove)
    assert not exists()


@pytest.mark.parametrize("name", [n for n in ROUTE_NAMES if n not in ("server", "discovery_source", "portal")])
def test_a_non_owner_is_refused_with_words_and_nothing_changes(reg, name):
    _, kind, slug, _h, remove, exists = _route(reg, name)
    _hold(reg, (kind, slug))
    _expect_refused(CALLERS["non_owner"](), remove, exists,
                    rr.WORDS["not_every"].format(kind=rr.KIND_NOUN[kind], action=rr.REMOVE))


@pytest.mark.parametrize("name", [n for n in ROUTE_NAMES if n not in ("server", "discovery_source", "portal")])
def test_a_resource_in_no_investigation_is_an_admins_or_curators_alone(reg, name):
    _, kind, slug, _h, remove, exists = _route(reg, name)
    _hold(reg, ("repo", "something-else"))      # the caller owns an investigation, just not one holding this
    _expect_refused(CALLERS["owner"](), remove, exists,
                    rr.WORDS["no_owner"].format(kind=rr.KIND_NOUN[kind], action=rr.REMOVE))


@pytest.mark.parametrize("name", ["server", "discovery_source", "portal"])
def test_a_kind_no_investigation_holds_is_an_admins_or_curators_alone(reg, signed_in_portal, name):
    _, kind, _slug, _h, remove, exists = _route(reg, name)
    for who in ("owner", "non_owner"):
        _expect_refused(CALLERS[who](), remove, exists,
                        rr.WORDS["not_held"].format(kind=rr.KIND_NOUN[kind], action=rr.REMOVE))


@pytest.mark.parametrize("name", ROUTE_NAMES)
def test_signed_out_is_refused_and_nothing_changes(reg, signed_in_portal, name):
    _, kind, slug, holdable, remove, exists = _route(reg, name)
    if holdable:
        _hold(reg, (kind, slug))
    words = None if name == "portal" else rr.WORDS["sign_in"].format(action=rr.REMOVE, kind=rr.KIND_NOUN[kind])
    _expect_refused(None, remove, exists, words)


def _private(reg, owner, name, *members):
    """An investigation private to `owner` holding `members` [(kind, slug)]."""
    token = _as(_identity(owner))
    try:
        inv = reg.create_investigation(name, project_classification="StudyProject",
                                       visibility=ProjectRegistry.VISIBILITY_CREATOR_ONLY)
        ws = reg.get_or_create_working_set(inv["slug"])
        for kind, slug in members:
            reg.add_working_set_member(ws["slug"], kind, slug)
    finally:
        current_caller.reset(token)
    return inv


OTHERS = rr.WORDS["others"].format(kind="database", action=rr.REMOVE)
NOT_EVERY = rr.WORDS["not_every"].format(kind="database", action=rr.REMOVE)


def test_held_by_my_shared_investigation_and_someone_elses_private_one_is_refused_without_naming_it(reg):
    from resource_explorer.web.routes import databases

    _hold(reg, ("database", "sales"))                                    # OWNER's shared investigation
    hidden = _private(reg, OTHER, "Olive's secret plan", ("database", "sales"))
    assert [i["investigation_slug"] for i in rr.holding_investigations(reg, "database", "sales", _identity(OWNER))] \
        == [INV], "the caller cannot see the private one"
    with pytest.raises(HTTPException) as e:
        _run_as(_identity(OWNER), lambda: databases.remove_database("sales"))
    assert e.value.status_code == 403 and e.value.detail == OTHERS
    assert hidden["slug"] not in e.value.detail and "secret" not in e.value.detail.lower()
    assert reg.get_database("sales", allow_unreadable=True), "nothing changed"
    assert rr.removal_refusal(reg, "database", "sales", _identity(CURATOR, "curator")) == ""


def test_held_by_my_investigation_and_another_persons_shared_one_is_refused(reg):
    _hold(reg, ("database", "sales"))
    _hold(reg, ("database", "sales"), owner=OTHER, name="Olive's study")
    assert rr.refusal(reg, "database", "sales", _identity(OWNER)) == OTHERS
    assert rr.refusal(reg, "database", "sales", _identity(OTHER)) == OTHERS


def test_held_only_by_my_own_investigations_is_mine_to_remove(reg):
    from resource_explorer.web.routes import databases

    _hold(reg, ("database", "sales"))
    _private(reg, OWNER, "My private notes", ("database", "sales"))
    _run_as(_identity(OWNER), lambda: databases.remove_database("sales"))
    assert not reg.get_database("sales", allow_unreadable=True)


def test_held_only_by_someone_elses_private_investigation_is_not_in_no_investigation(reg):
    _private(reg, OWNER, "Mine alone", ("database", "sales"))
    assert rr.refusal(reg, "database", "sales", _identity(OTHER)) == NOT_EVERY
    assert "Mine alone" not in NOT_EVERY
    assert rr.refusal(reg, "database", "sales", _identity(OWNER)) == ""


def test_a_member_is_found_under_either_spelling_of_its_slug(reg):
    reg.register_database(DatabaseEntity(slug="sales_eu", display_name="Sales EU", db_type="postgresql",
                                         host="localhost", port=5432, database_name="sales_eu"))
    _hold(reg, ("database", "sales_eu"))               # the row's underscores ...
    assert rr.refusal(reg, "database", "sales-eu", _identity(OWNER)) == ""   # ... found from the URL's dashes
    assert rr.refusal(reg, "database", "sales-eu", _identity(OTHER)) == NOT_EVERY


# ── children=remove ─────────────────────────────────────────────────────────────────────────────────────────────────

def _part(reg, slug, locator):
    reg.register_filesystem(FileSystemEntity(slug=slug, display_name=slug, local_mount_point=f"/tmp/rr-share/{locator}"))
    reg.set_resource_parent("filesystem", slug, parent_kind="filesystem", parent_slug="share", parent_locator=locator)


def test_one_refused_part_refuses_the_whole_removal_and_nothing_is_removed(reg):
    from resource_explorer.web.routes import filesystems

    _part(reg, "share_a", "a")
    _part(reg, "share_b", "b")
    _hold(reg, ("filesystem", "share"), ("filesystem", "share_a"))              # OWNER holds the parent and part a
    _hold(reg, ("filesystem", "share_b"), owner=OTHER, name="Olive's study")   # part b is someone else's
    with pytest.raises(HTTPException) as e:
        _run_as(_identity(OWNER), lambda: filesystems.delete_filesystem("share", children="remove"))
    assert e.value.status_code == 403
    assert e.value.detail.startswith("Nothing was removed: you cannot remove share_b.")
    assert rr.WORDS["not_every"].format(kind="file system", action=rr.REMOVE) in e.value.detail
    assert all(reg.filesystem_exists(s) for s in ("share", "share_a", "share_b"))


def test_children_remove_goes_through_when_every_part_may_go(reg):
    from resource_explorer.web.routes import filesystems

    _part(reg, "share_a", "a")
    _hold(reg, ("filesystem", "share"), ("filesystem", "share_a"))
    out = _run_as(_identity(OWNER), lambda: filesystems.delete_filesystem("share", children="remove"))
    assert out["children_removed"] == ["share_a"]
    assert not reg.filesystem_exists("share") and not reg.filesystem_exists("share_a")


def test_children_keep_asks_about_the_parent_only(reg):
    from resource_explorer.web.routes import filesystems

    _part(reg, "share_b", "b")
    _hold(reg, ("filesystem", "share"))
    _hold(reg, ("filesystem", "share_b"), owner=OTHER, name="Olive's study")
    out = _run_as(_identity(OWNER), lambda: filesystems.delete_filesystem("share"))
    assert out["children_kept"] == ["share_b"] and reg.filesystem_exists("share_b")


def test_a_missing_resource_is_still_404(reg):
    from resource_explorer.web.routes import databases, filesystems

    for remove in (lambda: filesystems.delete_filesystem("nope"), lambda: databases.remove_database("nope")):
        with pytest.raises(HTTPException) as e:
            _run_as(_identity(OTHER), remove)
        assert e.value.status_code == 404


# ── P1's press and the screens' read ────────────────────────────────────────────────────────────────────────────────

def test_p1s_press_keeps_rule_b_with_its_own_words(reg):
    from resource_explorer import sub_resources as sr

    assert sr.press_refusal(reg, "share", _identity(OWNER)) == sr.WORDS["no_owner"]
    _hold(reg, ("filesystem", "share"))
    assert sr.press_refusal(reg, "share", _identity(OTHER)) == sr.WORDS["not_owner"]
    assert sr.press_refusal(reg, "share", _identity(OWNER)) == ""
    assert sr.press_refusal(reg, "share", _identity(CURATOR, "curator")) == ""
    assert sr.press_refusal(reg, "share", None) == sr.WORDS["sign_in"]
    _hold(reg, ("filesystem", "share"), owner=OTHER, name="Olive's study")   # another holder: the press still may
    assert sr.press_refusal(reg, "share", _identity(OWNER)) == ""


def test_the_screens_read_gives_the_same_words(reg):
    from resource_explorer.web.routes import resource_rights as route

    _hold(reg, ("database", "sales"))
    for who, words in ((_identity(OTHER), NOT_EVERY),
                       (_identity(OWNER), ""), (_identity(ADMIN, "admin"), "")):
        token = _as(who)
        try:
            assert route.removal("database", "sales") == {"refusal": words}
        finally:
            current_caller.reset(token)


# ── the scan: a new resource-removal route without the check fails the build ───────────────────────────────────────

#: DELETE routes in RE's app that do NOT ask ``resource_rights``, each with why. They remove something that is not a
#: registered resource, or are investigation-scoped or personal and have their own rule.
EXEMPT = {
    "/api/investigations/{slug}": "an investigation, not a resource: its own owner rule (investigation_delete)",
    "/api/investigations/{slug}/members/{entity_type}/{entity_slug}": "scope of an investigation: _require_change",
    "/api/admin/repair/repos/{slug}/memberships/{investigation_slug}": "scope of an investigation: caller_refusal",
    "/api/work-lists/{slug}": "a work list: its own owner rule",
    "/api/work-lists/{slug}/members/{entity_slug}": "a work list's member, not a resource",
    "/api/curate/notes/{note_id}": "a curator note: its author's",
    "/api/curate/tags/{entity_type}/{slug}/{tag}": "a tag: curation access (authorize_curation_change)",
    "/api/feedback/resource_feedback/{row_id}": "a feedback row: an admin's (_require_admin)",
    "/api/aliases/{alias}": "a name alias, not a resource",
    "/api/schedules/{entity_type}/{slug}/{analysis_id}": "a schedule, not the resource: whoever may save it (_require_schedule_rights)",
    "/api/projects/groups/{slug}": "a group, not a resource: its own author check (_require_group_author)",
    "/api/analyses/annotation-types/{type_name}": "an annotation type: configuration",
    "/api/doc-sources/{entity_type}/{slug}/{source_id}": "a document source attached to a resource, not the resource",
    "/api/databases/{slug}/preview/credential": "the caller's own held preview credential, not the resource",
    "/api/databases/{slug}/logins/{login_id}": "a login the caller saved, not the resource: its owner only (database_logins)",
    "/api/api-reference/{slug}/instance": "an API address on a repository: require_resource_write (unlink)",
}

#: What a route must call to count as asking.
CHECKS = ("require_removal(", "removal_refusal(", "removal_refusals(")


def _delete_routes(routes, prefix=""):
    """(path, endpoint) of every DELETE route, through included routers (FastAPI keeps each as its own router with a
    prefix, or flattens it into APIRoutes, depending on the version)."""
    from fastapi.routing import APIRoute

    for route in routes:
        if isinstance(route, APIRoute):
            if "DELETE" in route.methods:
                yield prefix + route.path, route.endpoint
        elif hasattr(route, "original_router"):
            yield from _delete_routes(route.original_router.routes, prefix + (route.include_context.prefix or ""))


def test_every_resource_removal_route_asks_the_rule():
    from resource_explorer.web.app import app

    unchecked, seen = [], set()
    for path, endpoint in _delete_routes(app.routes):
        if not path.startswith("/api/"):
            continue
        seen.add(path)
        if path in EXEMPT:
            continue
        if not any(c in inspect.getsource(endpoint) for c in CHECKS):
            unchecked.append(path)
    assert not unchecked, ("DELETE routes that do not ask resource_rights: " + ", ".join(unchecked) + ". Call "
                           "resource_rights.require_removal(...) before writing, or add the route to EXEMPT with why.")
    assert set(EXEMPT) <= seen, f"EXEMPT names routes that no longer exist: {set(EXEMPT) - seen}"
    assert len(seen) >= 20, "the scan found fewer DELETE routes than the app has: is it reading the app?"
