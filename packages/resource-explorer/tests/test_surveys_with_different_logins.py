"""Two surveys made with different logins are never reported as a change in the database (`survey_logins`).

Each case stores what a login with wide access saw, then what one with narrow access saw a day later. Nothing in the database
changed, so every reader that compares surveys must say it cannot tell, or compare with the same login's earlier survey."""
from __future__ import annotations

import contextlib

import pytest

from resource_explorer import catalogue_scope, change_check, history_diff, quality_batch
from resource_explorer.registry import DatabaseEntity, ProjectRegistry
from resource_explorer.surveyors.database.db_change_comparator import detect_database_change
from resource_explorer.surveyors.database.quality import schema_drift
from resource_explorer.surveyors.database.quality.catalogue import load_catalogue

DAY = "2026-12-{:02d}T10:00:00+00:00".format
SLUG = "shop"
ALL = ("orders", "customers")


@pytest.fixture
def registry(tmp_path):
    r = ProjectRegistry(db_path=str(tmp_path / "r.db"))
    r.register_database(DatabaseEntity(slug=SLUG, display_name="Shop", db_type="postgresql", host="db.example.org", port=5432,
                                       database_name="shop", db_user="wide", db_password="not-a-real-one"))
    return r


def survey(registry, day: int, login: str, tables=ALL, columns=("id", "note"), grantee="reader", writes=0):
    at = DAY(day)
    cols = [{"schema_name": "sales", "table_name": t, "column_name": c, "ordinal_position": i, "data_type": "text",
             "base_type": "text", "state": "measured"} for t in tables for i, c in enumerate(columns, 1)]
    registry.record_database_survey(
        slug=SLUG, schema_count=1, table_count=len(tables), column_count=len(cols), source="local", surveyed_at=at,
        surveyed_as=login, survey_data={"schema_info": {"schemas": [{"name": "sales", "tables": [
            {"name": t, "columns": [{"name": c, "type": "text"} for c in columns]} for t in tables]}]}})
    write = lambda table, rows: registry.write_detail_rows(table, SLUG, at, source="local", rows=rows)
    write("database_tables", [{"schema_name": "sales", "table_name": t, "row_count": 5, "state": "measured"} for t in tables])
    write("database_columns", cols)
    write("database_table_activity", [{"schema_name": "sales", "table_name": t, "rows_inserted": 5 + writes, "rows_updated": 0,
                                       "rows_deleted": 0, "state": "measured"} for t in tables])
    write("database_grants", [{"schema_name": "sales", "object_name": t, "object_type": "table", "grantee": grantee,
                               "grantor": "owner", "privilege_type": "SELECT", "is_grantable": 0, "state": "measured"}
                              for t in tables])
    return at


NARROW = {"tables": ("orders",), "columns": ("id",), "grantee": "narrow"}


@pytest.mark.parametrize("analysis", ["schema_diff", "grant_change", "db_change_rates"])
def test_a_subscriber_is_not_told_of_a_change_that_is_only_another_login(registry, analysis):
    survey(registry, 1, "wide")
    survey(registry, 2, "narrow", **NARROW)
    r = detect_database_change(registry, SLUG, analysis)
    assert (r.changed, r.established) == (False, False)
    assert "made with the login narrow, and no earlier one was made with the same login" in r.summary


@pytest.mark.parametrize("analysis", ["schema_diff", "grant_change", "db_change_rates"])
def test_a_survey_with_another_login_in_between_does_not_hide_a_real_change_or_make_one(registry, analysis):
    survey(registry, 1, "wide")
    survey(registry, 2, "narrow", **NARROW)
    survey(registry, 3, "wide")
    same = detect_database_change(registry, SLUG, analysis)
    assert (same.changed, same.established) == (False, True), same.summary
    survey(registry, 4, "narrow", **NARROW)
    survey(registry, 5, "wide", columns=("id",), grantee="someone", writes=3)
    assert detect_database_change(registry, SLUG, analysis).changed is True


def test_a_login_that_was_not_recorded_is_not_taken_for_the_same_one(registry):
    survey(registry, 1, "")
    survey(registry, 2, "narrow", **NARROW)
    assert detect_database_change(registry, SLUG, "schema_diff").established is False
    survey(registry, 3, "", columns=("id",))
    r = detect_database_change(registry, SLUG, "schema_diff")
    assert r.changed is True and "2 column(s) dropped" in r.summary


@pytest.fixture
def client(registry, monkeypatch):
    from fastapi.testclient import TestClient

    from resource_explorer.web.app import app
    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry", lambda *a, **k: registry)
    monkeypatch.setenv("TRELLIS_ANONYMOUS_READ", "true")
    return TestClient(app)


