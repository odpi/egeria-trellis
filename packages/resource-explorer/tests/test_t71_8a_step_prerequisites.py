"""T71-8a: a press whose input is missing runs the missing step first, in the same queued run (SYNTHETIC data only).

The owner's gate walk (2026-12-13): a file system walked with no data-file profiles was offered "Match data classes" on
Start, the press was refused ("No data-file profiles to match yet"), and the card went on offering Match. Pinned here:
  * the prerequisite table: Match data classes reads Profile data files' output, and nothing else is listed;
  * Start's button on that shape names both steps, carries both, and says what Profile reads before it starts;
  * the press runs Profile then Match as ONE queued run, ending matched; a Profile that does not finish stops the run
    before Match, and the run names the step that did not finish and the one not run;
  * the Assessment line offers the same combined press, never a Match the server would refuse;
  * a card whose newest run failed counts in Needs you, and never says "Nothing needs you".
"""
from __future__ import annotations

import json

import pytest

pytestmark = pytest.mark.usefixtures("signed_in_caller")

TOKEN = "tok-test-caller"
KIND = "filesystem_press_run"


@pytest.fixture
def world(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from resource_explorer.auth import create_access_token
    from resource_explorer.registry import FileSystemEntity, ProjectRegistry
    from resource_explorer.web.app import app
    from tests.zone_fakes import open_access

    registry = ProjectRegistry(db_path=str(tmp_path / "prereq.db"))
    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **k: setattr(self, "__dict__", registry.__dict__) or None)
    open_access(monkeypatch, caller_if_none="prereq-tester")
    root = tmp_path / "tree"
    root.mkdir()
    (root / "a.csv").write_text("a,b\n1,2\n")
    registry.register_filesystem(FileSystemEntity(slug="brainbox", display_name="BrainBox", local_mount_point=str(root),
                                                  canonical_mount_point="/x/tree", registered_at="2026-12-01T09:00:00"))
    with registry._conn() as conn:          # walked by RE: counts and when, as the walk's own UPDATE leaves them
        conn.execute("UPDATE file_systems SET file_count = 1, data_file_count = 1, last_surveyed_at = ? WHERE slug = ?",
                     ("2026-12-13T10:00:00", "brainbox"))
    # ...and the walk's per-file rows, which Profile reads (S8g B1: without them the walk is a prerequisite too)
    registry.add_filesystem_walk_files("brainbox", "2026-12-13T10:00:00", [{"file_path": "a.csv", "folder_path": "",
                                                                             "folder_depth": 0, "size_bytes": 8,
                                                                             "hash_state": "hashing_off"}])
    monkeypatch.setattr("resource_explorer.run_queue.consumes_kind_here", lambda kind: True)
    headers = {"Authorization": "Bearer " + create_access_token(user_id="prereq-tester", egeria_token=TOKEN)}
    return registry, TestClient(app), headers


def _domain(monkeypatch, registry, *, profile_fails=False):
    """Profile and Match, as their presses' domain work: Profile stores one run's rows (or refuses), Match records a run."""
    from resource_explorer.surveyors.filesystem import file_class_match
    from resource_explorer.surveyors.filesystem import file_profiles as fp

    ran = []

    def profile(fs, reg, port_factory=None):
        ran.append("profile")
        if profile_fails:
            raise fp.NothingToProfile("the walk found no data files this Resource Explorer can read")
        monkeypatch.setattr(reg, "list_filesystem_file_column_runs", lambda slug: ["p1"])
        return {"run_id": "p1", "data_files": 1}

    def match(fs, reg):
        ran.append("match")
        if not reg.list_filesystem_file_column_runs(fs.slug):
            raise file_class_match.NothingToMatch("No data-file profiles to match yet. Profile the data files first.")
        return {"columns": 2, "established": 1}

    monkeypatch.setattr(fp, "run_file_profiles", profile)
    monkeypatch.setattr(fp, "profiles_view", lambda reg, slug: {"run": {"words": "1 file profiled"}})
    monkeypatch.setattr(file_class_match, "run_file_class_match", match)
    monkeypatch.setattr(file_class_match, "view", lambda reg, slug: {"run": {"words": "2 columns examined"}})
    return ran


def _detail(row):
    d = row.get("detail")
    return json.loads(d) if isinstance(d, str) else (d or {})


def _execute_one(registry):
    from resource_explorer import run_queue

    return run_queue.claim_and_execute_once(registry)


