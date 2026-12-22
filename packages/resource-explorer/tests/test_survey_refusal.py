"""Surveys Resource Explorer does not run: several links with guards into one step (`survey_refusal`). Refused before any
step, before the choice of runner, in the same words from a press, the queue, a schedule and the command line, and
recorded as not run: not failed, not measured, not the survey's last run. Fakes only for Egeria."""
import json
from unittest.mock import MagicMock, patch

import pytest

from resource_explorer import run_queue, scheduler
from resource_explorer.registry import Project, ProjectRegistry
from resource_explorer.surveyors import survey_definition_executor as sde
from resource_explorer.surveyors.survey_definition_docs import documented_definitions
from resource_explorer.surveyors.survey_definition_reader import StepLink, SurveyDefinition, SurveyStep
from resource_explorer.surveyors.survey_refusal import refusal_words
from resource_explorer.workflows import survey_definition as wf

REF = "GovActionProcess::Joined"


def _step(k):
    return SurveyStep(guid=k, display_name=f"Step {k}", qualified_name=f"Step::{k}",
                      executes_at="resource-explorer", re_analysis_step=f"{k}_step")


def _survey(*links):
    return SurveyDefinition(process_guid="p", display_name="Joined", qualified_name=REF, supported_technology_type="Join Tech",
                            steps=[_step(k) for k in "abc"],
                            links=[StepLink(a, b, guard=g, mandatory_guard=m) for a, b, g, m in links])


REFUSED = {
    "two named guards from two steps": [("a", "c", "ok", False), ("b", "c", "done", False)],
    "one Any beside one named": [("a", "c", "Any", False), ("b", "c", "done", False)],
    "no guard beside one named": [("a", "c", "", False), ("b", "c", "done", False)],
    "two guards from the same step": [("a", "b", "ok", False), ("a", "b", "partial", False)],
    "a mandatory link among several": [("a", "c", "Any", True), ("b", "c", "Any", False)],
}
RUNS = {
    "a chain of Any": [("a", "b", "Any", False), ("b", "c", "Any", False)],
    "one named guard": [("a", "b", "ok", False), ("b", "c", "Any", False)],
    "one mandatory guard": [("a", "b", "ok", True), ("b", "c", "Any", True)],
    "a branch": [("a", "b", "ok", False), ("a", "c", "bad", False)],
    "several Any": [("a", "c", "Any", False), ("b", "c", "", False)],
    "the same link read twice": [("a", "b", "ok", False), ("a", "b", "ok", False)],
    "no links": [],
}


@pytest.mark.parametrize("links", REFUSED.values(), ids=REFUSED)
def test_refused_naming_the_step_and_every_guard(links):
    words = refusal_words(_survey(*links))
    assert words.startswith("Not run: ") and words.endswith("No step was started.")
    assert f"“Step {links[0][1]}”" in words
    for prev, _, guard, mandatory in links:
        assert f"after “Step {prev}”, guard “{guard or 'Any'}”{', mandatory' if mandatory else ''}" in words


@pytest.mark.parametrize("links", RUNS.values(), ids=RUNS)
def test_not_refused(links):
    assert refusal_words(_survey(*links)) == ""


def test_every_committed_definition_still_runs():
    docs = documented_definitions()
    assert len(docs) > 5
    for group, doc in docs.items():
        survey = SurveyDefinition(process_guid="p", display_name=group, qualified_name=group, supported_technology_type=None,
                                  steps=[_step(k) for k in doc.steps],
                                  links=[StepLink(a, b, guard=g) for a, b, g in doc.links])
        assert refusal_words(survey) == "", group


def test_the_process_egeria_runs_with_a_mandatory_guard_is_not_refused():
    from resource_explorer.mixed_process import MIXED_PROCESSES, SURVEY_COMPLETED

    assert MIXED_PROCESSES
    assert refusal_words(_survey(("a", "b", SURVEY_COMPLETED, True))) == ""


