"""A database's result says which login it was made with when that was not the stored one, whichever way the run was started,
and also where the result belongs to another analysis than the one that was run. Every value is invented."""
from __future__ import annotations

import json

import pytest

from resource_explorer.database_logins import recorded_as
from resource_explorer.registry import DatabaseEntity, ProjectRegistry
from resource_explorer.surveyors import step_cost_observer
from resource_explorer.workflows.analysis import _made_with

PAYROLL = {"user": "payroll_reader", "scope": "saved login", "login": "Payroll", "login_id": "l1", "login_owner": "ann", "login_shared": False}
TYPED = {"user": "dana", "scope": "this run"}


@pytest.fixture
def registry(tmp_path):
    r = ProjectRegistry(db_path=str(tmp_path / "r.db"))
    r.register_database(DatabaseEntity(slug="shop", display_name="Shop", db_type="postgresql", host="h", port=5432, database_name="shop"))
    return r


def _activity(registry, operation, at, detail, status="ok"):
    with registry._conn() as conn:
        conn.execute("INSERT INTO activity_log (id, ts, intent, operation, entity_type, entity_slug, entity_name, status, summary, detail) "
                     "VALUES (?, ?, 'analysis', ?, 'database', 'shop', 'Shop', ?, '', ?)",
                     (f"{operation}{at}", at, operation, status, json.dumps(detail)))


def _one(registry, analysis_id, at, ran_as=None, status="ok"):
    _activity(registry, "analysis_run", at, {"analysis_id": analysis_id, "ran_as": ran_as}, status)


def _step_row(registry, step, at, record=None):
    """The step's own row, written by the observer as every run on Resource Explorer's engine writes it."""
    with recorded_as(record):
        with step_cost_observer.observe(step, "low", "low") as seen:
            pass
        assert step_cost_observer.record(registry, "shop", seen[0], at, entity_type="database") == step_cost_observer.RECORDED


def _says(registry, analysis_id):
    return _made_with(registry, "database", "shop", [analysis_id])


@pytest.mark.parametrize("login", [PAYROLL, TYPED])
def test_one_analysis_labels_every_result_of_its_step(registry, login):
    _one(registry, "schema_inventory", "2026-12-24T10:00:00+00:00", login)
    assert _says(registry, "schema_inventory") == login
    assert _says(registry, "row_count_snapshot") == login, "the same scan gives both"
    assert _says(registry, "db_classification") == login, "worked out from what that scan stored"
    assert _says(registry, "db_resilience") is None, "another scan"


def test_a_survey_and_a_run_coordinated_by_egeria_label_theirs(registry):
    _activity(registry, "survey", "2026-12-24T10:05:00+00:00", {"surveyed_at": "2026-12-24T10:00:00+00:00", "steps": [
        {"step": "S::a", "re_analysis_step": "postgres_schema_and_stats", "status": "ok", "ran_as": PAYROLL},
        {"step": "S::b", "re_analysis_step": "postgres_operations", "status": "error", "ran_as": PAYROLL}]})
    assert _says(registry, "schema_inventory") == PAYROLL
    assert _says(registry, "db_resilience") is None, "that step did not finish, so it left no result"
    _step_row(registry, "postgres_operations", "2026-12-24T11:00:00+00:00", PAYROLL)
    assert _says(registry, "db_resilience") == PAYROLL
    assert _says(registry, "grant_change") == PAYROLL, "the grants come from that scan"


def test_a_later_run_with_the_stored_login_takes_the_label_away_and_a_failed_one_does_not(registry):
    _one(registry, "schema_inventory", "2026-12-24T10:00:00+00:00", PAYROLL)
    _one(registry, "schema_inventory", "2026-12-24T11:00:00+00:00", None, status="error")
    assert _says(registry, "schema_inventory") == PAYROLL, "the result on screen is still the earlier one"
    _step_row(registry, "postgres_schema_and_stats", "2026-12-24T12:00:00+00:00")
    assert _says(registry, "schema_inventory") is None


def test_only_databases_have_logins(registry):
    assert _made_with(registry, "repo", "shop", ["security_scan"]) is None


def test_every_step_that_reads_stored_results_is_mapped_to_a_scan():
    """A step that takes no login and is not mapped would leave its results without a label."""
    import inspect

    from resource_explorer.surveyors.database import survey_definition_adapter as adapter

    takes_no_login = {key for key, run in adapter._ADAPTER.re_analysis_steps.items()
                      if not {"db_user", "db_pwd"} & set(inspect.signature(run).parameters)}
    assert takes_no_login == set(adapter.STEPS_THAT_READ_STORED_RESULTS)


def test_the_logins_are_read_once_for_all_the_boards(registry, monkeypatch):
    from resource_explorer.workflows import analysis

    _one(registry, "schema_inventory", "2026-12-24T10:00:00+00:00", PAYROLL)
    asked = []
    real = registry.last_step_logins
    monkeypatch.setattr(registry, "last_step_logins", lambda *a: asked.append(a) or real(*a))
    monkeypatch.setattr(analysis, "_results_have_data", lambda _r: True)
    boards = analysis.build_survey_results(registry, "database", "shop")["dashboards"]
    assert len(boards) > 3 and len(asked) == 1
    assert next(b for b in boards if b["id"] == "schema_inventory")["made_with"] == PAYROLL
