"""D0's write points: every choice route records exactly one decision, and a choice route cannot be added unrecorded.

- **The scan.** Every POST/PUT/PATCH/DELETE route whose path reads as a choice (dispositions, verdicts, publish,
  promote, confirm, offers, feedback, dismissals, removals...) carries a decision record (``__decision__``, set by
  ``decision_log.route`` / ``decision_log.recorded``) or is in ``EXEMPT`` with its reason. The removal routes are
  pinned by name (they read as DELETE on a bare slug, not by a word in the path).
- **One row per write point.** Each decorated route is called with its action stubbed (the route's own work is
  tested in its own files): exactly one row, with the route's kind and action, entity, a non-empty offer and choice,
  schema_version 1. This runs every route's offer/choice builder against the route's real body model, so a builder
  that reads a field the body does not have fails here, not in production.
- **A failed action writes no row**, through the decorator, for a sync and an async route.
- **End to end** through the app: a repo disposition (recorded inline) and a removal refused by #1256's rights rule.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import re
import typing

import pytest
from fastapi import HTTPException

from resource_explorer import decision_log as dl
from resource_explorer.a2a_auth import CallerIdentity, current_caller
from resource_explorer.registry import ProjectRegistry

#: A path that reads as a choice someone made.
CHOICE_PATH = re.compile(r"disposition|promote|publish|confirm|override|commit|offer|verdict|feedback|accept|dismiss"
                         r"|withdraw|catalog\b|/sub-resources$|/dismissals/")

#: Removal routes (#1256's write points): DELETE on a resource, named rather than matched.
REMOVALS = {
    ("filesystems", "delete_filesystem"), ("databases", "remove_database"), ("db_servers", "remove_server"),
    ("projects", "remove_project"), ("projects", "uncatalog_sub_resource"), ("discovery", "delete_discovery_source"),
    ("open_data", "remove_portal"),
}

#: Choice-like routes D0 does not record, each with its reason. The PR body lists them as uncovered.
EXEMPT = {
    ("analyses", "add_question_catalog_entry"): "editing the question catalog (admin configuration), not a choice "
                                                "about a resource RE offered",
    ("analyses", "retire_question_catalog_entry"): "the same admin catalog, retiring an entry",
    ("publish_table", "save_choice"): "a row's publish selection saved before the publish; not in D0's list (the "
                                      "publish press that follows records the decision)",
    ("feedback", "submit_feedback"): "feedback about RE itself to its developers, not about a resource",
    ("feedback", "triage_feedback"): "a developer's triage of that feedback",
    ("feedback", "reroute_feedback"): "a developer's routing of that feedback",
    ("feedback", "triage_resource_feedback"): "an admin's triage of feedback rows; not in D0's list",
    ("feedback", "clear_gone_resource_feedback"): "clears rows of a resource that no longer exists (housekeeping)",
    ("feedback", "submit_answer_feedback"): "not in D0's list (D0 records the query route's POST /feedback); "
                                            "uncovered, named in the PR",
    ("first_index", "withdraw"): "withdrawing a queued first index is a run cancel; not in D0's list",
    ("start", "withdraw_publish_wait"): "withdrawing a waiting publish is a run cancel; not in D0's list",
}


def _routes():
    from resource_explorer.web.app import app

    def walk(routes, prefix=""):
        for r in routes:
            orig = getattr(r, "original_router", None)
            if orig is not None:
                p = getattr(getattr(r, "include_context", None), "prefix", "") or ""
                yield from walk(orig.routes, prefix + p)
            elif hasattr(r, "methods") and hasattr(r, "endpoint"):
                yield prefix + r.path, set(r.methods or ()), r.endpoint

    return list(walk(app.routes))


def _key(ep):
    return ep.__module__.rsplit(".", 1)[-1], ep.__name__


def _writes(methods):
    return bool(methods & {"POST", "PUT", "PATCH", "DELETE"})


def test_every_choice_route_is_recorded_or_exempt_with_a_reason():
    unrecorded = []
    for path, methods, ep in _routes():
        if not _writes(methods):
            continue
        if ((CHOICE_PATH.search(path) or _key(ep) in REMOVALS) and not getattr(ep, "__decision__", None)
                and _key(ep) not in EXEMPT):
            unrecorded.append((path, _key(ep)))
    assert unrecorded == [], f"a choice route with no decision record and no reason: {unrecorded}"


def test_the_exempt_list_has_no_stale_entries_and_every_entry_has_a_reason():
    live = {_key(ep) for _p, m, ep in _routes() if _writes(m)}
    assert set(EXEMPT) <= live, f"EXEMPT names routes that are gone: {set(EXEMPT) - live}"
    assert all(len(reason) > 20 for reason in EXEMPT.values())
    recorded = {_key(ep) for _p, m, ep in _routes() if getattr(ep, "__decision__", None)}
    assert not set(EXEMPT) & recorded, "an exempt route is recorded after all: take it off EXEMPT"


def test_every_removal_route_is_recorded():
    recorded = {_key(ep) for _p, m, ep in _routes() if getattr(ep, "__decision__", None)}
    assert REMOVALS <= recorded, REMOVALS - recorded


# ── one row per write point ─────────────────────────────────────────────────────────────────────────────────────────

def _value_for(annotation):
    origin = typing.get_origin(annotation)
    args = typing.get_args(annotation)
    if origin is typing.Literal:
        return args[0]
    if origin in (list, typing.List):                                   # noqa: UP006
        return [_value_for(args[0]) if args else "a"]
    if origin is dict or annotation is dict:
        return {}
    if origin is typing.Union or str(origin) == "types.UnionType":
        non_none = [a for a in args if a is not type(None)]
        return _value_for(non_none[0]) if non_none else None
    if annotation is bool:
        return False
    if annotation is int:
        return 1
    if annotation is float:
        return 1.0
    if inspect.isclass(annotation) and hasattr(annotation, "model_fields"):
        return _model(annotation)
    return "x"


def _model(cls):
    values = {}
    for name, f in cls.model_fields.items():
        if name in ("verdict",) or name == "outcome":
            values[name] = "accepted"
        else:
            values[name] = _value_for(f.annotation)
    return cls.model_construct(**values)


def _kwargs(fn):
    hints = typing.get_type_hints(fn)
    kw = {}
    for name, p in inspect.signature(fn).parameters.items():
        ann = hints.get(name)
        if inspect.isclass(ann) and hasattr(ann, "model_fields"):
            kw[name] = _model(ann)
        elif name == "request" or (inspect.isclass(ann) and ann.__name__ == "Request"):
            kw[name] = None
        elif p.default is not inspect.Parameter.empty:
            kw[name] = p.default if not isinstance(p.default, (int, str, bool, type(None))) or name in ("children",) \
                else ("accepted" if name == "disposition" else p.default)
        else:
            kw[name] = "slug-1"
    return kw


def _decorated():
    seen = []
    for path, methods, ep in _routes():
        mark = getattr(ep, "__decision__", None)
        if mark and _writes(methods) and ep.__closure__ and any(
                getattr(c, "cell_contents", None) is getattr(ep, "__wrapped__", None) for c in ep.__closure__):
            seen.append(pytest.param(ep, id=f"{_key(ep)[0]}.{_key(ep)[1]}"))
    return seen


@pytest.fixture
def reg(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'wp.db'}"
    monkeypatch.setenv("REGISTRY_DATABASE_URL", url)
    r = ProjectRegistry(database_url=url)
    r._init_schema()
    token = current_caller.set(CallerIdentity(user_id="owen", egeria_token="t", auth_source="app-jwt", role="curator"))
    yield r
    current_caller.reset(token)


def _rows(reg):
    with reg._conn() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM decisions").fetchall()]


def _stubbed(ep, stub):
    """Run with the route's own body replaced by `stub` (restored after)."""
    cell = next(c for c in ep.__closure__ if getattr(c, "cell_contents", None) is ep.__wrapped__)
    original = cell.cell_contents
    cell.cell_contents = stub
    return cell, original


