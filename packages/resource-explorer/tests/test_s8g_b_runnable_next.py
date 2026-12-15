"""S8g B: the failure card's next step must be runnable (SYNTHETIC data only).

The owner's gate walk (2026-12-14): a file system surveyed only by Egeria's Folder Survey, with no walk of Resource
Explorer's own, failed "Profile data files" ("no walk of this file system yet"). Its card then offered "Profile data
files, then Match data classes · 2 steps", which failed the same way, and its "Open where it ran" link went to Discovery
for a step T71-3 puts in Analysis. Pinned here:
  * B1: a missing walk is a prerequisite: the chain adds the step that walks here (Measure beside Egeria's survey where
    Egeria's Folder Survey leads; Walk the folders where Resource Explorer leads), as 3 steps, with the walk's cost;
  * B1, the general rule: where no step can walk the file system, no chain is offered (the button says why) and the press
    is refused before anything is queued;
  * B1, end to end: the 3-step chain walks, then profiles, then matches;
  * B2: the failure link opens the stage of the step that failed, Analysis for Profile and Discovery for Measure beside.
"""
from __future__ import annotations

import json

import pytest

from tests.test_t71_8a_step_prerequisites import _domain, _execute_one

pytestmark = pytest.mark.usefixtures("signed_in_caller")

TOKEN = "tok-test-caller"
KIND = "filesystem_press_run"
#: reach outcomes as the probe stores them (file_reach._fork_from_row)
EGERIA_LEADS, RE_LEADS, NOBODY = "egeria_verified", "re_only", "nobody_can_read"


@pytest.fixture
def world(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from resource_explorer.auth import create_access_token
    from resource_explorer.registry import FileSystemEntity, ProjectRegistry
    from resource_explorer.web.app import app

    from tests.zone_fakes import open_access

    registry = ProjectRegistry(db_path=str(tmp_path / "s8g-b.db"))
    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **k: setattr(self, "__dict__", registry.__dict__) or None)
    open_access(monkeypatch, caller_if_none="s8g-tester")
    root = tmp_path / "tree"
    (root / "sub").mkdir(parents=True)
    (root / "a.csv").write_text("a,b\n1,2\n")
    (root / "sub" / "b.txt").write_text("hello\n")
    registry.register_filesystem(FileSystemEntity(slug="trialbox", display_name="TrialBox", local_mount_point=str(root),
                                                  canonical_mount_point="/x/tree", registered_at="2026-12-01T09:00:00"))
    with registry._conn() as conn:          # surveyed (by someone), never walked by Resource Explorer: no per-file rows
        conn.execute("UPDATE file_systems SET file_count = 2, data_file_count = 1, last_surveyed_at = ? WHERE slug = ?",
                     ("2026-12-13T10:00:00", "trialbox"))
    monkeypatch.setattr("resource_explorer.run_queue.consumes_kind_here", lambda kind: True)
    headers = {"Authorization": "Bearer " + create_access_token(user_id="s8g-tester", egeria_token=TOKEN)}
    return registry, TestClient(app), headers


def _lead(registry, outcome: str) -> None:
    registry.record_reachability_check("trialbox", probed_at="2026-12-13T09:30:00+00:00", outcome=outcome,
                                       error_detail=json.dumps({"path": "/x/tree"}))


def _card(registry, monkeypatch):
    from resource_explorer import start_summary as ss

    monkeypatch.setattr(ss, "_published", lambda *a, **k: True)
    return ss.card(registry, "filesystem", "trialbox")


# ── B1: a missing walk is a prerequisite ──────────────────────────────────────────────────────────────────────────

def test_egeria_led_with_no_walk_gets_a_3_step_chain_that_starts_with_measure_beside(world, monkeypatch):
    from resource_explorer import start_summary as ss

    registry, _client, _headers = world
    _lead(registry, EGERIA_LEADS)
    b = _card(registry, monkeypatch)["button"]
    assert b["state"] == ss.MATCH and b["enabled"] is True and b["prerequisites"] is True
    assert [s["id"] for s in b["steps"]] == ["measure", "profile", "match"]
    assert b["words"] == ("Measure beside Egeria's survey (with narrative heads), then Profile data files, then Match data "
                          "classes · 3 steps")
    # the walk's cost is said before it starts, as Profile's is
    assert "Measure beside Egeria's survey (with narrative heads) reads file contents: " in b["reads"]
    assert "Profile data files reads file contents: " in b["reads"]


