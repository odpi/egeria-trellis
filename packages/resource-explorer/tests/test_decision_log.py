"""The decision trace's plumbing (D0): one row per choice, in the action's own transaction, under the root's visibility.

Pinned here (the write points themselves are pinned in test_decision_write_points.py):
- a choice writes exactly one row, with actor, root, kind, action, offer, choice and schema_version 2;
- a failed action writes no row, and what it had already written stands as it did before the trace;
- a failed decision row rolls the action back;
- a write on another thread never joins the scope (it keeps its own connection, as before);
- the root comes from the request (header or route), never membership; a root the caller cannot see is `unfiled`;
- the offer is never `{}`: NOT_RECORDED says the absence; a long string (contents, not a reference) is refused;
- the read obeys visibility: a private investigation's decisions are its owner's;
- an activity row written in the scope carries actor and root, and is the decision's request_id; older activity rows
  (no such columns written) read back fine.
"""
from __future__ import annotations

import json
import sqlite3
import threading

import pytest

from resource_explorer import decision_log as dl
from resource_explorer.a2a_auth import CallerIdentity, current_caller
from resource_explorer.registry import ActivityEntry, Project, ProjectRegistry

OWNER, OTHER = "owen", "olive"


def _identity(user: str, role: str = "user") -> CallerIdentity:
    return CallerIdentity(user_id=user, egeria_token="tok", auth_source="app-jwt", role=role)


@pytest.fixture
def reg(tmp_path):
    r = ProjectRegistry(database_url=f"sqlite:///{tmp_path / 'r.db'}")
    r._init_schema()
    r.add(Project(slug="crm", display_name="CRM", github_url="https://github.com/x/crm", collections=[]))
    return r


@pytest.fixture
def as_owner():
    token = current_caller.set(_identity(OWNER))
    yield
    current_caller.reset(token)


def _rows(reg):
    with reg._conn() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM decisions ORDER BY ts").fetchall()]


def _inv(reg, name, *, private=False, owner=OWNER):
    token = current_caller.set(_identity(owner))
    try:
        return reg.create_investigation(name, project_classification="StudyProject",
                                        visibility=(ProjectRegistry.VISIBILITY_CREATOR_ONLY if private
                                                    else ProjectRegistry.VISIBILITY_SHARED))["slug"]
    finally:
        current_caller.reset(token)


def test_one_choice_writes_one_row_with_its_parts(reg, as_owner):
    inv = _inv(reg, "Study")
    with dl.decision(reg, "disposition", "set", entity_type="repo", entity_slug="crm", stage="scouting",
                     offer={"options": ["using", "tracking"]}, choice={"disposition": "using"},
                     root_type="investigation", root_slug=inv):
        reg.set_disposition("https://github.com/x/crm", "using", resource_slug="crm")
    [row] = _rows(reg)
    assert (row["actor"], row["root_type"], row["root_slug"]) == (OWNER, "investigation", inv)
    assert (row["entity_type"], row["entity_slug"], row["stage"], row["kind"], row["action"]) == \
        ("repo", "crm", "scouting", "disposition", "set")
    assert json.loads(row["offer_json"]) == {"options": ["using", "tracking"]}
    assert json.loads(row["choice_json"]) == {"disposition": "using"}
    assert row["schema_version"] == dl.SCHEMA_VERSION == 2
    assert row["visibility"] == "shared" and row["reason_code"] == "" and row["reason_text"] == ""


def test_a_failed_action_writes_no_row_and_its_earlier_writes_stand_as_before(reg, as_owner):
    with pytest.raises(RuntimeError), dl.decision(reg, "disposition", "set", offer=dl.NOT_RECORDED, choice={"disposition": "using"}):
        reg.set_disposition("https://github.com/x/crm", "using", resource_slug="crm")
        raise RuntimeError("the action failed after one write")
    assert _rows(reg) == []
    assert reg.get_disposition("https://github.com/x/crm")["disposition"] == "using", \
        "a write made before the failure stands, as it did when it had its own connection"


def test_a_failed_decision_row_rolls_the_action_back(reg, as_owner):
    with pytest.raises(ValueError), dl.decision(reg, "disposition", "set", offer={}, choice={"disposition": "using"}):
        reg.set_disposition("https://github.com/x/crm", "using", resource_slug="crm")
    assert _rows(reg) == []
    assert not (reg.get_disposition("https://github.com/x/crm") or {}).get("disposition")


