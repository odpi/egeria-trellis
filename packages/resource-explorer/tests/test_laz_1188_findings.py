"""Five Resource Explorer findings from a live run of the file-system stage surveys (2026-12-07). The sixth, Attach
adopting a FileFolder found by pathName, is tests/test_attach_reuses_folder_by_path.py.

- the "last survey" tile counts Egeria's Folder Survey once its report is read back (it said "not yet run");
- Discovery's "already known to the catalog" line counts that report too (it said "none read back yet");
- a stage survey's Check step and Egeria-led Survey step name their place: "(Scouting survey, step N of M)";
- the Folder Survey's completion entry names the report it read back (it said "report  read back");
- (the profiles wait's date and age are the render harness's: fs-survey wait test).

Synthetic file systems and a scripted Egeria port only.
"""
from __future__ import annotations

import json

import pytest

from resource_explorer import native_survey_run as nsr
from resource_explorer.registry import ProjectRegistry
from tests.test_files2_reach_fork_folder_survey import _ann, _fs, _Port, _row

SCOUTING_1 = {"stage": "scouting", "n": 1, "m": 2}
SCOUTING_2 = {"stage": "scouting", "n": 2, "m": 2}


@pytest.fixture
def registry(tmp_path):
    return ProjectRegistry(db_path=str(tmp_path / "laz1188.db"))


@pytest.fixture
def api(registry, monkeypatch):
    from fastapi.testclient import TestClient

    from resource_explorer.auth import create_access_token
    from resource_explorer.web.app import app
    from tests.zone_fakes import open_access

    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **k: setattr(self, "__dict__", registry.__dict__) or None)
    open_access(monkeypatch, caller_if_none="laz-tester")
    headers = {"Authorization": "Bearer " + create_access_token(user_id="laz-tester", egeria_token="tok")}
    return TestClient(app), headers


def _complete_a_folder_survey(registry, tmp_path, *, report="report-9", registered=False):
    """An Egeria-led Folder Survey submitted, completed and read back, the way the card's read-back does it."""
    if not registered:
        _fs(registry, tmp_path)
    _row(registry, "expected_reachable", prefix="/deployments/data-lake")
    port = _Port()
    nsr.submit_native_survey(registry, port, "filesystem", "lake", nsr.FOLDER_SURVEY_QN,
                             technology_type="File System Directory", submitted_by="dan")
    port.status = ("COMPLETED", "done")
    port.reports["ea-folder-9"] = report
    port.originators[report] = "ea-folder-9"
    port.annotations[report] = [_ann(1, "Capture File Counts", resource_properties={"Number of files": "3"})]
    run = registry.list_native_survey_runs("filesystem", "lake", nsr.FOLDER_SURVEY_QN)[0]
    nsr.refresh_run(registry, port, run, entity_type="filesystem", slug="lake")
    return registry.list_native_survey_runs("filesystem", "lake", nsr.FOLDER_SURVEY_QN)[0]


def _entries(registry, slug="lake"):
    return registry.list_activity(entity_slug=slug, limit=50)


# ── the completion entry names its report ─────────────────────────────────────────────────────────────────────────

def test_the_folder_survey_completion_entry_names_the_report_it_read_back(registry, tmp_path):
    _complete_a_folder_survey(registry, tmp_path, report="ee316a3e-d6f5-463d-9151-0fe219ebd8cb")
    done = [e for e in _entries(registry) if e["summary"].startswith("Egeria's Folder Survey")]
    assert len(done) == 1, [e["summary"] for e in _entries(registry)]
    assert "complete · report ee316a3e read back" in done[0]["summary"]
    assert "  " not in done[0]["summary"]


def test_with_no_report_guid_anywhere_the_words_have_one_space(registry, tmp_path, monkeypatch):
    run = _complete_a_folder_survey(registry, tmp_path)
    monkeypatch.setattr(nsr, "_stored_report_guid", lambda *a, **k: "")
    nsr._log_folder_survey_settled(registry, "lake", {**run, "survey_report_guid": ""},
                                   {"state": nsr.COMPLETE, "engine_action_guid": "ea-folder-9"})
    newest = next(e for e in _entries(registry) if e["summary"].startswith("Egeria's Folder Survey"))
    assert "complete · report read back" in newest["summary"] and "  " not in newest["summary"]


# ── Discovery's "already known" line ─────────────────────────────────────────────────────────────────────────────

def test_the_known_line_counts_a_folder_survey_report_read_back(registry, tmp_path):
    from resource_explorer import filesystem_stage_surveys as stage

    _fs(registry, tmp_path)
    assert "Egeria's own surveys: none read back yet" in stage.known_lines(registry, "lake")
    _complete_a_folder_survey(registry, tmp_path, registered=True)
    lines = stage.known_lines(registry, "lake")
    assert "Egeria's own surveys: 1 report read back" in lines, lines
    assert stage.egeria_reports_read_back(registry, "lake") == {"report-9"}


