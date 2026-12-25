"""The analyses list of a file system says what each analysis FOUND, as the stage survey's step list does, and its survey
definitions know which analyses they run and that their steps ran. Runs on a temp SQLite registry: no Egeria."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from resource_explorer.registry import FileSystemEntity, ProjectRegistry
from resource_explorer.surveyors.filesystem import walk_derived
from resource_explorer.workflows import stage_page as sp

RUN = "2026-12-14T15:23:18+00:00"


@pytest.fixture
def reg(tmp_path):
    r = ProjectRegistry(db_path=str(tmp_path / "t.db"))
    r.register_filesystem(FileSystemEntity(slug="share", display_name="Share", local_mount_point=str(tmp_path)))
    return r


def _derived(monkeypatch, **states):
    monkeypatch.setattr(walk_derived, "derived_view", lambda reg, slug: {"steps": [
        {"analysis_id": aid, "run": RUN if sts is not None else "", "results": [{"state": s} for s in sts or []]}
        for aid, sts in states.items()]})


def test_a_step_that_ran_and_could_not_tell_is_not_an_answer(reg, monkeypatch):
    _derived(monkeypatch, a=["not_established"], b=["not_established", "nothing_found"], c=["nothing_found", "measured"], d=None)
    got = sp.filesystem_results(reg, "share", [])
    assert {k: v["state"] for k, v in got.items()} == {"a": "cannot", "b": "none", "c": "found"}
    assert got["a"]["at"] == RUN


def test_a_stored_reach_check_is_a_result_with_its_date(reg, monkeypatch):
    from resource_explorer.facts import FactLayer

    _derived(monkeypatch)
    real = FactLayer.fact
    monkeypatch.setattr(FactLayer, "fact", lambda self, slug, aid, *a: SimpleNamespace(
        state="measured", last_run_at="", value={"state": "re_only", "checked_at": RUN})
        if aid == "resource_reachability" else real(self, slug, aid, *a))
    idx = sp.build_analyses_index(reg, "share", entity_type="filesystem")
    rows = {r["analysis_id"]: r for r in idx["analyses"]}
    reach = rows["resource_reachability"]
    assert (reach["result_state"], reach["last_run_at"], reach["last_run_via"]) == ("found", RUN, "")
    assert idx["counts"]["never_run"] == len(rows) - 1, "everything else has not run, and is counted so"
    assert rows["filesystem_inventory"]["result_state"] == ""


def test_a_read_that_fails_leaves_the_list_standing_and_says_so(reg, monkeypatch):
    def broken(*a):
        raise RuntimeError("no")
    monkeypatch.setattr(walk_derived, "derived_view", broken)
    rows = sp.build_analyses_index(reg, "share", entity_type="filesystem")["analyses"]
    assert rows and {r["result_state"] for r in rows} == {"failed"}


def test_one_analysis_that_cannot_be_read_does_not_hide_the_others(reg, monkeypatch):
    from resource_explorer.facts import FactLayer

    _derived(monkeypatch, a=["measured"])

    def broken(self, slug, aid, *a):
        raise RuntimeError("no")
    monkeypatch.setattr(FactLayer, "fact", broken)
    got = sp.filesystem_results(reg, "share", ["a", "b"])
    assert (got["a"]["state"], got["b"]["state"]) == ("found", "failed")


def test_a_file_systems_survey_definitions_name_the_analyses_they_run():
    from resource_explorer.surveyors.analysis_catalog_reader import get_analyses
    from resource_explorer.surveyors.survey_definition_executor import get_adapter

    steps = sp.source_steps_of(get_adapter("filesystem"), "filesystem")
    entries = get_analyses("filesystem", include_egeria_live=False)
    defs = sp.documented_definition_steps("filesystem")
    assert len(defs) == 2
    for d in defs:
        runs = sp.analyses_run_by_definition(d, entries, steps)
        assert "filesystem_inventory" in runs["own"] + runs["also"], d["name"]


def test_the_definition_says_its_steps_ran_on_their_own(reg, monkeypatch):
    from fastapi.testclient import TestClient

    from tests.zone_fakes import open_access

    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None: setattr(self, "__dict__", reg.__dict__) or None)
    open_access(monkeypatch, caller_if_none="route-tester")
    reader = "resource_explorer.surveyors.survey_definition_reader.SurveyDefinitionReader."
    qn = "GovActionProcess::T"
    step = lambda k: SimpleNamespace(qualified_name=k, display_name=k, description="", executes_at="resource-explorer", re_analysis_step=k)  # noqa: E731
    monkeypatch.setattr(reader + "find_unscoped_process_guids", lambda self, *a, **k: [])
    monkeypatch.setattr(reader + "find_candidate_process_guids_by_questions", lambda self, *a, **k: [])
    monkeypatch.setattr(reader + "find_candidate_process_guids", lambda self, *a, **k: [
        {"qualified_name": qn, "display_name": "T", "guid": "g"}])
    monkeypatch.setattr(reader + "fetch", lambda self, guid: SimpleNamespace(
        steps=[step("file_profiles"), step("narrative_docs")], description="d", survey_kind="analysis", perspectives=[]))
    from resource_explorer.web.app import app

    def card():
        got = TestClient(app).get("/api/survey-definitions/filesystem/share/candidates")
        assert got.status_code == 200, got.text
        return got.json()["candidates"][0]

    assert "steps_run" not in card()
    reg.record_step_run("share", "file_profiles", RUN, entity_type="filesystem")
    got = card()
    assert got["steps_run"] == {"ran": 1, "of": 2, "newest": RUN}
    assert not got["last_run_at"]


def test_the_list_offers_no_run_the_stage_survey_says_is_no_use(reg, monkeypatch):
    from resource_explorer import filesystem_stage_surveys as fss
    from resource_explorer import walk_mount

    monkeypatch.setattr(fss, "_checked_the_mount", lambda r, s: True)
    monkeypatch.setattr(walk_mount, "faked", lambda r, s: "SMB")
    rows = {r["analysis_id"]: r["own_press"] for r in sp.build_analyses_index(reg, "share", "filesystem")["analyses"]}
    assert rows["fs_permissions"]["no_run"] == walk_mount.SAME_AGAIN
    assert rows["fs_duplicates"]["stage"] == "assessment" and "no_run" not in rows["fs_duplicates"]
    assert fss.own_press(reg, "share", "not_an_analysis") == {}