@pytest.mark.parametrize("ep", _decorated())
def test_each_write_point_records_one_row(ep, reg):
    inner = ep.__wrapped__
    if inspect.iscoroutinefunction(inner):
        async def stub(*a, **k):
            return {"status": "ok"}
    else:
        def stub(*a, **k):
            return {"status": "ok"}
    cell, original = _stubbed(ep, stub)
    try:
        kw = _kwargs(inner)
        result = ep(**kw)
        if inspect.isawaitable(result):
            asyncio.run(result)
    finally:
        cell.cell_contents = original
    rows = _rows(reg)
    assert len(rows) == 1, rows
    [row] = rows
    kind, action = ep.__decision__
    assert row["kind"] == kind
    assert action == "by-request" or row["action"] == action
    assert row["actor"] == "owen" and row["schema_version"] == 1
    assert json.loads(row["offer_json"]) and json.loads(row["choice_json"])
    assert row["root_type"] in dl.ROOT_TYPES


@pytest.mark.parametrize("is_async", [False, True])
def test_a_failed_route_writes_no_row(reg, is_async):
    if is_async:
        @dl.route("publish", "publish", entity_type="repo")
        async def route(slug: str):
            raise HTTPException(status_code=502, detail="Egeria refused")

        with pytest.raises(HTTPException):
            asyncio.run(route(slug="crm"))
    else:
        @dl.route("publish", "publish", entity_type="repo")
        def route(slug: str):
            raise HTTPException(status_code=502, detail="Egeria refused")

        with pytest.raises(HTTPException):
            route(slug="crm")
    assert _rows(reg) == []


