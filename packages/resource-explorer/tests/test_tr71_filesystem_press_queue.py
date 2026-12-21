"""TR-71 T71-1: a file system's slow presses queued (SYNTHETIC data only).

Per press, both ways: with no `queued` in the body the answer and the one activity row are what they always were; with
`queued: true` the route answers `{status: started, activity_id, run_id}`, opens ONE 'running' row, and the run (the run
queue's handler) calls the same route function and closes that same row with the same outcome words. Plus: the one-at-a-time
refusals, the 403 that leaves nothing queued, the session-needing presses (held session, fallback, claim affinity, expiry
words) and that no token-shaped value is in the run row or the activity row.
"""
from __future__ import annotations

import json
import os

import pytest

pytestmark = pytest.mark.usefixtures("signed_in_caller")

TOKEN = "tok-test-caller"
RUN_KIND = "filesystem_press_run"


@pytest.fixture
def world(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from resource_explorer.auth import create_access_token
    from resource_explorer.registry import FileSystemEntity, ProjectRegistry
    from resource_explorer.web.app import app
    from tests.zone_fakes import open_access

    registry = ProjectRegistry(db_path=str(tmp_path / "press.db"))
    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **k: setattr(self, "__dict__", registry.__dict__) or None)
    open_access(monkeypatch, caller_if_none="press-tester")
    root = tmp_path / "tree"
    (root / "docs").mkdir(parents=True)
    (root / "a.csv").write_text("a,b\n1,2\n")
    (root / "docs" / "README.md").write_text("# Tree\n")
    for slug in ("one", "two"):
        registry.register_filesystem(FileSystemEntity(slug=slug, display_name=slug.title(), local_mount_point=str(root),
                                                      canonical_mount_point="/x/tree", registered_at="2026-12-01T09:00:00"))
        registry.record_reachability_check(slug, probed_at="2026-12-01T09:30:00+00:00", outcome="re_only",
                                           error_detail=json.dumps({"path": "/x/tree"}))
    headers = {"Authorization": "Bearer " + create_access_token(user_id="press-tester", egeria_token=TOKEN)}
    return registry, TestClient(app), headers


def _press_rows(registry, slug):
    return registry.list_activity(entity_type="filesystem", entity_slug=slug, limit=50)


def _patch_domain(monkeypatch):
    """The presses whose domain work needs a real Egeria or embedding model: the route's own words, fixed."""
    from resource_explorer.surveyors.filesystem import file_class_match, file_profiles as fp, narrative_docs

    monkeypatch.setattr(narrative_docs, "run_narrative_docs", lambda fs, registry: {"files": 3})
    monkeypatch.setattr(narrative_docs, "view", lambda registry, slug: {"run": {"words": "3 files, 9 passages"}})
    monkeypatch.setattr(file_class_match, "run_file_class_match", lambda fs, registry: {"columns": 12, "established": 4})
    monkeypatch.setattr(file_class_match, "view", lambda registry, slug: {"run": {"words": "12 columns examined"}})
    monkeypatch.setattr(fp, "run_file_profiles", lambda fs, registry, port_factory=None: {"files": 5})
    monkeypatch.setattr(fp, "profiles_view", lambda registry, slug: {"run": {"words": "5 files profiled"}})


def _execute_one(registry):
    from resource_explorer import run_queue

    return run_queue.claim_and_execute_once(registry)


def _consume_here(monkeypatch, yes=True):
    monkeypatch.setattr("resource_explorer.run_queue.consumes_kind_here", lambda kind: yes)