def test_re_led_with_no_walk_gets_a_3_step_chain_that_starts_with_walk_the_folders(world, monkeypatch):
    registry, _client, _headers = world
    _lead(registry, RE_LEADS)
    b = _card(registry, monkeypatch)["button"]
    assert [s["id"] for s in b["steps"]] == ["walk", "profile", "match"]
    assert b["words"].startswith("Walk the folders (names, sizes and times only), then Profile data files, then Match")
    assert b["words"].endswith(" · 3 steps")
    assert b["reads"].startswith("Walk the folders (names, sizes and times only) reads names, sizes and times: ")


def test_the_assessment_line_offers_the_same_3_steps(world):
    from resource_explorer.filesystem_stage_surveys import match_prerequisite, sensitive_line

    registry, _client, _headers = world
    _lead(registry, EGERIA_LEADS)
    line = sensitive_line(None, match_prerequisite(registry, "trialbox", 2))
    assert line["press"] == "with-prerequisites" and line["label"].endswith(" · 3 steps")


def test_walked_already_the_chain_stays_2_steps(world, monkeypatch):
    registry, _client, _headers = world
    _lead(registry, EGERIA_LEADS)
    registry.add_filesystem_walk_files("trialbox", "2026-12-13T11:00:00", [{"file_path": "a.csv", "folder_path": "",
                                                                             "folder_depth": 0, "size_bytes": 8,
                                                                             "hash_state": "hashing_off"}],
                                       led_by="egeria")
    assert [s["id"] for s in _card(registry, monkeypatch)["button"]["steps"]] == ["profile", "match"]


def test_where_nobody_can_walk_no_chain_is_offered_and_the_press_is_refused(world, monkeypatch):
    from resource_explorer.filesystem_stage_surveys import (
        CANNOT_WALK_WORDS,
        match_prerequisite,
        sensitive_line,
    )

    registry, client, headers = world
    _lead(registry, NOBODY)
    b = _card(registry, monkeypatch)["button"]
    assert b["enabled"] is False and "prerequisites" not in b
    assert b["why"].startswith(CANNOT_WALK_WORDS + " · neither Egeria nor Resource Explorer can read ")
    line = sensitive_line(None, match_prerequisite(registry, "trialbox", 2))
    assert "press" not in line and line["words"].startswith(CANNOT_WALK_WORDS)
    r = client.post("/api/filesystems/trialbox/with-prerequisites", headers=headers, json={"press": "match-classes"})
    assert r.status_code == 409 and "needs a walk of the folders first" in r.json()["detail"]
    assert registry.list_runs(kind=KIND) == [], "nothing queued"


def test_egeria_led_but_this_server_cannot_read_the_path_offers_no_chain(world, monkeypatch, tmp_path):
    """Reviewer finding on #1264: Measure beside walks the folder HERE, so Egeria reading it is not enough. Where this
    server cannot open the path, no 3-step chain is offered (it would fail at step 1) and the press is refused."""
    from resource_explorer.filesystem_stage_surveys import (
        CANNOT_WALK_WORDS,
        match_prerequisite,
        sensitive_line,
    )
    from resource_explorer.step_prerequisites import CannotWalkHere, walk_step_id

    registry, client, headers = world
    _lead(registry, EGERIA_LEADS)
    with registry._conn() as conn:
        conn.execute("UPDATE file_systems SET local_mount_point = ? WHERE slug = ?",
                     (str(tmp_path / "not-mounted-here"), "trialbox"))
    with pytest.raises(CannotWalkHere) as e:
        walk_step_id(registry, "trialbox")
    assert str(e.value) == ("Egeria's Folder Survey leads here, and Measure beside it walks the folder on this server, "
                            "which cannot read it: not a folder on this server")
    b = _card(registry, monkeypatch)["button"]
    assert b["enabled"] is False and "prerequisites" not in b and b["why"].startswith(CANNOT_WALK_WORDS)
    assert "Measure beside it walks the folder on this server" in b["why"]
    line = sensitive_line(None, match_prerequisite(registry, "trialbox", 2))
    assert "press" not in line and line["words"].startswith(CANNOT_WALK_WORDS)
    r = client.post("/api/filesystems/trialbox/with-prerequisites", headers=headers, json={"press": "match-classes"})
    assert r.status_code == 409 and "needs a walk of the folders first" in r.json()["detail"]
    assert registry.list_runs(kind=KIND) == [], "nothing queued"


