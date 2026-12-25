"""T71-1: the multi-step presses as ONE queued server run each (SYNTHETIC data only).

A stage's survey, Derive, and a database's Start presses (its quick overview, Match data classes) used to be chains the
page drove: leaving the page stopped every step that had not started. Now each press enqueues ONE run and the worker runs
the steps in turn. These tests run the chain with no page attached at all:
  * every step runs, each with its own activity row ("(<Stage> survey, step n of m)"), and the chain's own row says how
    many ran;
  * a failed step is recorded and the rest still run;
  * a second press while the chain is going answers that run, never a second one; another press on the same file system
    is refused with words;
  * a page coming back finds the running chain from its own row (press_id, its place), and that row carries who runs it,
    so a run lost to a restart is said ("Interrupted") rather than left running;
  * a step that needs the person's Egeria session runs inside the held session, and where the press could not hold it
    the step says so in its own row and is never run as the service account.
"""
from __future__ import annotations

import json

import pytest

pytestmark = pytest.mark.usefixtures("signed_in_caller")

TOKEN = "tok-test-caller"
FS_KIND = "filesystem_press_run"
DB_KIND = "database_chain_run"


@pytest.fixture
def world(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from resource_explorer.auth import create_access_token
    from resource_explorer.registry import DatabaseEntity, FileSystemEntity, ProjectRegistry
    from resource_explorer.web.app import app
    from tests.zone_fakes import open_access

    registry = ProjectRegistry(db_path=str(tmp_path / "chain.db"))
    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **k: setattr(self, "__dict__", registry.__dict__) or None)
    open_access(monkeypatch, caller_if_none="chain-tester")
    root = tmp_path / "tree"
    (root / "docs").mkdir(parents=True)
    (root / "a.csv").write_text("a,b\n1,2\n")
    (root / "docs" / "README.md").write_text("# Tree\n")
    for slug in ("one", "two"):
        registry.register_filesystem(FileSystemEntity(slug=slug, display_name=slug.title(), local_mount_point=str(root),
                                                      canonical_mount_point="/x/tree", registered_at="2026-12-01T09:00:00"))
        registry.record_reachability_check(slug, probed_at="2026-12-01T09:30:00+00:00", outcome="re_only",
                                           error_detail=json.dumps({"path": "/x/tree"}))
    registry.register_database(DatabaseEntity(slug="mydb", display_name="My DB", db_type="postgresql", host="localhost",
                                              port=5432, database_name="mydb", db_user="admin", db_password="secret"))
    headers = {"Authorization": "Bearer " + create_access_token(user_id="chain-tester", egeria_token=TOKEN)}
    return registry, TestClient(app), headers


def _rows(registry, slug, entity_type="filesystem"):
    return registry.list_activity(entity_type=entity_type, entity_slug=slug, limit=50)


def _detail(row):
    d = row.get("detail")
    return json.loads(d) if isinstance(d, str) else (d or {})


def _execute_one(registry):
    from resource_explorer import run_queue

    return run_queue.claim_and_execute_once(registry)


def _patch_domain(monkeypatch):
    """The presses whose domain work needs a real Egeria or embedding model: the route's own words, fixed."""
    from resource_explorer.surveyors.filesystem import file_class_match, narrative_docs
    from resource_explorer.surveyors.filesystem import file_profiles as fp

    monkeypatch.setattr(narrative_docs, "run_narrative_docs", lambda fs, registry: {"files": 3})
    monkeypatch.setattr(narrative_docs, "view", lambda registry, slug: {"run": {"words": "3 files, 9 passages"}})
    monkeypatch.setattr(file_class_match, "run_file_class_match", lambda fs, registry: {"columns": 12, "established": 4})
    monkeypatch.setattr(file_class_match, "view", lambda registry, slug: {"run": {"words": "12 columns examined"}})
    monkeypatch.setattr(fp, "run_file_profiles", lambda fs, registry, port_factory=None: {"files": 5})
    monkeypatch.setattr(fp, "profiles_view", lambda registry, slug: {"run": {"words": "5 files profiled"}})


