"""The investigation page's rights (the investigation-rights UX brief, parts a and b1).

Pinned:
- ``GET /api/investigations/{slug}`` says what this caller may do, from the same rule every write route asks:
  ``rights.can_change`` with the refusal's words, and ``rights.can_set_owner``;
- ``PUT /api/investigations/{slug}/owner`` is a Portal admin's or curator's act alone: the owner, anyone else and
  anyone signed out are refused with words, and nothing changes;
- an admin can give an ownerless investigation an owner, who can then change it; the act is a
  ``define / set_owner`` decision naming the old and the new owner;
- a blank owner is refused; a missing investigation is 404.
"""
from __future__ import annotations

import asyncio
import json

import pytest
from fastapi import HTTPException

from resource_explorer.a2a_auth import CallerIdentity, current_caller
from resource_explorer.investigation_rights import CHANGE_WORDS, OWNER_WORDS
from resource_explorer.registry import ProjectRegistry

OWNER, OTHER, ADMIN = "owen", "olive", "ada"


def _as(who, role="user"):
    return current_caller.set(None if who is None else CallerIdentity(user_id=who, egeria_token="t",
                                                                       auth_source="app-jwt", role=role))


@pytest.fixture
def reg(tmp_path, monkeypatch):
    from resource_explorer.web.routes import investigations as routes

    url = f"sqlite:///{tmp_path / 'r.db'}"
    monkeypatch.setenv("REGISTRY_DATABASE_URL", url)
    r = ProjectRegistry(database_url=url)
    r._init_schema()
    monkeypatch.setattr(routes, "_registry", lambda: r)
    token = _as(OWNER)
    try:
        r.create_investigation("Study", project_classification="StudyProject")
    finally:
        current_caller.reset(token)
    with r._conn() as c:
        c.execute("INSERT INTO investigations (slug, display_name, created_by, created_at, status, visibility) "
                  "VALUES ('orphan', 'Orphan', '', '2026-01-01T00:00:00+00:00', 'open', 'shared')")
    return r


def _run(who, role, coro_fn):
    token = _as(who, role)
    try:
        return asyncio.run(coro_fn())
    finally:
        current_caller.reset(token)


def _get(slug, who, role="user"):
    from resource_explorer.web.routes import investigations as r

    return _run(who, role, lambda: r.get_investigation(slug))["rights"]


def _set_owner(slug, owner, who, role="user"):
    from resource_explorer.web.routes import investigations as r

    return _run(who, role, lambda: r.set_owner(slug, r.OwnerBody(owner=owner)))


def test_the_get_says_what_this_caller_may_change(reg):
    from resource_explorer.investigation_delete import WORDS as DELETE_WORDS

    yes = {"can_delete": True, "delete_words": ""}
    assert _get("study", OWNER) == {"can_change": True, "words": "", "can_set_owner": False, "owner": OWNER, **yes}
    assert _get("study", OTHER) == {"can_change": False, "words": CHANGE_WORDS["not_yours"],
                                    "can_delete": False, "delete_words": DELETE_WORDS["not_yours"],
                                    "can_set_owner": False, "owner": OWNER}
    assert _get("study", ADMIN, "admin") == {"can_change": True, "words": "", "can_set_owner": True, "owner": OWNER,
                                             **yes}
    assert _get("orphan", OTHER)["delete_words"] == DELETE_WORDS["ownerless"], "Delete's own words, from its rule"
    assert _get("orphan", OTHER)["words"] == CHANGE_WORDS["ownerless"]
    assert "give it an owner" in CHANGE_WORDS["ownerless"], "an ownerless one says who can give it an owner"
    assert _get("orphan", ADMIN, "curator")["can_set_owner"] is True


@pytest.mark.parametrize(("who", "role", "words"), [
    (OWNER, "user", OWNER_WORDS["not_admin"]),
    (OTHER, "user", OWNER_WORDS["not_admin"]),
    (None, "user", OWNER_WORDS["sign_in"]),
])
def test_only_an_admin_or_curator_sets_an_owner(reg, who, role, words):
    with pytest.raises(HTTPException) as e:
        _set_owner("orphan", OTHER, who, role)
    assert (e.value.status_code, e.value.detail) == (403, words)
    with reg._conn() as c:
        assert c.execute("SELECT created_by FROM investigations WHERE slug = 'orphan'").fetchone()[0] == ""
        assert c.execute("SELECT COUNT(*) FROM decisions WHERE action = 'set_owner'").fetchone()[0] == 0


def test_an_admin_gives_an_ownerless_investigation_an_owner_who_can_then_change_it(reg):
    out = _set_owner("orphan", " olive ", ADMIN, "admin")
    assert out["created_by"] == OTHER
    assert _get("orphan", OTHER)["can_change"] is True
    with reg._conn() as c:
        row = dict(c.execute("SELECT * FROM decisions WHERE action = 'set_owner'").fetchone())
    assert (row["kind"], row["actor"], row["entity_slug"]) == ("define", ADMIN, "orphan")
    assert json.loads(row["choice_json"])["owner"] == {"old": "", "new": OTHER}


def test_a_blank_owner_and_a_missing_investigation_are_refused(reg):
    with pytest.raises(HTTPException) as e:
        _set_owner("orphan", "  ", ADMIN, "admin")
    assert e.value.status_code == 422
    with pytest.raises(HTTPException) as e:
        _set_owner("nope", OTHER, ADMIN, "admin")
    assert e.value.status_code == 404