def test_a_sync_route_and_its_activity_row_share_the_transaction(reg):
    from resource_explorer.registry import ActivityEntry

    @dl.route("publish", "publish", entity_type="repo")
    def route(slug: str):
        ProjectRegistry().write_activity(ActivityEntry(id="act-9", ts="2026-12-14T00:00:00+00:00", operation="publish",
                                                       intent="curate", entity_type="repo", entity_slug=slug))
        return {"ok": True}

    route(slug="crm")
    [row] = _rows(reg)
    assert row["request_id"] == "act-9"


# ── end to end ──────────────────────────────────────────────────────────────────────────────────────────────────────

def _client_as(user: str, role: str = "curator"):
    from unittest import mock

    from fastapi.testclient import TestClient

    from resource_explorer.web.app import app

    patcher = mock.patch("resource_explorer.auth.get_current_user",
                         return_value={"user_id": user, "role": role, "sub": user})
    return TestClient(app), patcher


def test_a_repo_disposition_through_the_app_records_its_root_from_the_header(reg):
    inv = reg.create_investigation("Study", project_classification="StudyProject")["slug"]
    client, patcher = _client_as("owen")
    with patcher:
        r = client.post("/api/discovery/disposition",
                        json={"github_url": "https://github.com/x/crm", "disposition": "using"},
                        headers={dl.ROOT_HEADER: f"investigation:{inv}"})
        assert r.status_code == 200, r.text
        r = client.post("/api/discovery/disposition",
                        json={"github_url": "https://github.com/x/crm", "disposition": "tracking"})
        assert r.status_code == 200, r.text
    first, second = sorted(_rows(reg), key=lambda x: x["ts"])
    assert (first["action"], first["root_type"], first["root_slug"]) == ("set", "investigation", inv)
    assert (second["action"], second["root_type"], second["outcome_of"]) == ("change", "unfiled", first["id"])
    assert json.loads(second["offer_json"])["in_force"] == "using"


def test_a_refused_removal_writes_no_decision(reg):
    from resource_explorer.registry import Project

    reg.add(Project(slug="crm", display_name="CRM", github_url="https://github.com/x/crm", collections=[]))
    client, patcher = _client_as("olive", role="user")
    with patcher:
        r = client.delete("/api/projects/crm")
    assert r.status_code == 403, r.text
    assert _rows(reg) == []


def test_an_entity_disposition_and_a_depth_offer_through_the_app(reg):
    client, patcher = _client_as("owen")
    with patcher:
        r = client.post("/api/discovery/disposition/database/sales", json={"disposition": "using"})
        assert r.status_code == 200, r.text
        r = client.post("/api/discovery/disposition",
                        json={"github_url": "https://github.com/x/crm", "disposition": "using"})
        assert r.status_code == 200, r.text
        r = client.post("/api/discovery/disposition/depth-offer",
                        json={"github_url": "https://github.com/x/crm", "outcome": "declined"})
        assert r.status_code == 200, r.text
        n = len(_rows(reg))
        r = client.post("/api/discovery/disposition/depth-offer",
                        json={"github_url": "https://github.com/x/nowhere", "outcome": "declined"})
        assert r.status_code == 404, r.text
    rows = sorted(_rows(reg), key=lambda x: x["ts"])
    assert len(rows) == n == 3, "the refused depth offer wrote no row"
    assert (rows[0]["entity_type"], rows[0]["entity_slug"], rows[0]["kind"]) == ("database", "sales", "disposition")
    assert (rows[2]["kind"], rows[2]["action"]) == ("proposal", "not_now")
    assert json.loads(rows[2]["offer_json"]) == dl.NOT_RECORDED


def test_an_async_action_that_fails_on_its_worker_thread_writes_no_row(reg):
    def work():
        raise RuntimeError("failed on the worker thread")

    @dl.route("publish", "publish", entity_type="repo")
    async def route(slug: str):
        return await asyncio.to_thread(work)

    with pytest.raises(RuntimeError):
        asyncio.run(route(slug="crm"))
    assert _rows(reg) == []


def test_a_lost_decision_after_a_successful_async_action_is_said_loudly(reg, caplog, monkeypatch):
    done = []

    @dl.route("publish", "publish", entity_type="repo")
    async def route(slug: str):
        done.append(slug)
        return {"published": 1}

    def broken(*a, **k):
        raise RuntimeError("decisions table unavailable")

    monkeypatch.setattr(dl, "record", broken)
    with caplog.at_level("ERROR", logger="resource_explorer.decision_log"):
        assert asyncio.run(route(slug="crm")) == {"published": 1}, "the action stands and answers"
    assert done == ["crm"] and _rows(reg) == []
    assert any("NOT recorded" in r.getMessage() and r.levelname == "ERROR" for r in caplog.records)
    lost = [a for a in reg.list_activity(entity_type="repo", entity_slug="crm") if a["operation"] == "decision"]
    assert len(lost) == 1 and lost[0]["status"] == "error" and "Decision not recorded" in lost[0]["summary"]
