"""W8 row 24: every route that changes an investigation asks who is calling: its owner, or a member of ResourceExplorerCurators or ResourceExplorerAdmins.

Before this, only Delete checked. A signed-in person who was not the owner could add or remove members, close,
suspend or reopen it, set a disposition, bind it to an Egeria Project, promote, reclassify, relink or sync it, or
PATCH it, which includes `visibility`, so they could make someone's private investigation shared. The screen hid
some of those presses; the server did not refuse them.

Pinned here:
- each write route refuses a non-owner and anyone not signed in with 403 and words, and NOTHING changes (the row,
  its members and dispositions are read back);
- the owner and an admin can make the local changes;
- a refused PATCH leaves `visibility` as it was;
- a private investigation answers 404 to anyone else, as `GET /api/investigations/{slug}` does;
- the routes outside `/api/investigations` that change an investigation's scope (a work list's
  add-to-investigation and its investigation link, a repair's drop-membership) ask the same rule;
- a scan of the router: a NEW write route without the check fails this file until it has one, or is named as an
  exemption with its reason.
"""
from __future__ import annotations

import asyncio
import inspect

import pytest
from fastapi import HTTPException

from resource_explorer.a2a_auth import CallerIdentity, current_caller
from resource_explorer.registry import ProjectRegistry

OWNER, OTHER, ADMIN = "owen", "olive", "ada"
SLUG = "shared-study"


def _identity(user: str, role: str = "user", source: str = "app-jwt") -> CallerIdentity:
    return CallerIdentity(user_id=user, egeria_token="tok", auth_source=source, role=role)


@pytest.fixture
def registry(tmp_path, monkeypatch):
    from resource_explorer.web.routes import investigations as routes

    reg = ProjectRegistry(database_url=f"sqlite:///{tmp_path / 'r.db'}")
    reg._init_schema()
    monkeypatch.setattr(routes, "_registry", lambda: reg)
    return reg


def _as(who: str | None, role: str = "user", source: str = "app-jwt"):
    return current_caller.set(None if who is None else _identity(who, role, source))


@pytest.fixture
def shared(registry):
    """A shared investigation owned by OWNER, with one member and one disposition (visible to everyone signed in)."""
    token = _as(OWNER)
    try:
        inv = registry.create_investigation("Shared study", project_classification="StudyProject",
                                            visibility=ProjectRegistry.VISIBILITY_SHARED)
        assert inv["slug"] == SLUG and inv["created_by"] == OWNER
        ws = registry.get_or_create_working_set(SLUG)
        registry.add_working_set_member(ws["slug"], "repo", "crm-repo", membership_rationale="holds customers")
        registry.set_investigation_disposition(SLUG, "repo", "crm-repo", "tracking")
    finally:
        current_caller.reset(token)
    return SLUG


def _snapshot(registry, slug: str) -> dict:
    """Everything a write route could change, read back."""
    inv = dict(registry.get_investigation(slug, user_id="") or {})
    inv.pop("updated_at", None)
    return {"inv": inv, "members": registry.list_investigation_members(slug),
            "dispositions": registry.investigation_dispositions(slug)}


def _write_calls():
    """(name, call) for every write route on an investigation, each as the screen would call it."""
    from resource_explorer.web.routes import investigations as r

    return [
        ("add member", lambda s: r.add_member(s, r.MemberAdd(entity_type="repo", entity_slug="other-repo"))),
        ("remove member", lambda s: r.remove_member(s, "repo", "crm-repo")),
        ("close", lambda s: r.close_investigation(s)),
        ("suspend", lambda s: r.suspend_investigation(s)),
        ("reopen", lambda s: r.reopen_investigation(s)),
        ("bind Egeria project", lambda s: r.bind_egeria_project(s, r.EgeriaProjectBinding(status="unset"))),
        ("promote", lambda s: r.promote_to_egeria(s, None)),
        ("patch name", lambda s: r.update_investigation(s, r.InvestigationUpdate(display_name="Renamed"))),
        ("patch visibility", lambda s: r.update_investigation(
            s, r.InvestigationUpdate(visibility=ProjectRegistry.VISIBILITY_CREATOR_ONLY))),
        ("reclassify", lambda s: r.reclassify_investigation(s, r.ReclassifyRequest(project_classification="Campaign"))),
        ("relink members", lambda s: r.relink_members(s)),
        ("sync to Egeria", lambda s: r.sync_egeria_project(s)),
        ("set disposition", lambda s: r.set_disposition(s, "repo", "crm-repo", disposition="using")),
        ("delete", lambda s: r.delete_investigation(s, egeria=False)),
    ]


