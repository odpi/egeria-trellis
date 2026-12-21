"""PI-053: GET /api/egeria/{slug}/survey-report says whether its health figures were ever read, so the
Next report view can show "not read" instead of the zeros the model defaults to."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from resource_explorer.registry import Project, ProjectRegistry


@pytest.fixture
def registry(tmp_path):
    r = ProjectRegistry(db_path=str(tmp_path / "test.db"))
    r.add(Project(slug="myproj", display_name="My Project", github_url="https://github.com/test/myproj"))
    return r


@pytest.fixture
def client(registry, monkeypatch):
    monkeypatch.setattr(
        "resource_explorer.registry.ProjectRegistry.__init__",
        lambda self, db_path=None: setattr(self, "__dict__", registry.__dict__) or None,
    )
    from resource_explorer.web.app import app
    return TestClient(app)


def test_no_stats_row_is_not_read(client):
    data = client.get("/api/egeria/myproj/survey-report").json()
    assert data["health_read"] is False
    assert data["local_surveyed_at"] == ""


def test_a_stats_row_with_zero_stars_is_read(client, registry):
    with registry._conn() as conn:
        conn.execute(
            "INSERT INTO project_stats (project_slug, fetched_at, stars, forks) VALUES (?, ?, 0, 0)",
            ("myproj", "2026-08-01T00:00:00"))
    data = client.get("/api/egeria/myproj/survey-report").json()
    assert data["health_read"] is True
    assert data["health"]["stars"] == 0


def test_a_null_figure_is_null_not_zero(client, registry):
    """An ingestion-only stats row has no GitHub figures; they must reach the page as null."""
    with registry._conn() as conn:
        conn.execute("INSERT INTO project_stats (project_slug, fetched_at, ingestion_file_count) VALUES (?, ?, 12)",
                     ("myproj", "2026-08-01T00:00:00"))
    h = client.get("/api/egeria/myproj/survey-report").json()["health"]
    assert h["stars"] is None and h["forks"] is None and h["open_issues"] is None and h["contributors"] is None


def test_no_stats_row_gives_null_figures(client):
    h = client.get("/api/egeria/myproj/survey-report").json()["health"]
    assert h["stars"] is None and h["contributors"] is None


def test_contributors_reads_the_real_column(client, registry):
    with registry._conn() as conn:
        conn.execute("INSERT INTO project_stats (project_slug, fetched_at, stars, contributors_count) VALUES (?, ?, 1, 7)",
                     ("myproj", "2026-08-01T00:00:00"))
    assert client.get("/api/egeria/myproj/survey-report").json()["health"]["contributors"] == 7

# ── why a section is empty: the step's own record, never the file-type survey ────────────────────────────────────────
def _absent(client):
    d = client.get("/api/egeria/myproj/survey-report").json()
    return d["dependencies_absent"], d["data_files_absent"], d["data_files_found"]


def test_a_step_with_no_run_on_record_is_not_run_even_beside_a_file_type_survey(client, registry):
    registry.upsert_file_type_counts("myproj", {"Python": 3})
    assert client.get("/api/egeria/myproj/survey-report").json()["local_surveyed_at"]
    assert _absent(client) == ("not_run", "not_run", 0)


@pytest.mark.parametrize("outcome, state", [("no_signal", "none"), ("unverified", "unverified")])
def test_a_run_that_found_nothing_says_whether_it_could_tell(client, registry, outcome, state):
    registry.record_step_run("myproj", "repo_dependency", "2026-12-01T00:00:00", metrics={"outcomes": [outcome]})
    registry.upsert_metric("myproj", "data_profile", {"total_files": 0, "total_size_bytes": 0},
                           detail={"outcome": outcome}, surveyed_at="2026-12-01T00:00:00")
    assert _absent(client) == (state, state, 0)


def test_the_newest_dependency_run_is_the_one_read(client, registry):
    registry.record_step_run("myproj", "repo_dependency", "2026-12-01T00:00:00", metrics={"outcomes": ["no_signal"]})
    registry.record_step_run("myproj", "repo_dependency", "2026-12-02T00:00:00", metrics={"outcomes": []})
    assert _absent(client)[0] == "unverified"


def test_data_files_found_and_none_profiled_are_not_none(client, registry):
    registry.upsert_metric("myproj", "data_profile", {"total_files": 4, "total_size_bytes": 9}, detail={"outcome": "ok"},
                           surveyed_at="2026-12-01T00:00:00")
    assert _absent(client)[1:] == ("not_profiled", 4)