def test_a_write_inside_that_fails_rolls_back_only_itself(reg, as_owner):
    with dl.decision(reg, "disposition", "set", offer=dl.NOT_RECORDED, choice={"disposition": "using"}):
        reg.set_disposition("https://github.com/x/crm", "using", resource_slug="crm")
        with pytest.raises(sqlite3.OperationalError), reg._conn() as conn:
            conn.execute("INSERT INTO no_such_table VALUES (1)")
    assert len(_rows(reg)) == 1
    assert reg.get_disposition("https://github.com/x/crm")["disposition"] == "using"


def test_another_thread_keeps_its_own_connection(reg, as_owner):
    seen = {}

    def other():
        seen["count"] = len(_rows(reg))      # its own connection: it cannot see the open transaction's row

    with dl.decision(reg, "disposition", "set", offer=dl.NOT_RECORDED, choice={"disposition": "using"}):
        reg.set_disposition("https://github.com/x/crm", "using", resource_slug="crm")
        t = threading.Thread(target=other)
        t.start()
        t.join(10)
    assert seen == {"count": 0}
    assert len(_rows(reg)) == 1


def test_a_skipped_decision_writes_nothing(reg, as_owner):
    with dl.decision(reg, "disposition", "set", offer=dl.NOT_RECORDED, choice={"disposition": "using"}) as d:
        d.skip = True
    assert _rows(reg) == []


# ── the root ────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_root_comes_from_the_request_header(reg, as_owner):
    inv = _inv(reg, "Header study")
    token = dl.REQUEST_ROOT.set(f"investigation:{inv}")
    try:
        assert dl.request_root(reg) == dl.Root("investigation", inv, "shared")
    finally:
        dl.REQUEST_ROOT.reset(token)
    assert dl.request_root(reg) == dl.Root(), "no header: unfiled"


def test_a_root_the_caller_cannot_see_is_unfiled(reg, as_owner):
    hidden = _inv(reg, "Olive's own", private=True, owner=OTHER)
    assert dl.resolve_root(reg, "investigation", hidden) == dl.Root()
    assert dl.resolve_root(reg, "investigation", "no-such-thing") == dl.Root()
    mine = _inv(reg, "Mine", private=True)
    assert dl.resolve_root(reg, "investigation", mine) == dl.Root("investigation", mine, "creator-only")


def test_a_work_list_root_takes_its_investigations_visibility(reg, as_owner):
    from resource_explorer.work_lists import WorkLists

    mine = _inv(reg, "Private study", private=True)
    wl = WorkLists(reg).create("Candidates", [], investigation=mine)
    loose = WorkLists(reg).create("Loose", [])
    assert dl.resolve_root(reg, "work_list", wl["slug"]) == dl.Root("work_list", wl["slug"], "creator-only")
    assert dl.resolve_root(reg, "work_list", loose["slug"]) == dl.Root("work_list", loose["slug"], "shared")


# ── the offer and choice ────────────────────────────────────────────────────────────────────────────────────────────

def test_an_absent_offer_is_said_never_empty(reg, as_owner):
    with dl.decision(reg, "publish", "publish", offer=dl.NOT_RECORDED, choice={"published": True}):
        pass
    assert json.loads(_rows(reg)[0]["offer_json"]) == {"not_recorded": True}
    for empty in ({}, None):
        with pytest.raises(ValueError), dl.decision(reg, "publish", "publish", offer=empty, choice={"published": True}):
            pass


def test_contents_are_refused(reg, as_owner):
    page = "x" * (dl.MAX_VALUE_CHARS + 1)
    with pytest.raises(dl.DecisionValueRefused), dl.decision(reg, "feedback", "give", offer={"answer_id": "a1"}, choice={"text": page}):
        pass
    assert _rows(reg) == []


def test_an_unknown_kind_or_action_is_refused(reg, as_owner):
    for kind, action in (("nonsense", "set"), ("disposition", "nonsense")):
        with pytest.raises(ValueError), dl.decision(reg, kind, action, offer=dl.NOT_RECORDED, choice={"x": 1}):
            pass


def test_no_signed_in_person_is_the_service_actor_never_blank(reg):
    with dl.decision(reg, "dismiss_rfa", "dismiss", offer={"rfa_id": "r1"}, choice={"dismissed": True}):
        pass
    assert _rows(reg)[0]["actor"] == dl.SERVICE_ACTOR