@pytest.mark.parametrize("who,role,source,words", [
    (OTHER, "user", "app-jwt", "Only the person who created this investigation"),
    (None, "user", "app-jwt", "Sign in"),
    ("anon", "user", "anonymous", "Sign in"),
], ids=["not the owner", "no caller", "anonymous"])
@pytest.mark.parametrize("name,call", _write_calls(), ids=[n for n, _ in _write_calls()])
def test_a_caller_who_is_not_the_owner_is_refused_and_nothing_changes(registry, shared, name, call, who, role,
                                                                       source, words):
    before = _snapshot(registry, shared)
    token = _as(who, role, source)
    try:
        with pytest.raises(HTTPException) as e:
            asyncio.run(call(shared))
    finally:
        current_caller.reset(token)
    assert e.value.status_code == 403, (name, e.value.detail)
    assert words in e.value.detail, (name, e.value.detail)
    assert _snapshot(registry, shared) == before, f"{name}: a refusal changed something"


def test_a_refused_patch_leaves_a_shared_investigation_shared(registry, shared):
    """The sharpest case: a non-owner must not be able to change who can see someone's investigation."""
    from resource_explorer.web.routes import investigations as r

    token = _as(OTHER)
    try:
        with pytest.raises(HTTPException) as e:
            asyncio.run(r.update_investigation(
                shared, r.InvestigationUpdate(visibility=ProjectRegistry.VISIBILITY_CREATOR_ONLY)))
    finally:
        current_caller.reset(token)
    assert e.value.status_code == 403
    assert registry.get_investigation(shared, user_id="")["visibility"] == ProjectRegistry.VISIBILITY_SHARED


def test_a_private_investigation_answers_404_to_anyone_else_as_get_does(registry):
    from resource_explorer.web.routes import investigations as r

    token = _as(OWNER)
    try:
        registry.create_investigation("Secret", project_classification="PersonalProject")
    finally:
        current_caller.reset(token)
    for who in (OTHER, ADMIN):
        token = _as(who, "admin" if who == ADMIN else "user")
        try:
            for call in (lambda: r.close_investigation("secret"), lambda: r.get_investigation("secret")):
                with pytest.raises(HTTPException) as e:
                    asyncio.run(call())
                assert e.value.status_code == 404
        finally:
            current_caller.reset(token)
    assert registry.get_investigation("secret", user_id=OWNER)["status"] == "open"


@pytest.mark.parametrize("who,role", [(OWNER, "user"), (ADMIN, "admin")], ids=["owner", "admin"])
def test_the_owner_and_an_admin_make_the_local_changes(registry, shared, who, role):
    from resource_explorer.web.routes import investigations as r

    token = _as(who, role)
    try:
        asyncio.run(r.add_member(shared, r.MemberAdd(entity_type="repo", entity_slug="other-repo")))
        asyncio.run(r.set_disposition(shared, "repo", "crm-repo", disposition="using"))
        asyncio.run(r.update_investigation(shared, r.InvestigationUpdate(display_name="Renamed")))
        asyncio.run(r.remove_member(shared, "repo", "other-repo"))
        asyncio.run(r.suspend_investigation(shared))
        asyncio.run(r.reopen_investigation(shared))
        asyncio.run(r.close_investigation(shared))
    finally:
        current_caller.reset(token)
    inv = registry.get_investigation(shared, user_id="")
    assert inv["display_name"] == "Renamed" and inv["status"] == "closed"
    assert [m["entity_slug"] for m in registry.list_investigation_members(shared)] == ["crm-repo"]