def test_the_prerequisite_table():
    from resource_explorer import step_prerequisites as sp

    assert sp.PREREQUISITES == {"match-classes": ("profile",), "profile": ("walk",),
                                "layout-compare": ("egeria-survey",), "duplicates": ("hashes",)}
    assert sp.READS_CONTENT == {"profile"}

    class Reg:
        def __init__(self, runs):
            self.runs = runs

        def list_filesystem_file_column_runs(self, slug):
            return self.runs

        def list_filesystem_walk_runs(self, slug):
            return [{"run_id": "w1"}]

    assert sp.missing(Reg([]), "x", "match-classes") == ["profile"]
    assert sp.missing(Reg(["p1"]), "x", "match-classes") == []
    assert sp.missing(Reg([]), "x", "profile") == [], "walked: Profile needs nothing first"
    assert sp.missing(Reg([]), "x", "check") == [], "a press with no entry has no prerequisite"

    class Unwalked(Reg):
        def list_filesystem_walk_runs(self, slug):
            return []

    assert sp.missing(Unwalked([]), "x", "match-classes") == ["walk", "profile"], "deepest first"
    assert sp.missing(Unwalked(["p1"]), "x", "match-classes") == [], "profiled: the walk under it is not needed"
    steps = sp.chain_steps(Reg([]), "x", "match-classes")
    assert [s["press"] for s in steps] == ["profile", "match-classes"]
    assert sp.words(steps) == "Profile data files, then Match data classes · 2 steps"


def test_start_on_a_walked_file_system_with_no_profiles_names_both_steps(world, monkeypatch):
    from resource_explorer import start_summary as ss

    registry, _client, _headers = world
    monkeypatch.setattr(ss, "_published", lambda *a, **k: True)
    b = ss.card(registry, "filesystem", "brainbox")["button"]
    assert b["state"] == ss.MATCH and b["enabled"] is True and b["prerequisites"] is True
    assert b["words"] == "Profile data files, then Match data classes · 2 steps"
    assert [s["press"] for s in b["steps"]] == ["profile", "match-classes"]
    assert b["reads"].startswith("Profile data files reads file contents: reads at most "), "said before it starts"


def test_the_press_runs_profile_then_match_as_one_run_and_ends_matched(world, monkeypatch):
    registry, client, headers = world
    ran = _domain(monkeypatch, registry)
    out = client.post("/api/filesystems/brainbox/with-prerequisites", headers=headers, json={"press": "match-classes"}).json()
    assert out["status"] == "started" and out["words"] == "Profile data files, then Match data classes · 2 steps"
    target = json.loads(registry.list_runs(kind=KIND)[0]["target"])
    assert target["press"] == "with-prerequisites" and target["stop_on_fail"] is True and target.get("held_by")
    assert TOKEN not in json.dumps(target)
    assert _execute_one(registry) is not None
    assert ran == ["profile", "match"]
    row = registry.get_activity(out["activity_id"])
    assert row["status"] == "ok" and row["summary"].startswith("Profile data files, then Match data classes · by ")
    assert row["summary"].endswith("2 steps run")


def test_a_profile_that_does_not_finish_stops_the_run_before_match(world, monkeypatch):
    registry, client, headers = world
    ran = _domain(monkeypatch, registry, profile_fails=True)
    out = client.post("/api/filesystems/brainbox/with-prerequisites", headers=headers, json={"press": "match-classes"}).json()
    _execute_one(registry)
    assert ran == ["profile"], "Match is not run: it would only be refused"
    d = _detail(registry.get_activity(out["activity_id"]))
    assert d["steps_run"] == 1 and len(d["failed"]) == 2
    assert d["failed"][0].startswith("Profile data files: ")
    assert d["failed"][1] == "Match data classes: not run, because Profile data files did not finish"
    assert registry.get_activity(out["activity_id"])["summary"].split(" · ")[2] == "1 step run"
    assert " · 1 did not finish" in registry.get_activity(out["activity_id"])["summary"]


def test_an_unknown_press_is_refused_and_nothing_is_queued(world):
    registry, client, headers = world
    r = client.post("/api/filesystems/brainbox/with-prerequisites", headers=headers, json={"press": "survey"})
    assert r.status_code == 422 and registry.list_runs(kind=KIND) == []


def test_the_assessment_line_offers_the_combined_press(world):
    from resource_explorer.filesystem_stage_surveys import match_prerequisite, sensitive_line

    registry, _client, _headers = world
    line = sensitive_line(None, match_prerequisite(registry, "brainbox", 1))
    assert line["press"] == "with-prerequisites" and line["for"] == "match-classes"
    assert line["label"] == "Profile data files, then Match data classes · 2 steps"
    assert line["words"] == "needs Profile data files, then Match data classes · 2 steps (Analysis)"
    assert sensitive_line(None, None)["press"] == "match-classes", "profiled: Match alone, as before"


def test_a_card_whose_newest_run_failed_counts_in_needs_you(world, monkeypatch):
    from resource_explorer import start_summary as ss
    from resource_explorer.activity_logger import log_survey

    registry, _client, _headers = world
    monkeypatch.setattr(ss, "_published", lambda *a, **k: True)
    log_survey(registry, entity_type="filesystem", entity_slug="brainbox", entity_name="BrainBox", entity_location="",
               intent="analysis", status="error", summary="Match data classes · by prereq-tester · refused · No data-file profiles")
    c = ss.card(registry, "filesystem", "brainbox")
    assert c["last_run_failed"]
    assert c["needs_attention"] is True
    # T71-8b (review of #1242): counted, but not one of the three needs lines; its own line says it (last_run_problem)
    assert not any("did not finish" in n["words"] for n in c["needs_you"])
    assert c["last_run_problem"]["line"]