def test_narratives_both_ways_one_row_opened_and_closed_with_the_same_words(world, monkeypatch):
    registry, client, headers = world
    _patch_domain(monkeypatch)
    path = "/api/filesystems/{}/narrative-docs"
    plain = client.post(path.format("one"), headers=headers)
    explicit = client.post(path.format("one"), headers=headers, json={"queued": False})
    assert plain.status_code == 200 and plain.content == explicit.content        # byte for byte, flag absent or false
    assert "activity_id" not in plain.json()
    sync_rows = _press_rows(registry, "one")
    assert len(sync_rows) == 2 and all("3 files, 9 passages" in r["summary"] for r in sync_rows)
    q = client.post(path.format("two"), headers=headers, json={"queued": True})
    assert q.status_code == 200, q.text
    body = q.json()
    assert body["status"] == "started" and body["activity_id"] and body["run_id"]
    opened = registry.get_activity(body["activity_id"])
    assert opened["status"] == "running" and opened["summary"].endswith("queued")
    assert len(_press_rows(registry, "two")) == 1, "the route wrote no second row"
    runs = registry.list_runs(kind=RUN_KIND)
    assert len(runs) == 1 and json.loads(runs[0]["target"]) == {"slug": "two", "press": "read-narratives"}
    assert runs[0]["requested_by"] == "press-tester" and runs[0]["state"] == "queued"
    assert _execute_one(registry) is not None
    assert registry.list_runs(kind=RUN_KIND)[0]["state"] == "succeeded"
    closed = registry.get_activity(body["activity_id"])
    assert closed["status"] == "ok" and closed["summary"].endswith("3 files, 9 passages")
    assert closed["summary"].split(" · ")[0] == sync_rows[0]["summary"].split(" · ")[0] == "Read narrative files"
    assert len(_press_rows(registry, "two")) == 1, "still ONE row for the press"


def test_survey_both_ways_where_resource_explorer_leads(world, monkeypatch):
    registry, client, headers = world
    plain = client.post("/api/filesystems/one/folder-survey", headers=headers, json={"publish": False})
    assert plain.status_code == 200, plain.text
    assert plain.json()["led_by"] == "resource_explorer" and "activity_id" not in plain.json()
    q = client.post("/api/filesystems/two/folder-survey", headers=headers, json={"publish": False, "queued": True})
    assert q.status_code == 200, q.text
    assert set(q.json()) == {"status", "slug", "press", "activity_id", "run_id"}
    assert len(_press_rows(registry, "two")) == 1 and registry.get_filesystem("two") is not None
    assert _execute_one(registry) is not None
    run = registry.list_runs(kind=RUN_KIND)[0]
    assert run["state"] == "succeeded", run
    closed = registry.get_activity(q.json()["activity_id"])
    assert closed["status"] == "ok" and closed["summary"].startswith("Detail every file · by press-tester · ")
    assert len(_press_rows(registry, "two")) == 1
    assert registry.get_latest_filesystem_survey("two") is not None if hasattr(registry, "get_latest_filesystem_survey") else True


def test_measure_beside_is_queued_only_where_egeria_leads_and_a_refusal_stays_synchronous(world, monkeypatch):
    registry, client, headers = world
    # Resource Explorer leads: the 409 is the same with or without the flag, and nothing is queued
    a = client.post("/api/filesystems/one/walk-extensions", headers=headers, json={"publish": False})
    b = client.post("/api/filesystems/one/walk-extensions", headers=headers, json={"publish": False, "queued": True})
    assert a.status_code == b.status_code == 409 and a.content == b.content
    assert registry.list_runs(kind=RUN_KIND) == []
    # Egeria leads: queued, then run through the route's own function
    from resource_explorer import file_reach
    from resource_explorer.surveyors.filesystem import walk_extensions as we

    fork = file_reach.ForkState(state=file_reach.EGERIA, surveyor=file_reach.SURVEYOR_EGERIA)
    monkeypatch.setattr(file_reach, "ensure_checked", lambda slug, registry: fork)
    monkeypatch.setattr("resource_explorer.folder_survey_view._egeria_candidate", lambda registry, slug: {"none": True})
    monkeypatch.setattr(we, "run_alongside_egeria", lambda fs, registry, egeria_report_guid="", **_kw: {
        "surveyed_at": "2026-12-02T10:00:00", "walk_limits": {}, "walk_extensions": {"run_id": "2026-12-02T10:00:00", "files": 7}})
    plain = client.post("/api/filesystems/one/walk-extensions", headers=headers, json={"publish": False})
    assert plain.status_code == 200 and plain.json()["files"] == 7
    q = client.post("/api/filesystems/two/walk-extensions", headers=headers, json={"publish": False, "queued": True})
    assert q.status_code == 200 and q.json()["status"] == "started"
    assert _execute_one(registry) is not None
    closed = registry.get_activity(q.json()["activity_id"])
    assert closed["status"] == "ok" and "measured 7 files" in closed["summary"]