def test_an_ownerless_investigation_is_an_admins_alone(registry):
    from resource_explorer.investigation_rights import CHANGE_WORDS, change_rights

    inv = {"slug": "x", "created_by": ""}
    assert change_rights(inv, _identity(OTHER)) == (False, CHANGE_WORDS["ownerless"])
    assert change_rights(inv, _identity(ADMIN, "admin")) == (True, "")


def test_delete_and_change_ask_the_same_rule_with_their_own_words():
    from resource_explorer.investigation_delete import WORDS, delete_rights
    from resource_explorer.investigation_rights import change_rights

    inv = {"created_by": OWNER}
    for ident in (_identity(OWNER), _identity(ADMIN, "admin"), _identity(OTHER), None):
        assert delete_rights(inv, ident)[0] == change_rights(inv, ident)[0]
    assert delete_rights(inv, _identity(OTHER))[1] == WORDS["not_yours"]


# ── the routes outside /api/investigations that change an investigation's scope ─────────────────────────────────

def test_a_work_lists_add_to_investigation_asks_the_same_rule(registry, shared, monkeypatch):
    from resource_explorer.web.routes import work_lists as wl_routes

    class FakeLists:
        def __init__(self):
            self.registry = registry

        def get(self, slug):
            return {"slug": slug, "members": [{"entity_type": "repo", "entity_slug": "other-repo"}]}

    monkeypatch.setattr(wl_routes, "WorkLists", FakeLists)
    before = _snapshot(registry, shared)
    token = _as(OTHER)
    try:
        with pytest.raises(HTTPException) as e:
            asyncio.run(wl_routes.add_to_investigation("list-1", wl_routes.AddToInvestigation(investigation=shared)))
    finally:
        current_caller.reset(token)
    assert e.value.status_code == 403 and "Only the person who created" in e.value.detail
    assert _snapshot(registry, shared) == before


def _linkable_lists(registry, monkeypatch, linked: str = ""):
    """A work list (linked to `linked`, or to nothing) whose link writes are recorded, not made."""
    from resource_explorer.web.routes import work_lists as wl_routes

    writes: list[tuple[str, str]] = []

    class FakeLists:
        def __init__(self):
            self.registry = registry

        def get(self, slug):
            return {"slug": slug, "investigation": linked, "members": []}

        def set_investigation(self, slug, investigation):
            writes.append((slug, investigation))

    monkeypatch.setattr(wl_routes, "WorkLists", FakeLists)
    return wl_routes, writes


def _link(wl_routes, who: str, investigation: str):
    token = _as(who)
    try:
        return asyncio.run(wl_routes.link_investigation("list-1", wl_routes.LinkInvestigation(investigation=investigation)))
    finally:
        current_caller.reset(token)


def test_linking_a_work_list_to_an_investigation_asks_the_same_rule(registry, shared, monkeypatch):
    # Review of #1246: PUT /api/work-lists/{slug}/investigation linked a list to any investigation the caller could see.
    wl_routes, writes = _linkable_lists(registry, monkeypatch)
    with pytest.raises(HTTPException) as e:
        _link(wl_routes, OTHER, shared)
    assert e.value.status_code == 403 and "Only the person who created" in e.value.detail
    assert writes == []
    _link(wl_routes, OWNER, shared)
    assert writes == [("list-1", shared)]


def test_taking_a_work_list_off_an_investigation_asks_the_same_rule(registry, shared, monkeypatch):
    wl_routes, writes = _linkable_lists(registry, monkeypatch, linked=shared)
    with pytest.raises(HTTPException) as e:
        _link(wl_routes, OTHER, "")
    assert e.value.status_code == 403
    assert writes == []
    _link(wl_routes, OWNER, "")
    assert writes == [("list-1", "")]


