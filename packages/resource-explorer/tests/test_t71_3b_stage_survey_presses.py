"""T71-3b: one survey per stage for a file system, and what each costs before it starts.

- the four stage surveys, each a chain of existing steps (Scouting: Check, then the metadata-only walk);
- each step's activity entry says "(<Stage> survey, step N of M)", for a queued press and for a derived step;
- a survey is never refused because an earlier stage has not run; a step that needs another step's output says which,
  and offers that step's press ("needs Match data classes (Analysis)");
- every press records wall time and bytes read; the next press says "about N minutes" from that history, or its caps
  and "not measured yet"; above the per-kind threshold it asks once;
- Start's lines "files with data read" and "kinds of data found" read "not looked at yet" until Analysis has run;
- the card's price line is computed by the walk and stored, not computed on the card's read;
- the Scouting survey's walk, pressed through its route with default settings, opens no file (opens counted).

Synthetic trees only; nothing here names a host or reads a testbed.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from resource_explorer import filesystem_stage_surveys as stage

pytestmark = pytest.mark.usefixtures("signed_in_caller")

TOKEN = "tok-test-caller"
RUN_KIND = "filesystem_press_run"

# ── counting opens (the interpreter's own `open` audit event, never a flag) ───────────────────────────────────────────
_WATCH: dict = {"root": None, "opened": []}


def _audit(event, args):
    if event == "open" and _WATCH["root"] and isinstance(args[0], (str, bytes, os.PathLike)):
        path = os.fsdecode(args[0])
        if path.startswith(_WATCH["root"]):
            _WATCH["opened"].append(path)


sys.addaudithook(_audit)


@pytest.fixture(autouse=True)
def _no_operator_overrides(monkeypatch):
    from resource_explorer.surveyors.filesystem import walk_extensions as we

    for name in (we.HASH_ENV, we.HEADS_ENV, stage.ASK_ENV, f"{stage.ASK_ENV}_FILESYSTEM"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def world(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from resource_explorer.auth import create_access_token
    from resource_explorer.registry import FileSystemEntity, ProjectRegistry
    from resource_explorer.web.app import app
    from tests.zone_fakes import open_access

    registry = ProjectRegistry(db_path=str(tmp_path / "stages.db"))
    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **k: setattr(self, "__dict__", registry.__dict__) or None)
    open_access(monkeypatch, caller_if_none="stage-tester")
    root = tmp_path / "tree"
    (root / "docs").mkdir(parents=True)
    (root / "a.csv").write_text("a,b\n1,2\n")
    (root / "b.csv").write_text("c,d\n3,4\n")
    (root / "docs" / "README.md").write_text("# Tree\nWhat this tree holds.\n")
    for slug in ("one", "two"):
        registry.register_filesystem(FileSystemEntity(slug=slug, display_name=slug.title(), local_mount_point=str(root),
                                                      canonical_mount_point="/x/tree", registered_at="2026-12-01T09:00:00"))
        registry.record_reachability_check(slug, probed_at="2026-12-01T09:30:00+00:00", outcome="re_only",
                                           error_detail=json.dumps({"path": "/x/tree"}))
    headers = {"Authorization": "Bearer " + create_access_token(user_id="stage-tester", egeria_token=TOKEN)}
    return registry, TestClient(app), headers, root


def _execute_one(registry):
    from resource_explorer import run_queue

    return run_queue.claim_and_execute_once(registry)


def _fork(surveyor):
    from types import SimpleNamespace

    return SimpleNamespace(surveyor=surveyor)


def _ids(plan, which):
    return [s["id"] for s in next(p for p in plan["stages"] if p["stage"] == which)["steps"]]


# ── 1. the four stage surveys ──────────────────────────────────────────────────────────────────────────────────────────
def test_four_stage_surveys_each_a_chain_of_existing_steps(world):
    from resource_explorer import file_reach

    registry = world[0]
    plan = stage.plan(registry, "one", _fork(file_reach.SURVEYOR_RE))
    assert [p["stage"] for p in plan["stages"]] == ["scouting", "discovery", "assessment", "analysis"]
    assert _ids(plan, "scouting") == ["check", "walk"]                          # "Get a quick overview": Check, then the walk
    assert _ids(plan, "discovery") == ["heads", "contents"]   # T71-8d: kinds of content and layouts
    assert _ids(plan, "assessment") == ["hashes", "suggest", "layout", "permissions", "duplicates", "activity"]
    assert _ids(plan, "analysis") == ["profile", "match", "narratives", "signals", "change", "terms"]
    scouting = plan["stages"][0]
    assert scouting["default"] is True and not any(p["default"] for p in plan["stages"][1:])
    walk = scouting["steps"][1]
    assert walk["press"] == "survey" and walk["content"] == "" and walk["cost_words"] == "metadata"
    assert plan["rule"].startswith("The stage is a suggested order, not a gate")
    # Every step carries a declared cost class in the page's words: none is "not declared".
    for p in plan["stages"]:
        for s in p["steps"]:
            assert s["cost_class"] and s["cost_words"] != "not declared", (p["stage"], s["id"])


def test_beside_egerias_survey_the_walk_presses_are_measure_beside(world):
    from resource_explorer import file_reach

    plan = stage.plan(world[0], "one", _fork(file_reach.SURVEYOR_EGERIA))
    assert _ids(plan, "discovery") == ["measure", "contents"]
    assert _ids(plan, "assessment")[0] == "hashes-beside"
    beside = next(p for p in plan["stages"] if p["stage"] == "assessment")["steps"][0]
    assert beside["press"] == "measure" and beside["content"] == "hashes"


# ── 2. never blocked; what a step needs is said with its press ─────────────────────────────────────────────────────────
def test_a_later_survey_is_offered_with_no_earlier_stage_run(world):
    """No walk, no profile, no match: every stage still lists its steps and its press; nothing says refused or blocked."""
    from resource_explorer import file_reach

    registry, client, headers, _ = world
    plan = stage.plan(registry, "one", _fork(file_reach.SURVEYOR_RE))
    text = json.dumps(plan).lower()
    assert "blocked" not in text and "refused" not in text and "run scouting first" not in text
    assert all(p["steps"] for p in plan["stages"])
    # The Assessment survey's first step queues with no earlier walk at all.
    r = client.post("/api/filesystems/one/folder-survey", headers=headers,
                    json={"queued": True, "content": "hashes", "chain": {"stage": "assessment", "n": 1, "m": 5}})
    assert r.status_code == 200 and r.json()["status"] == "started", r.text


def test_personal_or_sensitive_data_in_assessment_needs_match_and_offers_it():
    needs = stage.sensitive_line(None)
    assert needs == {"state": "needs", "words": "needs Match data classes (Analysis)", "press": "match-classes"}
    assert "0" not in needs["words"]
    ran = stage.sensitive_line({"run": {"privacy_relevant": 3, "ran_at": "2026-12-05T10:00:00"}})
    assert ran["state"] == "measured" and ran["count"] == 3 and ran["words"].startswith("3 columns matched")
    none = stage.sensitive_line({"run": {"privacy_relevant": 0, "ran_at": "2026-12-05T10:00:00"}})
    assert none["words"].startswith("no column matched")


# ── 3. step N of M on the activity entry ───────────────────────────────────────────────────────────────────────────────
def test_a_queued_step_says_its_place_in_the_survey_from_queue_to_end(world):
    registry, client, headers, _ = world
    q = client.post("/api/filesystems/two/folder-survey", headers=headers,
                    json={"queued": True, "content": "hashes", "chain": {"stage": "assessment", "n": 1, "m": 5}})
    assert q.status_code == 200, q.text
    run = registry.list_runs(kind=RUN_KIND)[0]
    target = json.loads(run["target"])
    assert target["content"] == "hashes" and target["chain"] == {"stage": "assessment", "n": 1, "m": 5}
    opened = registry.get_activity(q.json()["activity_id"])
    assert opened["summary"].startswith("Detail every file with content hashes (Assessment survey, step 1 of 5) · by stage-tester")
    assert _execute_one(registry) is not None
    closed = registry.get_activity(q.json()["activity_id"])
    assert closed["status"] == "ok", closed
    assert closed["summary"].split(" · ")[0] == "Detail every file with content hashes (Assessment survey, step 1 of 5)"
    assert json.loads(closed["detail"])["chain"] == {"stage": "assessment", "n": 1, "m": 5}
    # The walk the run took hashed: the content work is on the walk record.
    sd = registry.get_latest_filesystem_survey("two")["survey_data"]
    assert sd["walk_extensions"]["content_work"]["hashing"] == "with hashes"


def test_a_chain_out_of_range_is_dropped_never_said():
    assert stage.chain_of({"stage": "assessment", "n": 7, "m": 5}) is None
    assert stage.chain_of({"stage": "nowhere", "n": 1, "m": 2}) is None
    assert stage.chain_of({"stage": "analysis", "n": "2", "m": "5"}) == {"stage": "analysis", "n": 2, "m": 5}
    assert " · " not in stage.chain_label("analysis", 2, 5)


def test_a_derived_step_of_a_survey_says_its_place_at_start_and_end(world, monkeypatch):
    from resource_explorer.workflows import analysis as wa

    registry, client, headers, _ = world
    monkeypatch.setattr("resource_explorer.workflows.analysis.filesystem_library_step_key", lambda a: "fs_permissions")
    monkeypatch.setattr("resource_explorer.surveyors.survey_step_host.library_step_missing_reason", lambda s, k: "")
    r = client.post("/api/filesystems/one/analyses/fs_permissions/run?chain_stage=assessment&chain_n=3&chain_m=5",
                    headers=headers)
    assert r.status_code == 200, r.text
    started = registry.get_activity(r.json()["activity_id"])
    assert started["summary"].endswith("(Assessment survey, step 3 of 5)")
    target = json.loads(registry.list_runs(kind="filesystem_analysis_run")[0]["target"])
    assert target["chain"] == {"stage": "assessment", "n": 3, "m": 5}

    class _Result:
        status, summary, error, annotations = "ok", "12 files · 1 world-writable", "", None

    monkeypatch.setattr(wa, "run_filesystem_analysis", lambda slug, aid, registry=None: _Result())
    monkeypatch.setattr(wa, "_refresh_board_summaries_after_run", lambda *a, **k: None)
    monkeypatch.setattr(wa, "_executor_of_step", lambda *a, **k: {})
    wa.execute_and_record_filesystem_analysis("one", "fs_permissions", r.json()["activity_id"], registry=registry,
                                              chain=target["chain"])
    ended = registry.get_activity(r.json()["activity_id"])
    assert ended["summary"] == "12 files · 1 world-writable (Assessment survey, step 3 of 5)"


# ── 4. the walk's content work per stage ───────────────────────────────────────────────────────────────────────────────
def test_the_walk_press_takes_the_stage_content_and_refuses_anything_else(world, monkeypatch):
    _, client, headers, _ = world
    seen = []
    from resource_explorer.surveyors.filesystem import survey_definition_adapter as sda

    real = sda._run_filesystem_inventory

    def spy(fs, reg, fork=None, content_work=None, **kw):
        seen.append(content_work)
        return real(fs, reg, fork=fork, content_work=content_work, **kw)

    monkeypatch.setattr(sda, "_run_filesystem_inventory", spy)
    for content in ("", "heads", "hashes"):
        r = client.post("/api/filesystems/one/folder-survey", headers=headers, json={"content": content})
        assert r.status_code == 200, r.text
    assert seen[0] is None                                            # the default walk: the operator default, no content
    assert (seen[1].heads, seen[1].hash) == (True, False) and (seen[2].heads, seen[2].hash) == (False, True)
    bad = client.post("/api/filesystems/one/folder-survey", headers=headers, json={"content": "everything"})
    assert bad.status_code == 422 and "heads, hashes" in bad.json()["detail"]


def test_where_egeria_leads_the_hash_pass_is_measure_beside_with_hashes(world, monkeypatch):
    from resource_explorer import file_reach
    from resource_explorer.surveyors.filesystem import walk_extensions as we

    _, client, headers, _ = world
    real_fork = file_reach.ensure_checked
    monkeypatch.setattr(file_reach, "ensure_checked", lambda slug, reg: _egeria_fork(real_fork(slug, reg)))
    got = []

    def alongside(fs, reg, egeria_report_guid="", content_work=None):
        got.append(content_work)
        return {"surveyed_at": "2026-12-07T10:00:00+00:00", "walk_limits": {"capped": False},
                "walk_extensions": {"run_id": "2026-12-07T10:00:00+00:00", "files": 3, "rows_kept": {"rows": 3},
                                    "hashes": {"budget": {"bytes_hashed": 1234}}}}

    monkeypatch.setattr(we, "run_alongside_egeria", alongside)
    r = client.post("/api/filesystems/one/walk-extensions", headers=headers, json={"content": "hashes"})
    assert r.status_code == 200, r.text
    assert (got[0].hash, got[0].heads) == (True, False) and r.json()["bytes_read"] == 1234
    plain = client.post("/api/filesystems/one/walk-extensions", headers=headers, json={})
    assert plain.status_code == 200 and (got[1].heads, got[1].hash) == (True, False)    # Discovery's press, as before
    # The walk press refuses a content choice where Egeria leads: Measure beside reads it there.
    refused = client.post("/api/filesystems/one/folder-survey", headers=headers, json={"content": "hashes"})
    assert refused.status_code == 409 and "Detail every file reads the content hashes" in refused.json()["detail"]


def _egeria_fork(fork):
    from dataclasses import replace

    from resource_explorer import file_reach

    try:
        return replace(fork, state=file_reach.EGERIA, surveyor=file_reach.SURVEYOR_EGERIA)
    except TypeError:
        fork.state, fork.surveyor = file_reach.EGERIA, file_reach.SURVEYOR_EGERIA
        return fork


# ── 5. cost before start: recorded, estimated, asked once ──────────────────────────────────────────────────────────────
def test_every_press_records_wall_time_and_bytes_read(world):
    registry, client, headers, _ = world
    r = client.post("/api/filesystems/one/folder-survey", headers=headers, json={"content": "hashes"})
    assert r.status_code == 200, r.text
    rows = registry.query_step_runs(slug="one", step_key="press:survey:hashes", entity_type="filesystem")
    assert len(rows) == 1
    m = rows[0]["metrics"]
    assert m["wall_ms"] >= 0 and m["files"] == r.json()["total_files"]
    assert isinstance(m["bytes_read"], int) and m["bytes_read"] > 0          # the hash pass read the CSVs and the README
    client.post("/api/filesystems/one/folder-survey", headers=headers, json={})
    plain = registry.query_step_runs(slug="one", step_key="press:survey", entity_type="filesystem")
    assert plain and plain[0]["metrics"]["bytes_read"] is None, "a walk that read no content counts no bytes, never 0"


def test_a_queued_press_records_its_cost_in_the_run(world):
    registry, client, headers, _ = world
    client.post("/api/filesystems/two/folder-survey", headers=headers, json={"queued": True})
    assert registry.query_step_runs(slug="two", step_key="press:survey", entity_type="filesystem") == []
    _execute_one(registry)
    rows = registry.query_step_runs(slug="two", step_key="press:survey", entity_type="filesystem")
    assert len(rows) == 1 and rows[0]["metrics"]["wall_ms"] >= 0


def test_the_estimate_is_measured_history_else_caps_and_not_measured_yet(world):
    from resource_explorer import file_reach

    registry = world[0]
    walk = stage.STEPS["scouting"][1]
    first = stage.estimate(registry, "one", walk, files=1000)
    assert first["measured"] is False and first["seconds"] is None
    assert first["words"].endswith("not measured yet") and "at most 100,000 entries" in first["words"]
    # Another file system measured: a per-file rate, scaled to this one's size.
    stage.record_press_cost(registry, "two", "survey", 120.0, {"total_files": 1000})
    similar = stage.estimate(registry, "one", walk, files=4000)
    assert similar["measured"] and round(similar["seconds"]) == 480 and similar["words"] == "about 8 minutes on similar size"
    # This file system measured: its own last run.
    stage.record_press_cost(registry, "one", "survey", 30.0, {"total_files": 1000})
    own = stage.estimate(registry, "one", walk, files=4000)
    assert own["words"] == "under a minute, as its last run here"
    plan = stage.plan(registry, "one", _fork(file_reach.SURVEYOR_RE), files=4000)
    scouting = plan["stages"][0]
    assert scouting["estimate"]["words"].startswith("under a minute for the measured steps")   # Check is not measured yet
    assert scouting["ask"] is False


def test_above_the_threshold_the_survey_asks_once(world, monkeypatch):
    from resource_explorer import file_reach

    registry = world[0]
    stage.record_press_cost(registry, "one", "survey", 11 * 60.0, {"total_files": 10})
    plan = stage.plan(registry, "one", _fork(file_reach.SURVEYOR_RE))
    assert plan["threshold_minutes"] == stage.ASK_MINUTES_DEFAULT and plan["stages"][0]["ask"] is True
    monkeypatch.setenv(f"{stage.ASK_ENV}_FILESYSTEM", "20")
    plan = stage.plan(registry, "one", _fork(file_reach.SURVEYOR_RE))
    assert plan["threshold_minutes"] == 20 and plan["stages"][0]["ask"] is False


# ── 6. Start's lines that need Analysis ────────────────────────────────────────────────────────────────────────────────
def test_start_lines_read_not_looked_at_yet_until_analysis_has_run():
    before = stage.start_lines({"run": None}, {"run": None})
    assert before["files_with_data_read"] == {"value": None, "words": "not looked at yet"}
    assert before["kinds_of_data_found"] == {"value": None, "words": "not looked at yet"}
    after = stage.start_lines(
        {"run": {"counts": {"profiled": 4}}},
        {"run": {"matches": [{"established": True, "matched_qualified_name": "DataClass::email"},
                             {"established": True, "matched_qualified_name": "DataClass::email"},
                             {"established": True, "matched_qualified_name": "DataClass::date"},
                             {"established": False, "matched_qualified_name": "DataClass::name"}]}})
    assert after["files_with_data_read"]["words"] == "4" and after["kinds_of_data_found"]["value"] == 2
    zero = stage.start_lines({"run": {"counts": {"profiled": 0}}}, {"run": {"matches": []}})
    assert zero["files_with_data_read"]["words"] == "0" and zero["kinds_of_data_found"]["words"] == "0"   # looked, none


def test_the_card_read_carries_the_stage_surveys_and_the_start_lines(world):
    _, client, headers, _ = world
    v = client.get("/api/filesystems/one/folder-survey", headers=headers).json()
    assert [p["stage"] for p in v["stage_surveys"]["stages"]] == ["scouting", "discovery", "assessment", "analysis"]
    assert v["start_lines"]["files_with_data_read"]["words"] == "not looked at yet"


# ── 7. the price line: computed by the walk, stored, served from the row ───────────────────────────────────────────────
def test_the_price_line_is_stored_by_the_walk_and_served_without_computing_it(world, monkeypatch):
    from resource_explorer.surveyors.filesystem import walk_derived

    registry, client, headers, _ = world
    assert client.post("/api/filesystems/one/folder-survey", headers=headers, json={}).status_code == 200
    stored = json.loads(registry.get_setting(stage.PRICE_KEY + "one"))
    assert stored["walk_id"] == registry.latest_filesystem_survey_id("one") and "last run" in stored["price"]["words"]

    def boom(*a, **k):
        raise AssertionError("the price was computed on the card's read")

    monkeypatch.setattr(walk_derived, "price", boom)
    monkeypatch.setattr(walk_derived, "measure_price", boom)
    v = client.get("/api/filesystems/one/folder-survey", headers=headers)
    assert v.status_code == 200 and v.json()["price"]["words"] == stored["price"]["words"]


def test_a_newer_walk_replaces_the_stored_price(world):
    registry, client, headers, root = world
    client.post("/api/filesystems/one/folder-survey", headers=headers, json={})
    first = json.loads(registry.get_setting(stage.PRICE_KEY + "one"))["walk_id"]
    (root / "c.csv").write_text("e\n5\n")
    client.post("/api/filesystems/one/folder-survey", headers=headers, json={})
    second = json.loads(registry.get_setting(stage.PRICE_KEY + "one"))
    assert second["walk_id"] != first and second["walk_id"] == registry.latest_filesystem_survey_id("one")
    assert "4 files" in second["price"]["words"]


# ── 8. the Scouting survey's walk opens no file ────────────────────────────────────────────────────────────────────────
def test_the_scouting_walk_through_its_press_opens_no_file(world):
    registry, client, headers, root = world
    _WATCH["root"], _WATCH["opened"] = str(root.resolve()), []
    try:
        r = client.post("/api/filesystems/one/folder-survey", headers=headers, json={})
    finally:
        opened, _WATCH["root"] = list(_WATCH["opened"]), None
    assert r.status_code == 200, r.text
    assert opened == [], [Path(p).name for p in opened]
    sd = registry.get_latest_filesystem_survey("one")["survey_data"]
    assert sd["total_files"] == 3 and sd["walk_extensions"]["content_work"]["hashing"] == "metadata only"


# ── 9. the fingerprint press joins the queued presses ──────────────────────────────────────────────────────────────────
def test_the_fingerprint_press_is_a_queued_session_press(world, monkeypatch):
    from resource_explorer import filesystem_press

    registry, client, headers, _ = world
    assert "fingerprints" in filesystem_press.WHAT and "fingerprints" in filesystem_press.NEEDS_SESSION
    client.post("/api/filesystems/one/folder-survey", headers=headers, json={"content": "hashes"})
    monkeypatch.setattr("resource_explorer.run_queue.consumes_kind_here", lambda kind: True)
    monkeypatch.setattr(registry.__class__, "get_filesystem",
                        lambda self, slug, _real=registry.__class__.get_filesystem: _with_guid(_real(self, slug)))
    q = client.post("/api/filesystems/one/walk-extensions/publish-fingerprints", headers=headers,
                    json={"queued": True, "chain": {"stage": "assessment", "n": 6, "m": 6}})
    assert q.status_code == 200, q.text
    assert q.json()["status"] == "started" and q.json()["press"] == "fingerprints"
    target = json.loads(registry.list_runs(kind=RUN_KIND)[0]["target"])
    assert target["press"] == "fingerprints" and target["presser"] == "stage-tester" and target.get("held_by")
    entry = registry.get_activity(q.json()["activity_id"])
    assert entry["summary"].startswith("Publish fingerprints (Assessment survey, step 6 of 6)")


def _with_guid(fs):
    if fs is not None:
        fs.egeria_asset_guid = fs.egeria_asset_guid or "fs-guid-1"
    return fs