@pytest.fixture
def joined():
    """The refused survey behind a fake Egeria reader, with a real executor and step runners that record a call."""
    runner = MagicMock(return_value={"ok": True})
    sde.register_adapter(sde.ResourceTypeAdapter(
        entity_type="repo_joined", technology_type="Join Tech", re_analysis_steps={f"{k}_step": runner for k in "abc"},
        get_entity=lambda registry, slug: object(), publish=MagicMock(return_value="g")))
    reader = MagicMock()
    reader.fetch.return_value = _survey(*REFUSED["one Any beside one named"])
    reader.find_candidate_process_guids.return_value = [{"guid": "p", "qualified_name": REF, "display_name": "Joined"}]
    return runner, reader


@pytest.mark.parametrize("engine", [None, "resource-explorer", "prefect"])
def test_no_step_and_no_runner_is_started_whichever_engine_is_chosen(joined, engine):
    runner, reader = joined
    registry = MagicMock()
    registry.get_survey_definition_guid.return_value = None
    with patch.object(sde.SurveyDefinitionExecutor, "_execute") as body, \
         pytest.raises(sde.SurveyDefinitionNotRun, match="No step was started") as exc:
        sde.SurveyDefinitionExecutor(registry, reader=reader).run("repo_joined", "x", engine_override=engine)
    body.assert_not_called()
    runner.assert_not_called()
    assert "Egeria can run it" not in str(exc.value), "not offered where the page does not offer it"


@pytest.mark.parametrize("control, offered", [({"available": True}, True), ({"available": False}, False), (None, False)])
def test_egerias_own_run_is_offered_only_where_it_is_available(joined, control, offered):
    _, reader = joined
    registry = MagicMock()
    registry.get_survey_definition_guid.return_value = None
    with patch("resource_explorer.native_survey_run.coordinate_control", return_value=control), \
         pytest.raises(sde.SurveyDefinitionNotRun) as exc:
        sde.SurveyDefinitionExecutor(registry, reader=reader).run("repo_joined", "x")
    assert ("Egeria can run it" in str(exc.value)) is offered


WORDS = refusal_words(_survey(*REFUSED["one Any beside one named"]))


@pytest.fixture
def registry(tmp_path):
    reg = ProjectRegistry(db_path=str(tmp_path / "r.db"))
    reg.add(Project(slug="myproj", display_name="My Project", github_url="https://github.com/test/myproj", description=""))
    return reg


def _log(registry, status="running", detail=None):
    from resource_explorer.activity_logger import log_survey

    return log_survey(registry, entity_type="repo", entity_slug="myproj", entity_name="myproj", entity_location="",
                      intent="assessment", status=status, summary="s", detail=json.dumps(detail or {"survey_definition_ref": REF}))


def _press(registry, monkeypatch):
    activity = _log(registry)
    target = {"entity_type": "repo", "slug": "myproj", "params": {"survey_definition_ref": REF}}
    with patch("resource_explorer.registry.ProjectRegistry", return_value=registry), \
         patch.object(wf, "run_definition", side_effect=sde.SurveyDefinitionNotRun(WORDS)):
        return activity, run_queue._handle_survey_definition_run(target, activity)


def test_a_queued_run_is_recorded_as_not_run_and_not_as_a_failure(registry, monkeypatch):
    activity, outcome = _press(registry, monkeypatch)
    assert (outcome.state, outcome.error) == ("cancelled", WORDS)
    (row,) = registry.list_activity(entity_slug="myproj")
    assert row["id"] == activity and row["status"] == "cancelled" and row["summary"] == WORDS
    detail = json.loads(row["detail"]) if isinstance(row["detail"], str) else row["detail"]
    assert detail["not_run"] == WORDS and detail["errors"] == [] and "steps" not in detail


def test_the_last_real_run_stays_the_last_run(registry, monkeypatch):
    from resource_explorer.workflows.analysis import _latest_survey_record

    real = _log(registry, "ok", {"survey_definition_ref": REF, "steps": [{"re_analysis_step": "a_step", "status": "ok"}]})
    _press(registry, monkeypatch)
    last = registry.get_survey_definition_last_activity("repo", "myproj")[REF]
    assert last["last_run_activity_id"] == real and last["last_run_status"] == "ok"
    assert last["last_not_run"]["words"] == WORDS
    assert [r["activity_id"] for r in registry.list_survey_definition_runs("repo", "myproj")] == [real]
    assert _latest_survey_record(registry, "repo", "myproj")["steps"] == {"a_step"}
    _log(registry, "ok")
    assert "last_not_run" in last and "last_not_run" not in registry.get_survey_definition_last_activity("repo", "myproj")[REF]