def test_one_press_per_file_system_and_one_narrative_read_across_the_whole(world, monkeypatch):
    registry, client, headers = world
    _patch_domain(monkeypatch)
    first = client.post("/api/filesystems/one/narrative-docs", headers=headers, json={"queued": True})
    assert first.status_code == 200
    again = client.post("/api/filesystems/one/narrative-docs", headers=headers, json={"queued": True})
    assert again.status_code == 409 and "already queued on this file system" in again.json()["detail"]
    other_press = client.post("/api/filesystems/one/folder-survey", headers=headers, json={"publish": False, "queued": True})
    assert other_press.status_code == 409 and "Read narrative files" in other_press.json()["detail"]
    other_fs = client.post("/api/filesystems/two/narrative-docs", headers=headers, json={"queued": True})
    assert other_fs.status_code == 409 and "only one is read at a time" in other_fs.json()["detail"]
    other_fs_survey = client.post("/api/filesystems/two/folder-survey", headers=headers, json={"publish": False, "queued": True})
    assert other_fs_survey.status_code == 200, "a different press on a different file system is not blocked"
    assert len(registry.list_runs(kind=RUN_KIND)) == 2
    rows = _press_rows(registry, "one")
    assert [r["status"] for r in rows].count("running") == 1, "a refused press opens no 'running' row"
    assert sorted(r["status"] for r in rows) == ["error", "error", "running"], "each refusal is an error row with its words, as a refused press is today"


def test_a_press_the_person_may_not_start_queues_nothing(world, monkeypatch):
    registry, client, headers = world
    _patch_domain(monkeypatch)
    from fastapi import HTTPException

    def deny(*a, **k):
        raise HTTPException(status_code=403, detail="not allowed to start actions on this file system")

    monkeypatch.setattr("resource_explorer.web.routes.curate.require_resource_write", deny)
    r = client.post("/api/filesystems/one/narrative-docs", headers=headers, json={"queued": True})
    assert r.status_code == 403 and registry.list_runs(kind=RUN_KIND) == [] and _press_rows(registry, "one") == []


@pytest.mark.parametrize("press,path,words", [("profile", "file-profiles", "5 files profiled"), ("match-classes", "class-match", "12 columns examined")])
def test_session_presses_answer_as_today_when_this_process_cannot_hold_the_session(world, monkeypatch, press, path, words):
    registry, client, headers = world
    _patch_domain(monkeypatch)
    _consume_here(monkeypatch, False)
    plain = client.post(f"/api/filesystems/one/{path}", headers=headers)
    flagged = client.post(f"/api/filesystems/one/{path}", headers=headers, json={"queued": True})
    assert plain.status_code == flagged.status_code == 200
    assert plain.content == flagged.content, "the fallback is the synchronous answer, byte for byte"
    assert registry.list_runs(kind=RUN_KIND) == []
    assert len(_press_rows(registry, "one")) == 2, "one row per press, as today"


@pytest.mark.parametrize("press,path,words", [("profile", "file-profiles", "5 files profiled"), ("match-classes", "class-match", "12 columns examined")])
def test_session_presses_are_queued_with_the_session_held_and_no_token_is_stored(world, monkeypatch, press, path, words):
    from resource_explorer import presser_hold

    registry, client, headers = world
    _patch_domain(monkeypatch)
    _consume_here(monkeypatch, True)
    q = client.post(f"/api/filesystems/two/{path}", headers=headers, json={"queued": True})
    assert q.status_code == 200, q.text
    run = registry.list_runs(kind=RUN_KIND)[0]
    target = json.loads(run["target"])
    assert target["presser"] == "press-tester" and target.get("held_by"), "claim affinity: only the holding process"
    entry = registry.get_activity(q.json()["activity_id"])
    everything = json.dumps([run, entry], default=str)
    assert TOKEN not in everything and "egeria_token" not in everything, "no token-shaped value in the run row or the activity row"
    assert _execute_one(registry) is not None
    run = registry.list_runs(kind=RUN_KIND)[0]
    closed = registry.get_activity(q.json()["activity_id"])
    assert run["state"] == "succeeded" and closed["status"] == "ok" and words in closed["summary"]
    assert TOKEN not in json.dumps([run, closed], default=str)
    assert presser_hold.take(run["id"]) is None, "the hold is released when the run ends"


