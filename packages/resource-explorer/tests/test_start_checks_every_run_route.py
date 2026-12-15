"""The routes that start work on a repository or a database ask the file systems' start rule (`start_action`).

A repository's Scouting scan and every file system Run already asked it. These did not: a repository's single analysis,
the same on one sub-resource, its refresh, its whole survey and re-survey, a database's single analysis and a database's
chain of them, and the prerequisite steps a person accepts on any of the three. A refused caller
gets 403 with the rule's own words, and nothing is queued, recorded or run."""
from __future__ import annotations

import json
import types
from datetime import datetime
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from resource_explorer.registry import DatabaseEntity, FileSystemEntity, Project, ProjectRegistry

REPO, DB = "/api/projects/myproj", "/api/databases/mydb"
ROUTES = [
    ("repo", "myproj", f"{REPO}/analyses/security_scan/run", None),
    ("repo", "myproj", f"{REPO}/analyses/rag_ingestion/run", None),
    ("repo", "myproj", f"{REPO}/sub-resources/analyses/api_structure/run", {"locator": "src"}),
    ("repo", "myproj", f"{REPO}/refresh", None),
    ("repo", "myproj", "/api/egeria/myproj/survey", None),
    ("repo", "myproj", "/api/egeria/myproj/resurvey", None),
    ("repo", "myproj", "/api/prerequisites/run", {"entity_type": "repo", "slug": "myproj", "steps": ["repo_language"]}),
    ("database", "mydb", "/api/prerequisites/run",
     {"entity_type": "database", "slug": "mydb", "steps": ["postgres_schema_and_stats"]}),
    ("filesystem", "share", "/api/prerequisites/run", {"entity_type": "filesystem", "slug": "share", "steps": ["filesystem_inventory"]}),
    ("database", "mydb", f"{DB}/analyses/schema_analysis/run", None),
    ("database", "mydb", f"{DB}/analyses/schema_analysis/run", {"db_user": "u", "db_pwd": "p"}),
    ("database", "mydb", f"{DB}/chain", {"name": "scouting"}),
    ("database", "mydb", f"{DB}/chain", {"name": "match"}),
]


@pytest.fixture
def registry(tmp_path, monkeypatch):
    r = ProjectRegistry(db_path=str(tmp_path / "start.db"))
    r.add(Project(slug="myproj", display_name="My Project", github_url="https://github.com/test/myproj"))
    r.register_database(DatabaseEntity(slug="mydb", display_name="My DB", db_type="postgresql", host="localhost",
                                       port=5432, database_name="mydb", db_user="admin", db_password="secret"))
    r.register_filesystem(FileSystemEntity(slug="share", display_name="Share", local_mount_point=str(tmp_path)))
    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **kw: setattr(self, "__dict__", r.__dict__) or None)
    return r


@pytest.fixture
def client(registry, monkeypatch):
    from resource_explorer.web.app import app

    # The re-survey route asks for a sign-in before anything else (a 401); here the rule is what is asked about.
    monkeypatch.setattr("resource_explorer.web.routes.egeria.get_current_user", lambda request: {"user_id": "run-tester"})
    return TestClient(app)


@pytest.fixture
def ran(monkeypatch):
    """What would have run in this process: the refresh, a survey, a prerequisite step, the typed-credential run."""
    out = []
    monkeypatch.setattr("resource_explorer.ingestion.incremental.IncrementalIndexer.refresh",
                        lambda self, *a, **k: out.append("refresh"))
    monkeypatch.setattr("resource_explorer.surveyors.survey_orchestrator.SurveyOrchestrator.run",
                        lambda self, *a, **k: out.append("survey") or MagicMock(annotations=[], errors=[], snapshot_error="", surveyed_at=datetime(2026, 12, 15)))
    monkeypatch.setattr("resource_explorer.surveyors.survey_definition_executor.SurveyDefinitionExecutor.run_synthetic_step",
                        lambda self, *a, **k: out.append("step") or {"steps": [], "errors": []})
    monkeypatch.setattr("resource_explorer.workflows.survey_definition.start_in_process",
                        lambda *a, **k: out.append("in process"))
    return out


def _decider(monkeypatch, allowed: bool):
    asked = []

    def decide(reg, entity_type, slug, write, **kw):
        asked.append((entity_type, slug, write))
        return types.SimpleNamespace(allowed=allowed, reason="" if allowed else f"you may not {write} on this resource")

    monkeypatch.setattr("resource_explorer.workflows.curate.resource_access", decide)
    return asked