def test_a_refused_survey_is_not_counted_as_a_past_survey(registry, monkeypatch):
    from resource_explorer.tier_resolution import tier_of_activity_row

    _press(registry, monkeypatch)
    assert registry.get_analysis_last_run("repo", "myproj") == {}, "analyses that never ran still say so"
    assert tier_of_activity_row("survey", {"not_run": WORDS}).state == "not-a-run"
    _log(registry, "ok")
    assert registry.get_analysis_last_run("repo", "myproj")["__unattributed_surveys__"]["count"] == 1


def test_a_refusal_neither_dates_the_home_card_nor_hides_the_failure_before_it(registry, monkeypatch):
    from resource_explorer.start_summary import _activity

    _press(registry, monkeypatch)
    assert _activity(registry, "repo", "myproj")["last_activity_at"] is None
    failed = _log(registry, "error", {"error": "the disk was full"})
    before = _activity(registry, "repo", "myproj")
    assert "the disk was full" in before["last_run_failed"]
    for _ in range(12):
        _press(registry, monkeypatch)
    assert _activity(registry, "repo", "myproj") == before and failed


def test_a_schedule_says_the_same_words_and_is_not_an_error(registry):
    registry.save_schedule("repo", "myproj", REF, "daily", True, target_kind="survey")
    with registry._conn() as conn:
        conn.execute("UPDATE resource_schedules SET next_run = '2020-01-01T00:00:00+00:00'")
    with patch("resource_explorer.registry.ProjectRegistry", return_value=registry), \
         patch.object(sde, "run_survey_definition", side_effect=sde.SurveyDefinitionNotRun(WORDS)):
        scheduler._run_due()
    (row,) = registry.list_activity(entity_slug="myproj")
    assert row["status"] == "cancelled" and WORDS in row["summary"] and "completed" not in row["summary"]
    (sched,) = registry.get_schedules("repo", "myproj")
    assert sched["last_run_status"] == "cancelled"
    assert registry.get_survey_definition_last_activity("repo", "myproj")[REF]["last_not_run"]["words"] == WORDS


@pytest.mark.parametrize("call", [
    lambda reg: scheduler._run_repo_survey_definition(reg.get("myproj"), REF, reg),
    lambda reg: scheduler._run_survey_definition(MagicMock(slug="d", db_user="", db_password=""), REF, reg),
    lambda reg: scheduler._run_scheduled_survey("repo", "myproj", REF, reg)])
def test_every_scheduled_path_lets_the_refusal_through(registry, call):
    with patch.object(sde, "run_survey_definition", side_effect=sde.SurveyDefinitionNotRun(WORDS)), \
         pytest.raises(sde.SurveyDefinitionNotRun):
        call(registry)


def test_run_now_on_a_schedule_answers_409_with_the_words(registry, monkeypatch):
    from fastapi import HTTPException

    from resource_explorer.web.routes import curate, schedules

    registry.save_schedule("repo", "myproj", REF, "daily", True, target_kind="survey")
    monkeypatch.setattr(schedules, "ProjectRegistry", lambda: registry)
    monkeypatch.setattr(curate, "require_resource_write", lambda *a, **k: None)
    monkeypatch.setattr(scheduler, "_execute", MagicMock(side_effect=sde.SurveyDefinitionNotRun(WORDS)))
    with pytest.raises(HTTPException) as exc:
        schedules.run_schedule_now("repo", "myproj", REF)
    assert (exc.value.status_code, exc.value.detail) == (409, WORDS)


def test_a_scouting_scan_does_not_run_the_steps_itself_after_a_refusal(registry):
    from resource_explorer.workflows import scouting

    with patch.object(sde, "run_survey_definition", side_effect=sde.SurveyDefinitionNotRun(WORDS)), \
         patch("resource_explorer.surveyors.survey_orchestrator.SurveyOrchestrator") as orchestrator:
        out = scouting.run_scouting_scan("myproj", registry)
    orchestrator.assert_not_called()
    assert out.status == "error" and out.error == WORDS