def test_since_the_last_run_compares_the_same_login_or_says_it_cannot(registry, client):
    survey(registry, 1, "wide")
    survey(registry, 2, "narrow", **NARROW)
    body = client.get(f"/api/databases/{SLUG}/diff").json()
    assert body["table_diff_state"] == "not_comparable" and body["removed_tables"] == []
    assert set(body["deltas"].values()) == {None} and "the login narrow" in body["table_diff_note"]
    survey(registry, 3, "wide", tables=(*ALL, "refunds"))
    body = client.get(f"/api/databases/{SLUG}/diff").json()
    assert (body["prev_date"], body["new_tables"], body["removed_tables"]) == (DAY(1), ["sales.refunds"], [])


def test_the_chat_answer_does_not_list_what_another_login_cannot_see_as_removed(registry):
    survey(registry, 1, "wide")
    survey(registry, 2, "narrow", **NARROW)
    said = history_diff.database_changes(registry, SLUG)
    assert "Couldn't tell what changed" in said and "customers" not in said
    survey(registry, 3, "wide")
    assert "No differences" in history_diff.database_changes(registry, SLUG)


def _drift_row(registry, name, **params):
    row = {"schema_name": "sales", "table_name": "customers", "column_name": "note"}
    schema_drift.evaluate(schema_drift.Drift(registry, SLUG), row, load_catalogue()[name], {"severity": "error", **params},
                          {"error": "fail"})
    return row


def test_a_drift_check_does_not_fail_because_another_login_looked(registry):
    base = survey(registry, 1, "wide")
    survey(registry, 2, "narrow", **NARROW)
    checks = {"Schema_Drift": {}, "Match_Column_Ct": {"threshold_value": 2, "baseline_survey_at": base},
              "Match_Column_Type": {"baseline_value": "A", "baseline_survey_at": base}}
    for name, params in checks.items():
        row = _drift_row(registry, name, **params)
        assert row["status"] == "not_established" and "different" in row["reason"].lower(), row
    survey(registry, 3, "wide")
    survey(registry, 4, "narrow", **NARROW)
    for name in ("Match_Column_Ct", "Match_Column_Type"):
        row = _drift_row(registry, name, **checks[name])
        assert row["status"] == "pass" and DAY(3) in row["reason"], row


def test_skip_unchanged_is_not_decided_by_another_logins_inventory(registry, monkeypatch):
    survey(registry, 1, "wide")
    monkeypatch.setattr(quality_batch, "last_quality_run_at", lambda *a: DAY(2))
    survey(registry, 3, "narrow", **NARROW)
    v = quality_batch.inventory_change(registry, SLUG)
    assert v.unchanged is False and "cannot tell" in v.words and "dropped" not in v.words
    survey(registry, 4, "wide")
    survey(registry, 5, "narrow", **NARROW)
    assert quality_batch.inventory_change(registry, SLUG).unchanged is True


def test_the_quick_check_compares_with_the_inventory_its_own_login_made(registry, monkeypatch):
    live = [{"table_schema": "sales", "table_name": t, "column_name": c, "data_type": "text"} for t in ALL for c in ("id", "note")]

    class Conn:
        def execute_query(self, *a):
            return live

    monkeypatch.setattr("resource_explorer.surveyors.database.connection.database_connection",
                        lambda *a, **k: contextlib.nullcontext(Conn()))
    survey(registry, 1, "narrow", **NARROW)
    a = change_check.run_check(registry, "database", SLUG)
    assert a["result"] == change_check.COULD_NOT_TELL and "different login" in a["details"][0]
    survey(registry, 2, "wide")
    survey(registry, 3, "narrow", **NARROW)
    assert change_check.run_check(registry, "database", SLUG)["result"] == change_check.UNCHANGED


def _new_tables(registry):
    schemas = catalogue_scope.build_scope_view(registry, SLUG)["schemas"]
    return [t["name"] for s in schemas if s["name"] == "sales" for t in s["tables"] if t["new_since"]]


def test_what_a_wider_login_sees_first_is_not_new_since_the_scope(registry):
    survey(registry, 1, "narrow", **NARROW)
    catalogue_scope.set_node_choice(registry, SLUG, "pat", schema="sales", choice="catalogue", now=DAY(2))
    survey(registry, 3, "wide")
    assert _new_tables(registry) == []


def test_a_table_added_since_the_scope_is_still_new_for_a_login_that_had_looked(registry):
    survey(registry, 1, "narrow", **NARROW)
    survey(registry, 2, "wide")
    survey(registry, 3, "narrow", **NARROW)
    catalogue_scope.set_node_choice(registry, SLUG, "pat", schema="sales", choice="catalogue", now=DAY(4))
    survey(registry, 5, "wide", tables=(*ALL, "refunds"))
    assert _new_tables(registry) == ["refunds"]