def test_a_list_on_someone_elses_private_investigation_cannot_be_taken_off_it(registry, monkeypatch):
    # Review of #1246 at 2ff8adba: the current link was read through the caller's visibility filter, so a private
    # investigation read as nothing and the check was skipped. Refused now, without naming it.
    token = _as(OWNER)
    try:
        private = registry.create_investigation("Secret merger study", project_classification="StudyProject",
                                                visibility=ProjectRegistry.VISIBILITY_CREATOR_ONLY)["slug"]
    finally:
        current_caller.reset(token)
    token = _as(OTHER)
    try:
        other_inv = registry.create_investigation("Olive's own", project_classification="StudyProject",
                                                  visibility=ProjectRegistry.VISIBILITY_SHARED)["slug"]
    finally:
        current_caller.reset(token)
    wl_routes, writes = _linkable_lists(registry, monkeypatch, linked=private)
    for target in ("", other_inv):
        with pytest.raises(HTTPException) as e:
            _link(wl_routes, OTHER, target)
        assert e.value.status_code == 403
        assert e.value.detail == wl_routes.UNLINK_HIDDEN_WORDS
        assert "Secret" not in e.value.detail and private not in e.value.detail
    assert writes == []
    _link(wl_routes, OWNER, "")
    assert writes == [("list-1", "")]


def test_a_repairs_drop_membership_asks_the_same_rule(registry, shared, monkeypatch):
    from resource_explorer.web.routes import repair as repair_routes

    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, *a, **k: setattr(self, "__dict__", registry.__dict__) or None)
    before = _snapshot(registry, shared)
    token = _as(OTHER)
    try:
        with pytest.raises(HTTPException) as e:
            asyncio.run(repair_routes.drop_membership("crm-repo", shared))
    finally:
        current_caller.reset(token)
    assert e.value.status_code == 403
    assert _snapshot(registry, shared) == before


# ── the scan: a new write route without the check fails the build ───────────────────────────────────────────────

#: Write routes on /api/investigations that do NOT ask "may this caller change this investigation?", each with why.
EXEMPT = {
    ("POST", "/"): "creates a new investigation: there is no owner yet; the creator becomes its owner",
    ("POST", "/{slug}/journal/publish"): "sends the signed-in author's OWN journal entries, nobody else's (its own "
                                         "author check, 401); it changes nothing in the investigation's row",
}
#: What a checked route calls before it writes. ``owner_rights(`` is the stricter rule of set-owner: a Portal admin
#: or curator only, never the owner (``investigation_rights.owner_rights``).
CHECKS = ("_require_change(", "_delete_context(", "owner_rights(")


def test_every_write_route_on_investigations_asks_the_owner_rule():
    from fastapi.routing import APIRoute

    from resource_explorer.web.routes import investigations as r

    unchecked, seen = [], set()
    for route in r.router.routes:
        if not isinstance(route, APIRoute):
            continue
        for method in sorted(route.methods & {"POST", "PUT", "PATCH", "DELETE"}):
            key = (method, route.path)
            seen.add(key)
            if key in EXEMPT:
                continue
            if not any(c in inspect.getsource(route.endpoint) for c in CHECKS):
                unchecked.append(f"{method} {route.path}")
    assert not unchecked, (f"write routes on /api/investigations with no owner check: {unchecked}. Call "
                           "_require_change(slug) before writing, or add the route to EXEMPT with its reason.")
    assert set(EXEMPT) <= seen, f"EXEMPT names routes that no longer exist: {set(EXEMPT) - seen}"
    assert len(seen) >= 15, "the scan found fewer write routes than the router has: is it reading the router?"


def test_the_scope_routes_outside_investigations_ask_it_too():
    from resource_explorer.web.routes import repair, work_lists

    for fn in (work_lists.add_to_investigation, repair.drop_membership):
        assert "caller_refusal(" in inspect.getsource(fn), fn.__name__