def test_the_3_step_chain_walks_then_profiles_then_matches(world, monkeypatch):
    registry, client, headers = world
    _lead(registry, RE_LEADS)
    ran = _domain(monkeypatch, registry)
    out = client.post("/api/filesystems/trialbox/with-prerequisites", headers=headers,
                      json={"press": "match-classes"}).json()
    assert out["status"] == "started" and out["words"].endswith(" · 3 steps")
    assert registry.list_filesystem_walk_runs("trialbox") == []
    assert _execute_one(registry) is not None
    assert registry.list_filesystem_walk_runs("trialbox"), "the walk kept its per-file rows for Profile"
    assert ran == ["profile", "match"]
    row = registry.get_activity(out["activity_id"])
    assert row["status"] == "ok" and row["summary"].endswith("3 steps run"), row["summary"]


def test_profile_alone_runs_its_missing_walk_first(world):
    registry, client, headers = world
    _lead(registry, RE_LEADS)
    out = client.post("/api/filesystems/trialbox/with-prerequisites", headers=headers, json={"press": "profile"}).json()
    assert out["words"] == "Walk the folders (names, sizes and times only), then Profile data files · 2 steps"


# ── B2: "Open where it ran" opens the failed step's own stage ──────────────────────────────────────────────────────

def test_a_failed_profile_in_the_chain_links_to_analysis(world, monkeypatch):
    registry, client, headers = world
    _lead(registry, EGERIA_LEADS)
    registry.add_filesystem_walk_files("trialbox", "2026-12-13T11:00:00", [{"file_path": "a.csv", "folder_path": "",
                                                                             "folder_depth": 0, "size_bytes": 8,
                                                                             "hash_state": "hashing_off"}],
                                       led_by="egeria")
    _domain(monkeypatch, registry, profile_fails=True)
    out = client.post("/api/filesystems/trialbox/with-prerequisites", headers=headers,
                      json={"press": "match-classes"}).json()
    _execute_one(registry)
    assert json.loads(registry.get_activity(out["activity_id"])["detail"])["failed_stage"] == "analysis"
    problem = _card(registry, monkeypatch)["last_run_problem"]
    assert problem["action"]["link"]["stage"] == "analysis", problem


def test_a_failed_measure_beside_links_to_discovery(world, monkeypatch):
    registry, client, headers = world
    _lead(registry, EGERIA_LEADS)

    def refuse(*a, **k):
        raise FileNotFoundError("the mount is not here")

    monkeypatch.setattr("resource_explorer.surveyors.filesystem.walk_extensions.run_alongside_egeria", refuse)
    out = client.post("/api/filesystems/trialbox/with-prerequisites", headers=headers,
                      json={"press": "match-classes"}).json()
    _execute_one(registry)
    d = json.loads(registry.get_activity(out["activity_id"])["detail"])
    assert d["failed_stage"] == "discovery" and d["steps_run"] == 1
    problem = _card(registry, monkeypatch)["last_run_problem"]
    assert problem["action"]["link"]["stage"] == "discovery", problem


@pytest.mark.parametrize("detail, stage", [
    ({"press_id": "profile"}, "analysis"),
    ({"press_id": "match-classes"}, "analysis"),
    ({"press_id": "survey"}, "scouting"),
    ({"press_id": "survey", "content": "heads"}, "discovery"),
    ({"press_id": "survey", "content": "hashes"}, "assessment"),
    ({"press_id": "measure", "content": "hashes"}, "assessment"),
    ({"analysis_id": "fs_activity"}, "assessment"),
    ({"analysis_id": "fs_change_rates"}, "analysis"),
    ({"press_id": "profile", "chain": {"stage": "assessment", "n": 1, "m": 2}}, "assessment"),
    ({"press_id": "with-prerequisites", "failed_stage": "discovery"}, "discovery"),
    ({"press_id": "fingerprints"}, ""),
    ({}, ""),
])
def test_the_stage_of_a_run(detail, stage):
    from resource_explorer.filesystem_stage_surveys import stage_of_run

    assert stage_of_run(detail) == stage
