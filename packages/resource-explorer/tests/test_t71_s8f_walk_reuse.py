"""T71 S8f: a stage survey never repeats a fresh walk, nor a fresh reach check (SYNTHETIC data only).

A Discovery survey run soon after Scouting walked the whole tree again just to open the narrative files. Pinned:
  * after a fresh walk the files are not listed again: the plan says "uses the file detail of ...", its estimate counts no walk time, and the step's
    row says which walk it used;
  * a walk older than `RE_WALK_FRESH_HOURS` (or the setting 0) walks as before;
  * a stored walk that lists no narrative file says "nothing to read" at once and opens no file;
  * with narrative files listed, exactly those files are opened, and the heads are kept on that walk's own row;
  * a step run on its own (its own Run) runs: the files are listed again, and the plan says so with its real cost;
  * the reach check is used again within `RE_REACH_FRESH_MINUTES`, checked again after it, and a failed check never.
The settings are read from the module (the configured value), never a literal here.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

pytestmark = pytest.mark.usefixtures("signed_in_caller")

TOKEN = "tok-test-caller"


@pytest.fixture
def world(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from resource_explorer.auth import create_access_token
    from resource_explorer.registry import FileSystemEntity, ProjectRegistry
    from resource_explorer.web.app import app
    from tests.zone_fakes import open_access

    registry = ProjectRegistry(db_path=str(tmp_path / "s8f.db"))
    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **k: setattr(self, "__dict__", registry.__dict__) or None)
    open_access(monkeypatch, caller_if_none="walk-tester")
    monkeypatch.delenv("RE_WALK_FRESH_HOURS", raising=False)
    monkeypatch.delenv("RE_REACH_FRESH_MINUTES", raising=False)
    trees = {}
    for slug, readme in (("docs", True), ("bare", False)):
        root = tmp_path / slug
        (root / "data" / "sub").mkdir(parents=True)
        (root / "data" / "a.csv").write_text("a,b\n1,2\n")
        (root / "data" / "sub" / "b.csv").write_text("c\n3\n")
        if readme:
            (root / "README.md").write_text("# The tree\n\nWhat this tree holds.\n")
            (root / "data" / "NOTES.txt").write_text("Notes on the data.\n")
        trees[slug] = root
        registry.register_filesystem(FileSystemEntity(slug=slug, display_name=slug.title(), local_mount_point=str(root),
                                                      canonical_mount_point=f"/x/{slug}",
                                                      registered_at="2026-12-01T09:00:00"))
        registry.record_reachability_check(slug, probed_at="2026-12-01T09:30:00+00:00", outcome="re_only",
                                           error_detail=json.dumps({"path": f"/x/{slug}"}))
    headers = {"Authorization": "Bearer " + create_access_token(user_id="walk-tester", egeria_token=TOKEN)}
    return registry, TestClient(app), headers, trees


@pytest.fixture
def walks(monkeypatch):
    """Counts every walk of the tree (the RE-led inventory the walk presses run)."""
    from resource_explorer.surveyors.filesystem import survey_definition_adapter as sda

    seen: list[str] = []
    real = sda._run_filesystem_inventory

    def counted(fs, registry, **kw):
        seen.append(fs.slug)
        return real(fs, registry, **kw)

    monkeypatch.setattr(sda, "_run_filesystem_inventory", counted)
    return seen


@pytest.fixture
def opened(monkeypatch):
    """Every file opened for its narrative head."""
    from resource_explorer.surveyors.filesystem import walk_extensions as we

    seen: list[str] = []
    real = we.read_plain_file

    def spy(path, max_bytes, **kw):
        seen.append(str(path))
        return real(path, max_bytes, **kw)

    monkeypatch.setattr(we, "read_plain_file", spy)
    return seen


def _walk(client, headers, slug):
    r = client.post(f"/api/filesystems/{slug}/folder-survey", headers=headers, json={})
    assert r.status_code == 200, r.text
    return r.json()["surveyed_at"]


def _stage(registry, client, headers, slug, stage, step=""):
    from resource_explorer import run_queue

    r = client.post(f"/api/filesystems/{slug}/stage-survey", headers=headers,
                    json={"stage": stage, **({"step": step} if step else {})})
    assert r.status_code == 200, r.text
    run_queue.claim_and_execute_once(registry)
    return r.json()["activity_id"]


def _row(registry, slug, needle):
    rows = [r for r in registry.list_activity(entity_type="filesystem", entity_slug=slug, limit=100)
            if needle in (r.get("summary") or "")]
    assert rows, f"no row with {needle!r}"
    return rows[0]


def _plan_step(client, headers, slug, stage, step_id):
    from resource_explorer import file_reach
    from resource_explorer import filesystem_stage_surveys as fss
    from resource_explorer.registry import ProjectRegistry

    reg = ProjectRegistry()
    plan = fss.plan(reg, slug, file_reach.fork_for(reg, reg.get_filesystem(slug)))
    stage_row = next(s for s in plan["stages"] if s["stage"] == stage)
    return stage_row, next(s for s in stage_row["steps"] if s["id"] == step_id)


# ── Discovery after a fresh walk ─────────────────────────────────────────────────────────────────────────────────────

def test_discovery_after_a_fresh_walk_runs_no_walk_and_says_which_walk(world, walks, opened):
    from resource_explorer import walk_reuse as wr

    registry, client, headers, _trees = world
    run = _walk(client, headers, "docs")
    assert walks == ["docs"]
    _, step = _plan_step(client, headers, "docs", "discovery", "heads")
    assert step["estimate"]["words"].startswith(f"uses the file detail of {wr.time_words(run)}")
    assert step["estimate"]["seconds"] == 0.0, "the estimate counts no walk time"

    chain = _stage(registry, client, headers, "docs", "discovery")
    assert walks == ["docs"], "no second walk"
    row = _row(registry, "docs", "Detail every file with narrative heads (Discovery survey, step 1 of")
    assert row["status"] == "ok"
    assert f"uses the file detail of {wr.time_words(run)}" in row["summary"]
    assert "from the file detail of" in row["summary"]
    assert json.loads(registry.get_activity(chain)["detail"])["failed"] == []


def test_with_narrative_files_listed_only_those_are_opened_and_kept_on_that_walk(world, walks, opened):
    from resource_explorer.surveyors.filesystem import narrative_docs
    from resource_explorer.surveyors.filesystem import walk_extensions as we

    registry, client, headers, trees = world
    run = _walk(client, headers, "docs")
    listed = we.narrative_candidates(registry.list_filesystem_walk_files("docs", run), trees["docs"].name)
    assert {e["file"] for e in listed} == {"README.md", "data/NOTES.txt"}
    opened.clear()
    _stage(registry, client, headers, "docs", "discovery")
    assert {str(p) for p in opened} == {str(trees["docs"] / e["file"]) for e in listed}, "the listed set, no other"
    got_run, entries = narrative_docs.newest_narratives(registry, "docs")
    assert got_run == run, "the heads name the walk they came from"
    assert {e["file"] for e in entries} == {"README.md", "data/NOTES.txt"}
    readme = next(e for e in entries if e["file"] == "README.md")
    assert "The tree" in readme["title"] and "What this tree holds." in readme["description"]


def test_a_walk_that_lists_no_narrative_file_says_nothing_to_read_and_opens_none(world, walks, opened):
    from resource_explorer import walk_reuse as wr

    registry, client, headers, _trees = world
    run = _walk(client, headers, "bare")
    opened.clear()
    _stage(registry, client, headers, "bare", "discovery")
    assert walks == ["bare"] and opened == []
    row = _row(registry, "bare", "Detail every file with narrative heads (Discovery survey")
    assert f"nothing to read · the file detail of {wr.time_words(run)} found no narrative file" in row["summary"]


def test_a_fresh_walk_a_later_check_found_changed_is_not_used_again(world, walks):
    """Survey again after "Check for changes" said changed: the tree is walked, not answered from the changed walk."""
    from resource_explorer import change_check as cc
    from resource_explorer import walk_reuse as wr

    registry, client, headers, trees = world
    _walk(client, headers, "docs")
    assert cc.run_check(registry, "filesystem", "docs")["result"] == cc.UNCHANGED
    assert wr.fresh_walk(registry, "docs")["use"] is True, "unchanged: still used"
    (trees["docs"] / "data" / "new.csv").write_text("z\n1\n")
    assert cc.run_check(registry, "filesystem", "docs")["result"] == cc.CHANGED
    got = wr.fresh_walk(registry, "docs")
    assert got["use"] is False and "found changes since the file detail of" in got["why"]
    _, step = _plan_step(client, headers, "docs", "discovery", "heads")
    assert not step["estimate"]["words"].startswith("uses the file detail of")

    _stage(registry, client, headers, "docs", "scouting")
    assert walks == ["docs", "docs"], "walked again"
    assert wr.fresh_walk(registry, "docs")["use"] is True, "the new walk can be used"
    assert cc.run_check(registry, "filesystem", "docs")["result"] == cc.UNCHANGED, "and the change is not found again"


def test_scouting_after_a_fresh_walk_uses_it_too_and_the_single_press_still_walks(world, walks):
    registry, client, headers, _trees = world
    _walk(client, headers, "docs")
    _stage(registry, client, headers, "docs", "scouting")
    assert walks == ["docs"]
    assert "the files are not listed again" in _row(registry, "docs", "Detail every file (Scouting survey")["summary"]
    _walk(client, headers, "docs")
    assert walks == ["docs", "docs"], "Detail every file on its own is a fresh walk on purpose"


# ── A step run on its own runs ──

def test_detail_every_file_run_on_its_own_lists_the_files_again(world, walks):
    registry, client, headers, trees = world
    before = _walk(client, headers, "docs")
    (trees["docs"] / "data" / "new.csv").write_text("d\n4\n")
    _stage(registry, client, headers, "docs", "scouting", step="walk")
    assert walks == ["docs", "docs"]
    newest = registry.list_filesystem_walk_runs("docs")[0]["run_id"]
    assert newest != before
    assert any("new.csv" in json.dumps(r, default=str) for r in registry.list_filesystem_walk_files("docs", newest))


def test_the_plan_says_what_run_does_and_the_whole_survey_still_reuses(world, walks):
    registry, client, headers, _trees = world
    _walk(client, headers, "docs")
    _, step = _plan_step(client, headers, "docs", "scouting", "walk")
    alone = step["estimate"]["alone"]
    assert step["estimate"]["reused"] and step["estimate"]["seconds"] == 0.0, "the survey still counts it as nothing"
    assert alone["words"].startswith("the survey uses the file detail of ")
    assert "Run lists the files again (" in alone["words"] and "not listed again" not in alone["words"]
    assert alone["ask"] is False
    _stage(registry, client, headers, "docs", "scouting")
    assert walks == ["docs"]


def test_a_long_listing_run_on_its_own_asks_first_although_the_survey_would_skip_it(world, monkeypatch):
    from resource_explorer import filesystem_stage_surveys as fss

    _registry, client, headers, _trees = world
    _walk(client, headers, "docs")
    monkeypatch.setattr(fss, "estimate", lambda *a, **k: {"measured": True, "seconds": 7200.0, "words": "about 2 hours"})
    _, step = _plan_step(client, headers, "docs", "scouting", "walk")
    assert step["estimate"]["alone"]["ask"] is True and step["estimate"]["alone"]["cost"] == "about 2 hours"


def test_hashes_and_check_run_on_their_own_run_again_and_heads_still_use_the_listing(world, walks, opened, monkeypatch):
    from resource_explorer import file_reach
    from resource_explorer import walk_reuse as wr

    registry, client, headers, _trees = world
    _walk(client, headers, "docs")
    _stage(registry, client, headers, "docs", "discovery", step="heads")
    assert walks == ["docs"] and opened, "the heads are read from the files the fresh walk listed"
    _stage(registry, client, headers, "docs", "assessment", step="hashes")
    assert walks == ["docs", "docs"] and wr.fresh_walk(registry, "docs", need_hashes=True)["use"]
    _stage(registry, client, headers, "docs", "assessment", step="hashes")
    assert walks == ["docs"] * 3, "a walk that hashed is there, and Run hashes again"
    probes: list[str] = []
    monkeypatch.setattr(file_reach, "probe_filesystem", lambda slug, reg, **k: probes.append(slug))
    _stage(registry, client, headers, "docs", "scouting", step="check")
    assert probes == ["docs"]


# ── A stale walk, and the setting ────────────────────────────────────────────────────────────────────────────────────

def test_a_walk_older_than_the_setting_walks_again(world, walks, monkeypatch):
    registry, client, headers, _trees = world
    _walk(client, headers, "docs")
    monkeypatch.setenv("RE_WALK_FRESH_HOURS", "0")
    _, step = _plan_step(client, headers, "docs", "discovery", "heads")
    assert not step["estimate"].get("reused") and "RE_WALK_FRESH_HOURS=0" in step["estimate"]["walks_because"]
    _stage(registry, client, headers, "docs", "discovery")
    assert walks == ["docs", "docs"]


def test_freshness_follows_the_configured_hours(world, monkeypatch):
    from resource_explorer import walk_reuse as wr

    registry, client, headers, _trees = world
    run = _walk(client, headers, "docs")
    at = datetime.fromisoformat(run)
    at = at if at.tzinfo else at.replace(tzinfo=UTC)
    for hours in (wr.DEFAULT_WALK_FRESH_HOURS, 2):
        if hours != wr.DEFAULT_WALK_FRESH_HOURS:
            monkeypatch.setenv(wr.WALK_FRESH_ENV, str(hours))
        h = wr.walk_fresh_hours()
        assert h == hours
        assert wr.fresh_walk(registry, "docs", now=at + timedelta(hours=h, minutes=-1))["use"]
        late = wr.fresh_walk(registry, "docs", now=at + timedelta(hours=h, minutes=1))
        assert not late["use"] and f"older than {h} hour" in late["why"]


def test_hashes_are_used_again_only_from_a_walk_that_hashed(world):
    from resource_explorer import walk_reuse as wr

    registry, client, headers, _trees = world
    _walk(client, headers, "docs")
    assert wr.fresh_walk(registry, "docs")["use"]
    no = wr.fresh_walk(registry, "docs", need_hashes=True)
    assert not no["use"] and "did not hash" in no["why"]


# ── The reach check ──────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_passed_check_is_used_within_the_window_and_checked_again_after(world):
    from resource_explorer import walk_reuse as wr

    registry, _client, _headers, _trees = world
    now = datetime.now(UTC)
    registry.record_reachability_check("docs", probed_at=now.isoformat(), outcome="re_only",
                                       error_detail=json.dumps({"path": "/x/docs"}))
    m = wr.reach_fresh_minutes()
    assert wr.fresh_reach(registry, "docs", now=now + timedelta(minutes=m - 1))["use"]
    assert not wr.fresh_reach(registry, "docs", now=now + timedelta(minutes=m + 1))["use"]


def test_the_reach_window_follows_the_setting(world, monkeypatch):
    from resource_explorer import walk_reuse as wr

    registry, _client, _headers, _trees = world
    now = datetime.now(UTC)
    registry.record_reachability_check("docs", probed_at=now.isoformat(), outcome="re_only",
                                       error_detail=json.dumps({"path": "/x/docs"}))
    monkeypatch.setenv(wr.REACH_FRESH_ENV, "5")
    m = wr.reach_fresh_minutes()
    assert m == 5
    assert wr.fresh_reach(registry, "docs", now=now + timedelta(minutes=m - 1))["use"]
    assert not wr.fresh_reach(registry, "docs", now=now + timedelta(minutes=m + 1))["use"]


def test_a_failed_check_is_never_used_again(world):
    from resource_explorer import walk_reuse as wr

    registry, _client, _headers, _trees = world
    now = datetime.now(UTC)
    registry.record_reachability_check("docs", probed_at=now.isoformat(), outcome="nobody_can_read",
                                       error_detail=json.dumps({"path": "/x/docs", "re_why": "denied"}))
    got = wr.fresh_reach(registry, "docs", now=now + timedelta(seconds=5))
    assert not got["use"] and "did not pass" in got["why"]


def test_scouting_right_after_a_walk_reuses_the_check_and_the_walk(world, walks, monkeypatch):
    from resource_explorer import file_reach

    registry, client, headers, _trees = world
    _walk(client, headers, "docs")         # the walk records that Resource Explorer read the path, now
    probes: list[str] = []
    monkeypatch.setattr(file_reach, "probe_filesystem", lambda slug, reg, **k: probes.append(slug))
    _stage(registry, client, headers, "docs", "scouting")
    assert probes == [] and walks == ["docs"]
    assert "uses the check of" in _row(registry, "docs", "Check again (Scouting survey, step 1 of")["summary"]