# ── reading back ────────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_private_investigations_decisions_are_its_owners(reg):
    private = _inv(reg, "Secret", private=True)
    shared = _inv(reg, "Open")
    token = current_caller.set(_identity(OWNER))
    try:
        for root in (private, shared):
            with dl.decision(reg, "scope", "set", offer=dl.NOT_RECORDED, choice={"x": root},
                             root_type="investigation", root_slug=root):
                pass
        assert len(dl.list_decisions(reg)) == 2
    finally:
        current_caller.reset(token)
    seen_by_other = dl.list_decisions(reg, user_id=OTHER)
    assert [r["root_slug"] for r in seen_by_other] == [shared]
    assert dl.list_decisions(reg, root_slug=private, user_id=OTHER) == []
    assert [r["root_slug"] for r in dl.list_decisions(reg, root_slug=private, user_id=OWNER)] == [private]


def test_a_deleted_roots_rows_answer_by_their_stored_visibility(reg):
    rows = [{"actor": OWNER, "root_type": "investigation", "root_slug": "gone", "visibility": "creator-only"},
            {"actor": OWNER, "root_type": "investigation", "root_slug": "gone", "visibility": "shared"}]
    assert [dl.visible_to(reg, r, OTHER) for r in rows] == [False, True]
    assert dl.visible_to(reg, rows[0], OWNER) is True


def test_the_read_filters_and_pages(reg, as_owner):
    for i in range(5):
        with dl.decision(reg, "disposition", "set", entity_type="repo", entity_slug=f"r{i}",
                         offer=dl.NOT_RECORDED, choice={"i": i}):
            pass
    got = dl.list_decisions(reg, limit=2, offset=1)
    assert [r["choice"]["i"] for r in got] == [3, 2]
    assert [r["entity_slug"] for r in dl.list_decisions(reg, entity_slug="r0")] == ["r0"]


def test_the_read_route_obeys_visibility(reg):
    from resource_explorer.web.routes import decisions as route

    private = _inv(reg, "Secret", private=True)
    token = current_caller.set(_identity(OWNER))
    try:
        with dl.decision(reg, "scope", "set", offer=dl.NOT_RECORDED, choice={"x": 1},
                         root_type="investigation", root_slug=private):
            pass
    finally:
        current_caller.reset(token)
    import unittest.mock as um

    with um.patch("resource_explorer.registry.ProjectRegistry.__init__",
                  lambda self, *a, **k: setattr(self, "__dict__", reg.__dict__) or None):
        for who, n in ((OWNER, 1), (OTHER, 0)):
            token = current_caller.set(_identity(who))
            try:
                assert len(route.list_decisions(limit=100, offset=0)["decisions"]) == n
            finally:
                current_caller.reset(token)


# ── the activity log ────────────────────────────────────────────────────────────────────────────────────────────────

def test_an_activity_row_in_the_scope_carries_actor_and_root_and_is_the_request_id(reg, as_owner):
    inv = _inv(reg, "Study")
    with dl.decision(reg, "publish", "publish", offer=dl.NOT_RECORDED, choice={"published": True},
                     root_type="investigation", root_slug=inv):
        reg.write_activity(ActivityEntry(id="act-1", ts="2026-12-14T21:00:00+00:00", operation="publish",
                                         intent="curate", entity_type="repo", entity_slug="crm", summary="published"))
    [d] = _rows(reg)
    with reg._conn() as conn:
        a = dict(conn.execute("SELECT * FROM activity_log WHERE id = ?", (d["request_id"],)).fetchone())
    assert (a["actor"], a["root_type"], a["root_slug"]) == (OWNER, "investigation", inv)


def test_older_activity_rows_read_back_with_blank_new_columns(reg):
    with reg._conn() as conn:
        conn.execute("INSERT INTO activity_log (id, ts, operation, intent, entity_type, entity_slug) "
                     "VALUES ('old-1', '2026-01-01T00:00:00', 'survey', 'scouting', 'repo', 'crm')")
    rows = [r for r in reg.list_activity(entity_type="repo", entity_slug="crm") if r["id"] == "old-1"]
    assert len(rows) == 1
    with reg._conn() as conn:
        a = dict(conn.execute("SELECT actor, root_type, root_slug FROM activity_log WHERE id = 'old-1'").fetchone())
    assert a == {"actor": "", "root_type": "", "root_slug": ""}


def test_a_long_text_keeps_its_first_200_characters_and_says_how_much_more():
    text = "é" * 150 + "ü" * 100 + "🙂" * 5            # multi-byte characters: the cut counts characters
    short = dl._short(text)
    assert short == {"head": "é" * 150 + "ü" * 50, "more": 55, "length": 255}
    assert len(short["head"]) == dl.HEAD_CHARS <= dl.MAX_VALUE_CHARS
    assert dl._short("x" * 200) == "x" * 200, "200 characters or fewer is kept whole"
    assert dl.changes({"goal": "old"}, {"goal": text})["goal"]["new"] == short