def test_a_session_press_claimed_without_the_hold_fails_fast_with_the_sign_in_words(world, monkeypatch):
    from resource_explorer import presser_hold

    registry, client, headers = world
    _patch_domain(monkeypatch)
    _consume_here(monkeypatch, True)
    q = client.post("/api/filesystems/two/file-profiles", headers=headers, json={"queued": True})
    assert q.status_code == 200
    run_id = q.json()["run_id"]
    presser_hold.release(run_id)            # as if another process (or a restart) claims it: no session here
    target = json.loads(registry.list_runs(kind=RUN_KIND)[0]["target"])
    target.pop("held_by", None)             # a restart loses the stamp's process; the claim filter is exercised in the registry tests
    with registry._conn() as conn:
        conn.execute("UPDATE runs SET target=? WHERE id=?", (json.dumps(target), run_id))
    assert _execute_one(registry) is not None
    run = registry.list_runs(kind=RUN_KIND)[0]
    entry = registry.get_activity(q.json()["activity_id"])
    assert run["state"] == "failed" and entry["status"] == "error"
    assert presser_hold.SIGN_IN_EXPIRED_WORDS in entry["summary"] and TOKEN not in json.dumps([run, entry], default=str)


def test_the_decorator_leaves_every_other_started_answer_alone():
    """The early return is only for an answer that carries `press`: the Derive run route answers `analysis_id` (and is not decorated)."""
    from resource_explorer.web.routes import filesystems as r

    decorated = [n for n, f in vars(r).items() if callable(f) and hasattr(f, "press_meta")]
    assert "run_filesystem_analysis" not in decorated and "run_filesystem_analysis_step" not in decorated
    assert set(decorated) >= {"run_filesystem_folder_survey", "run_filesystem_walk_extensions", "run_filesystem_narrative_docs",
                              "run_filesystem_file_profiles", "run_filesystem_class_match"}
    from resource_explorer.web.routes import filesystems  # noqa: F401
    import inspect

    src = inspect.getsource(r._logged_press)
    assert 'result.get("press")' in src


def test_a_queued_press_nobody_claims_ends_visibly_with_words(world, monkeypatch):
    from datetime import datetime, timedelta, timezone

    from resource_explorer import filesystem_press

    registry, client, headers = world
    _patch_domain(monkeypatch)
    first = client.post("/api/filesystems/one/narrative-docs", headers=headers, json={"queued": True})
    assert first.status_code == 200
    # inside the bound the press is still in flight and a second is refused
    assert client.post("/api/filesystems/one/narrative-docs", headers=headers, json={"queued": True}).status_code == 409
    old = (datetime.now(timezone.utc) - timedelta(seconds=filesystem_press.QUEUED_BOUND_SECONDS + 5)).isoformat()
    with registry._conn() as conn:
        conn.execute("UPDATE runs SET enqueued_at=? WHERE id=?", (old, first.json()["run_id"]))
    again = client.post("/api/filesystems/one/narrative-docs", headers=headers, json={"queued": True})
    assert again.status_code == 200, again.text
    ended = registry.get_activity(first.json()["activity_id"])
    assert ended["status"] == "error" and "no worker took it within 10 minutes" in ended["summary"]
    row = [r for r in registry.list_runs(kind=RUN_KIND) if r["id"] == first.json()["run_id"]][0]
    assert row["state"] == "failed" and "no worker took it" in row["error"]