@pytest.mark.parametrize("entity_type, slug, path, body", ROUTES)
def test_a_refused_caller_gets_the_reason_and_nothing_starts(client, registry, ran, monkeypatch, entity_type, slug, path, body):
    asked = _decider(monkeypatch, allowed=False)
    r = client.post(path, json=body)
    assert r.status_code == 403 and r.json()["detail"] == "you may not start_action on this resource", r.text
    assert asked == [(entity_type, slug, "start_action")], "asked once, before anything else"
    assert registry.list_runs(limit=100) == [] and registry.list_activity(limit=100) == [] and ran == []


@pytest.mark.parametrize("entity_type, slug, path, body", ROUTES)
def test_a_permitted_caller_is_asked_about_once(client, registry, ran, monkeypatch, entity_type, slug, path, body):
    asked = _decider(monkeypatch, allowed=True)
    r = client.post(path, json=body)
    assert r.status_code != 403, r.text
    assert asked == [(entity_type, slug, "start_action")]


def test_the_words_are_the_ones_the_file_systems_give(client, registry, ran):
    """The real rule, with no one signed in."""
    said = client.post("/api/filesystems/share/analyses/fs_activity/run")
    assert said.status_code == 403 and said.json()["detail"]
    for _type, _slug, path, body in ROUTES:
        r = client.post(path, json=body)
        assert (r.status_code, r.json()["detail"]) == (403, said.json()["detail"]), path
    assert registry.list_runs(limit=100) == [] and ran == []


def test_an_unknown_resource_is_still_a_404(client, registry, monkeypatch):
    asked = _decider(monkeypatch, allowed=False)
    for _type, slug, path, body in ROUTES:
        assert client.post(path.replace(slug, "nope"), json={**body, "slug": "nope"} if body and "slug" in body else body).status_code == 404, path
    assert asked == []


# ── a work list's batch runs: the same rule, member by member ───────────────────────────────────────────────────────

def _member_decider(monkeypatch, refused: set):
    asked = []

    def decide(reg, entity_type, slug, write, **kw):
        asked.append((entity_type, slug, write))
        no = write == "start_action" and slug in refused
        return types.SimpleNamespace(allowed=not no, reason=f"you may not start work on {slug}" if no else "")

    monkeypatch.setattr("resource_explorer.workflows.curate.resource_access", decide)
    return asked


@pytest.fixture
def lists(registry):
    from resource_explorer.work_lists import WorkLists

    registry.add(Project(slug="other", display_name="Other", github_url="https://github.com/test/other"))
    repos = WorkLists().create("Repos", ["myproj", "other"], created_by="")
    mixed = WorkLists().create("Mixed", [{"entity_slug": "myproj", "entity_type": "repo"},
                                         {"entity_slug": "other", "entity_type": "repo"},
                                         {"entity_slug": "mydb", "entity_type": "database"}], created_by="")
    return repos["slug"], mixed["slug"]


def _queued(registry) -> list[str]:
    return sorted(r["target"]["slug"] if isinstance(r["target"], dict) else json.loads(r["target"])["slug"]
                  for r in registry.list_runs(limit=100))


def test_a_batch_skips_the_refused_member_and_says_so(client, registry, lists, monkeypatch):
    asked = _member_decider(monkeypatch, {"other"})
    out = client.post("/api/work-lists/runs/batch", json={"analysis_id": "security_scan", "work_list_slug": lists[0]})
    assert out.status_code == 200, out.text
    body = out.json()
    assert _queued(registry) == ["myproj"] == [r["entity_slug"] for r in body["runs"]]
    assert body["not_permitted"] == [{"entity_slug": "other", "words": "not permitted · you may not start work on other"}]
    assert (body["skipped"], body["words"]) == (1, "1 run queued · 1 skipped, not permitted")
    assert {(t, s, w) for t, s, w in asked if w == "start_action"} == {("repo", "myproj", "start_action"),
                                                                       ("repo", "other", "start_action")}


def test_a_batch_whose_every_member_is_refused_is_refused(client, registry, lists, monkeypatch):
    _member_decider(monkeypatch, {"other", "myproj"})
    r = client.post("/api/work-lists/runs/batch", json={"analysis_id": "security_scan", "work_list_slug": lists[0]})
    assert r.status_code == 403 and "you may not start work on myproj" in r.json()["detail"]
    assert registry.list_runs(limit=100) == []