def _patch_analyses(monkeypatch, fail: frozenset = frozenset()):
    """The derived steps: known, installed, and each closing its own row ok (or with an error for those in `fail`)."""
    from resource_explorer.surveyors import survey_step_host
    from resource_explorer.workflows import analysis
    from resource_explorer.workflows.analysis import DatabaseAnalysisRunResult

    ran = []

    def execute(slug, aid, activity_id, *, registry=None, chain=None):
        from resource_explorer.filesystem_stage_surveys import chain_label

        ran.append(aid)
        tail = f" {chain_label(chain['stage'], chain['n'], chain['m'])}" if chain else ""
        status = "error" if aid in fail else "ok"
        registry.update_activity_status(activity_id, status, summary=f"{aid} {'broke' if aid in fail else 'done'}{tail}",
                                        detail=json.dumps({"analysis_id": aid, **({"error": f"{aid} broke"} if aid in fail else {}),
                                                           **({"chain": chain} if chain else {})}))
        return DatabaseAnalysisRunResult(status=status, error=f"{aid} broke" if aid in fail else "")

    monkeypatch.setattr(analysis, "filesystem_library_step_key", lambda aid: f"step:{aid}")
    monkeypatch.setattr(analysis, "execute_and_record_filesystem_analysis", execute)
    monkeypatch.setattr(survey_step_host, "library_step_missing_reason", lambda step, kind: "")
    return ran


# ── a stage's survey, with no page attached ──────────────────────────────────────────────────────────────────────