def test_a_submitted_folder_survey_with_no_report_yet_is_not_counted(registry, tmp_path):
    from resource_explorer import filesystem_stage_surveys as stage

    _fs(registry, tmp_path)
    _row(registry, "expected_reachable", prefix="/deployments/data-lake")
    nsr.submit_native_survey(registry, _Port(), "filesystem", "lake", nsr.FOLDER_SURVEY_QN,
                             technology_type="File System Directory", submitted_by="dan")
    assert "Egeria's own surveys: none read back yet" in stage.known_lines(registry, "lake")


# ── the "last survey" tile ─────────────────────────────────────────────────────────────────────────────────────────

def test_the_tile_gets_egerias_folder_survey_once_its_report_is_read_back(registry, tmp_path):
    from resource_explorer.web.routes.survey_definitions import folder_surveys_for_tile

    _fs(registry, tmp_path)
    assert folder_surveys_for_tile(registry, "lake") == {}
    run = _complete_a_folder_survey(registry, tmp_path, registered=True)
    got = folder_surveys_for_tile(registry, "lake")
    assert "re_walk" not in got
    assert got["egeria_folder_survey"]["kind"] == "egeria_folder_survey"
    assert got["egeria_folder_survey"]["report_guid"] == "report-9"
    assert got["egeria_folder_survey"]["at"] == (run.get("survey_report_at") or run.get("surveyed_at"))


# ── a stage survey's Check and Egeria-led Survey steps name their place ─────────────────────────────────────────────

@pytest.mark.usefixtures("signed_in_caller")
def test_check_again_as_a_step_names_its_place_and_carries_the_chain(api, registry, tmp_path):
    client, headers = api
    _fs(registry, tmp_path)
    r = client.post("/api/filesystems/lake/reach", headers=headers, json={"chain": SCOUTING_1})
    assert r.status_code == 200, r.text
    row = next(e for e in _entries(registry) if e["summary"].startswith("Check again"))
    assert row["summary"].startswith("Check again (Scouting survey, step 1 of 2) · by ")
    assert json.loads(row["detail"])["chain"] == SCOUTING_1


@pytest.mark.usefixtures("signed_in_caller")
def test_check_again_on_its_own_is_unchanged(api, registry, tmp_path):
    client, headers = api
    _fs(registry, tmp_path)
    assert client.post("/api/filesystems/lake/reach", headers=headers).status_code == 200
    row = next(e for e in _entries(registry) if e["summary"].startswith("Check again"))
    assert row["summary"].startswith("Check again · by ")
    assert "chain" not in json.loads(row["detail"] or "{}")


@pytest.mark.usefixtures("signed_in_caller")
def test_an_egeria_led_survey_step_names_its_place(api, registry, tmp_path, monkeypatch):
    from resource_explorer import file_reach
    from resource_explorer.web.routes import native_surveys

    client, headers = api
    _fs(registry, tmp_path)
    _row(registry, "egeria_verified", prefix="/deployments/data-lake")
    monkeypatch.setattr(file_reach, "ensure_checked", lambda slug, reg: file_reach.fork_for(reg, reg.get_filesystem(slug)))
    port = _Port()
    monkeypatch.setattr(native_surveys, "_port", lambda: port)
    r = client.post("/api/filesystems/lake/folder-survey", headers=headers, json={"chain": SCOUTING_2})
    assert r.status_code == 200, r.text
    assert r.json()["led_by"] == "egeria"
    row = next(e for e in _entries(registry) if e["summary"].startswith("Survey"))
    assert row["summary"].startswith("Survey (Scouting survey, step 2 of 2) · by ")
    assert "submitted to Egeria's Folder Survey" in row["summary"]
    assert json.loads(row["detail"])["chain"] == SCOUTING_2


@pytest.mark.usefixtures("signed_in_caller")
def test_a_refused_step_still_names_its_place(api, registry, tmp_path):
    client, headers = api
    _fs(registry, tmp_path)
    registry.record_reachability_check("lake", probed_at="2026-10-20T10:00:00+00:00", outcome="unknown",
                                       error_detail="timed out")
    r = client.post("/api/filesystems/lake/folder-survey", headers=headers, json={"chain": SCOUTING_2})
    assert r.status_code == 409
    row = next(e for e in _entries(registry) if e["summary"].startswith("Survey"))
    assert row["summary"].startswith("Survey (Scouting survey, step 2 of 2) · by ") and row["status"] == "error"