def test_a_batch_with_everyone_allowed_queues_everything(client, registry, lists, monkeypatch):
    _member_decider(monkeypatch, set())
    body = client.post("/api/work-lists/runs/batch",
                       json={"analysis_id": "security_scan", "work_list_slug": lists[0]}).json()
    assert _queued(registry) == ["myproj", "other"]
    assert (body["not_permitted"], body["skipped"], body["words"]) == ([], 0, "2 runs queued")


PER_KIND = {"analyses": {"repo": "security_scan", "database": "schema_analysis"}}


def test_a_per_kind_run_skips_and_counts_across_kinds(client, registry, lists, monkeypatch):
    _member_decider(monkeypatch, {"other", "mydb"})        # one of two repositories, and the only database
    out = client.post(f"/api/work-lists/{lists[1]}/runs/per-kind", json=PER_KIND)
    assert out.status_code == 200, out.text
    body = out.json()
    assert _queued(registry) == ["myproj"]
    by_kind = {r["entity_type"]: r for r in body["runs"]}
    assert by_kind["repo"]["skipped"] == 1 and by_kind["repo"]["not_permitted"][0]["entity_slug"] == "other"
    assert by_kind["database"]["skipped"] == 1 and by_kind["database"]["refused"] == "not permitted · you may not start work on mydb"
    assert body["skipped"] == 2 and "2 skipped, not permitted" in body["words"]


def test_a_per_kind_run_is_refused_only_when_every_member_is(client, registry, lists, monkeypatch):
    _member_decider(monkeypatch, {"myproj", "other", "mydb"})
    assert client.post(f"/api/work-lists/{lists[1]}/runs/per-kind", json=PER_KIND).status_code == 403
    assert registry.list_runs(limit=100) == []


def test_a_per_kind_run_with_everyone_allowed(client, registry, lists, monkeypatch):
    _member_decider(monkeypatch, set())
    body = client.post(f"/api/work-lists/{lists[1]}/runs/per-kind", json=PER_KIND).json()
    assert _queued(registry) == ["mydb", "myproj", "other"]
    assert body["skipped"] == 0 and "skipped" not in body["words"]


def test_nobody_signed_in_starts_no_batch(client, registry, lists):
    """The real rule, as on the single Run: no one to judge is a refusal."""
    r = client.post("/api/work-lists/runs/batch", json={"analysis_id": "security_scan", "work_list_slug": lists[0]})
    assert r.status_code == 403 and r.json()["detail"] == client.post(ROUTES[0][2]).json()["detail"]
    assert registry.list_runs(limit=100) == []


# ── a set step: one run that gives every member a result ────────────────────────────────────────────────────────────

@pytest.fixture
def set_step(monkeypatch):
    """An installed set step, and what each press handed it."""
    got = []
    host = "resource_explorer.surveyors.survey_step_host."
    monkeypatch.setattr(host + "discover_set_steps", lambda kind: {"compare": object()})
    monkeypatch.setattr(host + "run_set_step", lambda manifest, reg, slug, members: got.append(members) or {"set": slug})
    monkeypatch.setattr("resource_explorer.web.routes.work_lists._requested_by", lambda: "run-tester")
    return got


@pytest.mark.parametrize("refused, ran_on, skipped", [
    (set(), ["myproj", "other"], []), ({"other"}, ["myproj"], ["other"]),
])
def test_a_set_step_runs_on_the_permitted_members_and_names_the_rest(client, lists, set_step, monkeypatch, refused,
                                                                     ran_on, skipped):
    _member_decider(monkeypatch, refused)
    body = client.post(f"/api/work-lists/{lists[0]}/set-steps/compare/run").json()
    assert set_step == [[("repo", s) for s in ran_on]]
    assert [r["entity_slug"] for r in body["not_permitted"]] == skipped and body["skipped"] == len(skipped)
    assert all(r["words"] == "not permitted · you may not start work on other" for r in body["not_permitted"])


def test_a_set_step_with_every_member_refused_is_refused(client, lists, set_step, monkeypatch):
    _member_decider(monkeypatch, {"myproj", "other"})
    r = client.post(f"/api/work-lists/{lists[0]}/set-steps/compare/run")
    assert r.status_code == 403 and "you may not start work on myproj" in r.json()["detail"] and set_step == []