def test_a_stage_survey_runs_every_step_with_no_page_attached(world):
    registry, client, headers = world
    r = client.post("/api/filesystems/one/stage-survey", headers=headers, json={"stage": "scouting"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "started" and body["activity_id"] and body["press"] == "stage-survey"
    runs = registry.list_runs(kind=FS_KIND)
    assert len(runs) == 1, "ONE run for the whole survey, not one per step"
    target = json.loads(runs[0]["target"])
    assert target["stage"] == "scouting" and [s["id"] for s in target["steps"]] == ["check", "walk"]
    opened = registry.get_activity(body["activity_id"])
    assert opened["summary"] == "Scouting survey · by chain-tester · queued"
    assert _detail(opened)["press_id"] == "stage-survey" and _detail(opened)["chain_run"]["stage"] == "scouting"

    assert _execute_one(registry) is not None                  # the worker: no page, no browser, nothing else
    assert registry.list_runs(kind=FS_KIND)[0]["state"] == "succeeded"
    chain_row = registry.get_activity(body["activity_id"])
    assert chain_row["status"] == "ok"
    assert chain_row["summary"] == "Scouting survey · by chain-tester · 2 steps run"
    d = _detail(chain_row)
    assert d["stage"] == "finished" and d["steps_run"] == 2 and d["failed"] == [] and d["_runner"]["pid"]
    summaries = [row["summary"] for row in _rows(registry, "one")]
    assert any(s.startswith("Check again (Scouting survey, step 1 of 2)") for s in summaries), summaries
    assert any(s.startswith("Detail every file (Scouting survey, step 2 of 2) · by chain-tester") for s in summaries), summaries
    walk = next(row for row in _rows(registry, "one") if row["summary"].startswith("Detail every file (Scouting"))
    assert walk["status"] == "ok" and _detail(walk)["chain"] == {"stage": "scouting", "n": 2, "m": 2}


def _egeria_surveys(monkeypatch):
    """Egeria leads: the folder survey press answers as it does when it has only sent the survey."""
    from resource_explorer.web.routes import filesystems as r

    sent = []

    def survey(slug, req=None):
        sent.append(slug)
        return {"led_by": "egeria", "status": "submitted"}

    survey.press_meta = r.run_filesystem_folder_survey.press_meta
    monkeypatch.setattr(r, "run_filesystem_folder_survey", survey)
    return sent


def _queue_steps(registry, target):
    from resource_explorer import filesystem_chain as fc
    from resource_explorer import filesystem_press as fp

    row = fp._open_activity(registry, target["slug"], target["press"], "chain-tester", target)
    return fc.run_chain(target, row), registry.get_activity(row)


SURVEY = {"id": "egeria-survey", "label": "Run Egeria's folder survey", "kind": "press", "press": "survey"}


def test_a_survey_sent_to_egeria_is_not_a_failed_step(world, monkeypatch):
    """Live check: Home's overview said "1 did not finish" for a survey Egeria finished a second later."""
    from resource_explorer import filesystem_chain as fc

    registry, _, _ = world
    sent = _egeria_surveys(monkeypatch)
    outcome, row = _queue_steps(registry, {"slug": "one", "press": "stage-survey", "stage": "scouting", "steps": [SURVEY]})
    assert sent == ["one"] and outcome.state == "succeeded"
    assert row["status"] == "ok" and _detail(row)["failed"] == []
    assert row["summary"].endswith(f"1 step run · {fc.EGERIA_SENT_WORDS}"), "sent is said as sent, not as surveyed"
    step = next(r for r in _rows(registry, "one") if r["status"] == "triggered")
    assert "submitted to Egeria's Folder Survey" in step["summary"]


@pytest.mark.parametrize("ended", ["", "Egeria's folder survey ended without a report"])
def test_the_steps_after_a_sent_survey_wait_for_it_and_run(world, monkeypatch, ended):
    """Live check: Compare with Egeria stopped at the survey it had just sent, so nothing was compared."""
    from resource_explorer import filesystem_chain as fc

    registry, _, _ = world
    _egeria_surveys(monkeypatch)
    ran = _patch_analyses(monkeypatch)
    waited = []
    monkeypatch.setattr(fc, "_await_egeria", lambda registry, slug, step: waited.append(slug) or ended)
    steps = [SURVEY, {"id": "await-egeria", "label": "Wait for Egeria's survey report", "kind": "await-egeria"},
             {"id": "suggest", "label": "Layout suggestions", "kind": "analysis", "analysis_id": "fs_layout_suggest"}]
    outcome, row = _queue_steps(registry, {"slug": "one", "press": "with-prerequisites", "stop_on_fail": True, "steps": steps})
    assert waited == ["one"], "the wait ran"
    if ended:
        assert ran == [] and outcome.state == "failed" and "not run, because Wait for Egeria's survey report" in row["summary"]
        assert ended in row["summary"]
        assert fc.EGERIA_SENT_WORDS not in row["summary"], "the wait has said how it ended: no report is still to come"
    else:
        assert ran == ["fs_layout_suggest"] and outcome.state == "succeeded"
        assert row["status"] == "ok" and row["summary"].endswith("3 steps run"), "its report was read back: nothing is owed"


def test_a_wait_that_breaks_leaves_the_sent_survey_said(world, monkeypatch):
    """How Egeria's survey ended is not known then, so the summary still says that it was sent."""
    from resource_explorer import filesystem_chain as fc

    registry, _, _ = world
    _egeria_surveys(monkeypatch)

    def broken(registry, slug, step):
        raise ConnectionError("no answer")

    monkeypatch.setattr(fc, "_await_egeria", broken)
    steps = [SURVEY, {"id": "await-egeria", "label": "Wait for Egeria's survey report", "kind": "await-egeria"}]
    outcome, row = _queue_steps(registry, {"slug": "one", "press": "with-prerequisites", "stop_on_fail": True, "steps": steps})
    assert outcome.state == "failed" and "ConnectionError" in row["summary"]
    assert fc.EGERIA_SENT_WORDS in row["summary"]


def test_a_failed_step_is_recorded_and_the_rest_still_run(world, monkeypatch):
    registry, client, headers = world
    ran = _patch_analyses(monkeypatch, fail=frozenset({"fs_layout_suggest"}))
    r = client.post("/api/filesystems/one/stage-survey", headers=headers, json={"stage": "assessment"})
    assert r.status_code == 200, r.text
    steps = json.loads(registry.list_runs(kind=FS_KIND)[0]["target"])["steps"]
    analysis_ids = [s["analysis_id"] for s in steps if s["kind"] == "analysis"]
    assert "fs_layout_suggest" in analysis_ids and len(analysis_ids) >= 2
    assert _execute_one(registry) is not None
    assert ran == analysis_ids, "every derived step ran, in order, after the failed one too"
    chain_row = registry.get_activity(r.json()["activity_id"])
    d = _detail(chain_row)
    assert chain_row["status"] == "error"
    assert d["failed"] == ["Layout suggestions (from names): fs_layout_suggest broke"]
    assert chain_row["summary"].startswith(f"Assessment survey · by chain-tester · {len(steps)} steps run · 1 did not finish")
    assert registry.list_runs(kind=FS_KIND)[0]["state"] == "failed"


def test_a_second_press_shows_the_running_survey_and_starts_no_other(world):
    registry, client, headers = world
    first = client.post("/api/filesystems/one/stage-survey", headers=headers, json={"stage": "scouting"}).json()
    again = client.post("/api/filesystems/one/stage-survey", headers=headers, json={"stage": "scouting"})
    assert again.status_code == 200
    assert again.json()["status"] == "running" and again.json()["activity_id"] == first["activity_id"]
    assert "already queued on this file system" in again.json()["words"]
    other_stage = client.post("/api/filesystems/one/stage-survey", headers=headers, json={"stage": "discovery"})
    single = client.post("/api/filesystems/one/folder-survey", headers=headers, json={"publish": False, "queued": True})
    for refused in (other_stage, single):
        assert refused.status_code == 409 and "'Scouting survey' is already queued on this file system" in refused.json()["detail"]
    assert len(registry.list_runs(kind=FS_KIND)) == 1
    assert client.post("/api/filesystems/two/stage-survey", headers=headers, json={"stage": "scouting"}).json()["status"] == "started"


def test_a_returning_page_finds_the_running_chain_from_its_own_row(world):
    registry, client, headers = world
    body = client.post("/api/filesystems/one/stage-survey", headers=headers, json={"stage": "discovery"}).json()
    running = registry.list_activity(entity_type="filesystem", entity_slug="one", status="running", limit=20)
    assert [row["id"] for row in running] == [body["activity_id"]]
    d = _detail(running[0])
    assert d["press_id"] == "stage-survey" and d["chain_run"] == {"press_id": "stage-survey", "stage": "discovery", "m": 2}   # heads, contents (T71-8d)


def test_a_chain_run_lost_to_a_restart_is_said_not_left_running(world, monkeypatch):
    """The step rows and the chain's own row carry who runs them; when that process is gone the activity reconciler says
    so ("Interrupted"), never "the page was closed" and never a row left running."""
    from resource_explorer import run_reconciler

    registry, client, headers = world
    ran = _patch_analyses(monkeypatch)
    body = client.post("/api/filesystems/one/stage-survey", headers=headers, json={"stage": "analysis"}).json()
    captured = {}

    def stop_mid_way(slug, aid, activity_id, **kw):   # the worker dies while a step runs
        captured["chain"] = registry.get_activity(body["activity_id"])
        raise SystemExit
    from resource_explorer.workflows import analysis
    monkeypatch.setattr(analysis, "execute_and_record_filesystem_analysis", stop_mid_way)
    _patch_domain(monkeypatch)
    with pytest.raises(SystemExit):
        _execute_one(registry)
    row = captured["chain"]
    assert row["status"] == "running" and _detail(row)["_runner"]["pid"]
    monkeypatch.setattr(run_reconciler, "_is_alive", lambda owner: False)
    assert run_reconciler.reconcile_one(registry, registry.get_activity(body["activity_id"])) is True
    lost = registry.get_activity(body["activity_id"])
    assert lost["status"] == "interrupted" and "no longer running" in lost["summary"]
    assert "page was closed" not in lost["summary"]
    assert ran == []


def test_the_session_steps_run_in_the_held_session(world, monkeypatch):
    registry, client, headers = world
    _patch_domain(monkeypatch)
    _patch_analyses(monkeypatch)
    monkeypatch.setattr("resource_explorer.run_queue.consumes_kind_here", lambda kind: True)
    body = client.post("/api/filesystems/one/stage-survey", headers=headers, json={"stage": "analysis"}).json()
    run = registry.list_runs(kind=FS_KIND)[0]
    target = json.loads(run["target"])
    assert target["presser"] == "chain-tester" and target.get("held_by") and "session" not in target
    assert TOKEN not in run["target"]
    assert _execute_one(registry) is not None
    rows = {row["summary"].split(" (")[0]: row for row in _rows(registry, "one")}
    assert rows["Profile data files"]["status"] == "ok" and rows["Match data classes"]["status"] == "ok"
    assert registry.get_activity(body["activity_id"])["status"] == "ok"
    assert all(TOKEN not in json.dumps(row) for row in _rows(registry, "one"))


def test_where_the_session_cannot_be_held_its_steps_say_so_and_the_rest_run(world, monkeypatch):
    registry, client, headers = world
    _patch_domain(monkeypatch)
    ran = _patch_analyses(monkeypatch)
    monkeypatch.setattr("resource_explorer.run_queue.consumes_kind_here", lambda kind: False)
    body = client.post("/api/filesystems/one/stage-survey", headers=headers, json={"stage": "analysis"}).json()
    assert body["status"] == "started", "a chain is always queued: it must outlive the page"
    target = json.loads(registry.list_runs(kind=FS_KIND)[0]["target"])
    assert target["session"] == "not held" and "presser" not in target
    assert _execute_one(registry) is not None
    rows = {row["summary"].split(" (")[0]: row for row in _rows(registry, "one")}
    for label in ("Profile data files", "Match data classes", "Suggest glossary terms"):
        assert rows[label]["status"] == "error"
        assert "needs your own Egeria session" in rows[label]["summary"] and f"press '{label}' on its own" in rows[label]["summary"]
    assert rows["Read narrative files"]["status"] == "ok", "the step after them still ran"
    assert ran == ["fs_layout_signals", "fs_change_rates"], "the derived steps after them still ran"
    d = _detail(registry.get_activity(body["activity_id"]))
    assert len(d["failed"]) == 3 and d["steps_run"] == 6


def test_an_unknown_stage_is_refused_and_nothing_is_queued(world):
    registry, client, headers = world
    r = client.post("/api/filesystems/one/stage-survey", headers=headers, json={"stage": "curate"})
    assert r.status_code == 422 and registry.list_runs(kind=FS_KIND) == []
    assert client.post("/api/filesystems/nope/stage-survey", headers=headers, json={"stage": "scouting"}).status_code == 404


def test_a_press_the_person_may_not_start_queues_nothing(world, monkeypatch):
    from fastapi import HTTPException

    registry, client, headers = world

    def refuse(*a, **k):
        raise HTTPException(status_code=403, detail="not yours")
    monkeypatch.setattr("resource_explorer.web.routes.curate.require_resource_write", refuse)
    assert client.post("/api/filesystems/one/stage-survey", headers=headers, json={"stage": "scouting"}).status_code == 403
    assert client.post("/api/filesystems/one/derive", headers=headers).status_code == 403
    assert registry.list_runs(kind=FS_KIND) == [] and _rows(registry, "one") == []


# ── Derive ───────────────────────────────────────────────────────────────────────────────────────────────────────

def test_derive_is_one_run_of_every_derivable_step(world, monkeypatch):
    from resource_explorer import filesystem_chain

    registry, client, headers = world
    ran = _patch_analyses(monkeypatch, fail=frozenset({"fs_duplicates"}))
    monkeypatch.setattr(filesystem_chain, "steps_of_derive", lambda registry, slug: [
        {"id": a, "label": a, "kind": "analysis", "press": "", "content": "", "analysis_id": a}
        for a in ("fs_change_rates", "fs_duplicates", "fs_activity")])
    body = client.post("/api/filesystems/one/derive", headers=headers).json()
    assert body["status"] == "started" and len(registry.list_runs(kind=FS_KIND)) == 1
    assert registry.get_activity(body["activity_id"])["summary"] == "Derive · by chain-tester · queued"
    assert _execute_one(registry) is not None
    assert ran == ["fs_change_rates", "fs_duplicates", "fs_activity"]
    d = _detail(registry.get_activity(body["activity_id"]))
    assert d["failed"] == ["fs_duplicates: fs_duplicates broke"] and d["steps_run"] == 3


def test_derive_with_no_kept_rows_says_there_is_nothing_to_run(world):
    registry, client, headers = world
    r = client.post("/api/filesystems/one/derive", headers=headers)
    assert r.status_code == 409 and "nothing to run" in r.json()["detail"]
    assert registry.list_runs(kind=FS_KIND) == []


# ── a database's Start presses ───────────────────────────────────────────────────────────────────────────────────

def _patch_db(monkeypatch, fail=frozenset()):
    from resource_explorer.surveyors.database import database_surveyor
    from resource_explorer.workflows import analysis
    from resource_explorer.workflows.analysis import DatabaseAnalysisRunResult

    ran = []

    def execute(slug, aid, activity_id, *, registry=None):
        from resource_explorer.activity_logger import PRESSED_ON

        ran.append((aid, PRESSED_ON.get()))
        status = "error" if aid in fail else "ok"
        registry.update_activity_status(activity_id, status, summary=f"{aid} {'broke' if aid in fail else 'done'}",
                                        detail=json.dumps({"analysis_id": aid, **({"error": f"{aid} broke"} if aid in fail else {})}))
        return DatabaseAnalysisRunResult(status=status, error=f"{aid} broke" if aid in fail else "")

    monkeypatch.setattr(database_surveyor, "database_analysis_has_runner", lambda aid: True)
    monkeypatch.setattr(database_surveyor, "database_analysis_needs_credentials", lambda aid: False)
    monkeypatch.setattr(analysis, "execute_and_record_database_analysis", execute)
    return ran


def test_a_database_overview_is_one_run_of_its_scouting_steps(world, monkeypatch):
    from resource_explorer.start_summary import DATABASE_SCOUTING_STEPS

    registry, client, headers = world
    ran = _patch_db(monkeypatch, fail=frozenset({"row_count_snapshot"}))
    body = client.post("/api/databases/mydb/chain", headers=headers, json={"name": "scouting"}).json()
    assert body["status"] == "started" and len(registry.list_runs(kind=DB_KIND)) == 1
    assert _execute_one(registry) is not None
    assert [a for a, _ in ran] == [a for a, _ in DATABASE_SCOUTING_STEPS], "every step, in order, past the failed one"
    assert all(where == "Resource Explorer Home" for _, where in ran)
    chain_row = registry.get_activity(body["activity_id"])
    d = _detail(chain_row)
    assert chain_row["status"] == "error" and d["failed"] == ["Row counts: row_count_snapshot broke"]
    assert chain_row["summary"].startswith("Quick overview · by chain-tester · 6 steps run · 1 did not finish")
    step_rows = [row for row in _rows(registry, "mydb", "database") if _detail(row).get("analysis_id")]
    assert len(step_rows) == len(DATABASE_SCOUTING_STEPS)
    # Start's card still reads the overview's failures from the step rows (the chain's row is not one of its steps)
    from resource_explorer.start_summary import _activity

    assert _activity(registry, "db", "mydb")["last_run_failed"] == "1 of 6 steps failed: Row counts: row_count_snapshot broke"


def test_a_database_chain_pressed_twice_shows_the_running_one(world, monkeypatch):
    registry, client, headers = world
    _patch_db(monkeypatch)
    first = client.post("/api/databases/mydb/chain", headers=headers, json={"name": "match"}).json()
    again = client.post("/api/databases/mydb/chain", headers=headers, json={"name": "match"}).json()
    assert again["status"] == "running" and again["activity_id"] == first["activity_id"]
    other = client.post("/api/databases/mydb/chain", headers=headers, json={"name": "scouting"})
    assert other.status_code == 409 and "'Match data classes' is already going on this database" in other.json()["detail"]
    assert client.post("/api/databases/mydb/chain", headers=headers, json={"name": "nope"}).status_code == 422
    assert client.post("/api/databases/nope/chain", headers=headers, json={"name": "match"}).status_code == 404
    assert len(registry.list_runs(kind=DB_KIND)) == 1


def test_a_database_step_without_stored_credentials_says_so_and_the_rest_run(world, monkeypatch):
    from resource_explorer.surveyors.database import database_surveyor

    registry, client, headers = world
    ran = _patch_db(monkeypatch)
    monkeypatch.setattr(database_surveyor, "database_analysis_needs_credentials", lambda aid: aid == "schema_inventory")
    from resource_explorer.registry import DatabaseEntity

    registry.register_database(DatabaseEntity(slug="nocred", display_name="No credential", db_type="postgresql",
                                              host="localhost", port=5432, database_name="nocred"))
    body = client.post("/api/databases/nocred/chain", headers=headers, json={"name": "scouting"}).json()
    assert _execute_one(registry) is not None
    assert "schema_inventory" not in [a for a, _ in ran] and len(ran) == 5
    d = _detail(registry.get_activity(body["activity_id"]))
    assert d["failed"][0].startswith("Schema inventory: No stored database credentials")


def test_derives_steps_are_the_installed_ones_once_the_walk_kept_rows(world, monkeypatch):
    """The server's list is the card's own rule (fs-survey.js `derivable`): nothing until a walk kept its per-file rows,
    then every installed step and no uninstalled one."""
    from resource_explorer import filesystem_chain, folder_survey_view

    registry, _client, _headers = world
    view = {"extensions": {"rows": {"kept": False}}, "derived": {"steps": [
        {"analysis_id": "fs_duplicates", "installed": True}, {"analysis_id": "fs_activity", "installed": False},
        {"analysis_id": "fs_permissions", "installed": True}]}}
    monkeypatch.setattr(folder_survey_view, "folder_survey_view", lambda memo, slug: view)
    assert filesystem_chain.steps_of_derive(registry, "one") == []
    view["extensions"]["rows"]["kept"] = True
    assert [s["analysis_id"] for s in filesystem_chain.steps_of_derive(registry, "one")] == ["fs_duplicates", "fs_permissions"]


# ── W2b part 3: each of a stage's steps has its own Run press ────────────────────────────────────────────────────────

def test_one_step_of_a_stage_runs_on_its_own(world, monkeypatch):
    """Duplicate files can run without the rest of the Assessment survey: the run's steps are that one step."""
    registry, client, headers = world
    ran = _patch_analyses(monkeypatch)
    r = client.post("/api/filesystems/one/stage-survey", headers=headers, json={"stage": "assessment", "step": "duplicates"})
    assert r.status_code == 200, r.text
    target = json.loads(registry.list_runs(kind=FS_KIND)[0]["target"])
    assert [s["id"] for s in target["steps"]] == ["duplicates"] and target["step"] == "duplicates"
    assert _execute_one(registry) is not None
    assert ran == ["fs_duplicates"], "only the one step ran"
    assert registry.get_activity(r.json()["activity_id"])["status"] == "ok"


def test_a_step_the_stage_does_not_show_is_refused_with_its_steps(world):
    registry, client, headers = world
    r = client.post("/api/filesystems/one/stage-survey", headers=headers, json={"stage": "discovery", "step": "duplicates"})
    assert r.status_code == 422
    assert "'duplicates' is not a step of the discovery survey here; its steps are: " in r.json()["detail"]
    assert registry.list_runs(kind=FS_KIND) == []


# ── a file system not in Egeria yet: the attach is the run's first step ──────────────────────────────────────────────

@pytest.fixture
def fresh(world, monkeypatch):
    """A file system with no root folder in Egeria. `reach` is what the attach's own check finds."""
    from resource_explorer import file_reach
    from tests import test_files1_register_attach_root as attach

    registry, client, headers = world
    monkeypatch.setattr("resource_explorer.run_queue.consumes_kind_here", lambda kind: True)
    clients = attach._boundary(monkeypatch)
    found = {"reach": "re_only"}

    def probe(slug, reg, **_):
        if isinstance(found["reach"], Exception):
            raise found["reach"]
        reg.record_reachability_check(slug, probed_at="2026-12-22T09:30:00+00:00", outcome=found["reach"],
                                      error_detail=json.dumps({"path": "/x/tree"}))
        return file_reach.fork_for(reg, reg.get_filesystem(slug))

    monkeypatch.setattr(file_reach, "probe_filesystem", probe)

    def press(**body):
        return client.post("/api/filesystems/one/stage-survey", headers=headers,
                           json={"stage": "scouting", "attach_first": True, **body})
    press.registry, press.found, press.saved, press.clients = registry, found, clients[3], clients
    return press


def test_the_attach_is_the_first_part_of_the_queued_overview_and_sends_only_the_folder(fresh):
    q = fresh().json()
    assert q["status"] == "started" and fresh.registry.latest_filesystem_root_proof("one") is None, "queued: nothing sent yet"
    assert fresh().json() == {**fresh().json(), "status": "running", "activity_id": q["activity_id"]}, "a second press follows it"
    assert _execute_one(fresh.registry) is not None and _execute_one(fresh.registry) is None
    proof = fresh.registry.latest_filesystem_root_proof("one")
    assert proof["proof"] == "folder_attached" and proof["recorded_by"] == "chain-tester", "attached as the person"
    row = fresh.registry.get_activity(q["activity_id"])
    assert row["status"] == "ok" and _detail(row)["steps_run"] >= 2 and "stopped" not in _detail(row)
    assert fresh.registry.get_latest_filesystem_survey("one")["survey_data"]["total_files"] == 2
    fresh.saved.assert_not_called()
    assert TOKEN not in json.dumps([row, fresh.registry.list_runs(kind=FS_KIND)], default=str)


@pytest.mark.parametrize("trouble,words", [
    ("nobody", "The reach check says: "), ("probe fails", "The reach check could not run (TimeoutError: probe)"),
    ("not confirmed", "The root folder was not confirmed in Egeria"), ("signed out", "The root folder was not attached to Egeria: "),
    ("egeria down", "The root folder was not attached to Egeria: ")])
def test_the_overview_stops_and_says_why_when_the_folder_is_not_ready(fresh, monkeypatch, trouble, words):
    from resource_explorer import presser_hold

    if trouble == "nobody":
        fresh.found["reach"] = "nobody_can_read"
    elif trouble == "probe fails":
        fresh.found["reach"] = TimeoutError("probe")
    elif trouble == "not confirmed":
        fresh.clients[1].get_asset_by_guid.side_effect = lambda *a, **k: {"elementHeader": {"guid": "another", "type": {"typeName": "FileFolder"}}}
    elif trouble == "egeria down":
        monkeypatch.setattr("resource_explorer.surveyors.filesystem.egeria_filesystem_surveyor.EgeriaFileSystemSurveyor.attach_root_folder",
                            lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no answer")))
    q = fresh().json()
    if trouble == "signed out":
        monkeypatch.setattr(presser_hold, "_token_alive", lambda token: False)
    _execute_one(fresh.registry)
    row = fresh.registry.get_activity(q["activity_id"])
    d = _detail(row)
    assert row["status"] == "error" and d["stopped"] is True and d["failed"][0].startswith(words), d
    assert d["failed"][0].endswith("Nothing was surveyed.") and "steps_run" not in d
    assert fresh.registry.get_latest_filesystem_survey("one") is None


def test_where_the_session_cannot_be_held_nothing_is_queued_and_the_page_is_told(fresh, monkeypatch):
    monkeypatch.setattr("resource_explorer.run_queue.consumes_kind_here", lambda kind: False)
    assert fresh().json() == {"status": "not_queued"} and fresh.registry.list_runs(kind=FS_KIND) == []


def test_a_survey_already_going_without_the_attach_is_not_taken_for_it(fresh):
    plain = fresh(attach_first=False).json()
    r = fresh()
    assert r.status_code == 409 and "Nothing was attached" in r.json()["detail"], r.text
    _execute_one(fresh.registry)
    assert fresh.registry.get_activity(plain["activity_id"])["status"] != "running"
    assert fresh().json()["status"] == "started", "and then the attach goes"


def test_attach_first_goes_with_the_whole_scouting_survey_only(fresh):
    assert fresh(stage="analysis").status_code == 422 and fresh(step="check").status_code == 422
