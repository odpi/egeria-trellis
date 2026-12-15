"""The routes that start work on a repository or a database ask the file systems' start rule (`start_action`).

A repository's Scouting scan and every file system Run already asked it. These did not: a repository's single analysis,
the same on one sub-resource, its refresh, a database's single analysis and a database's chain of them. A refused caller
gets 403 with the rule's own words, and nothing is queued, recorded or run."""
from __future__ import annotations

import json
import types

import pytest
from fastapi.testclient import TestClient

from resource_explorer.registry import DatabaseEntity, FileSystemEntity, Project, ProjectRegistry

REPO, DB = "/api/projects/myproj", "/api/databases/mydb"
ROUTES = [
    ("repo", "myproj", f"{REPO}/analyses/security_scan/run", None),
    ("repo", "myproj", f"{REPO}/analyses/rag_ingestion/run", None),
    ("repo", "myproj", f"{REPO}/sub-resources/analyses/api_structure/run", {"locator": "src"}),
    ("repo", "myproj", f"{REPO}/refresh", None),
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
def client(registry):
    from resource_explorer.web.app import app

    return TestClient(app)


@pytest.fixture
def ran(monkeypatch):
    """What would have run in this process: the refresh, the scoped analysis, the typed-credential run."""
    out = []
    monkeypatch.setattr("resource_explorer.ingestion.incremental.IncrementalIndexer.refresh",
                        lambda self, *a, **k: out.append("refresh"))
    monkeypatch.setattr("resource_explorer.surveyors.survey_orchestrator.SurveyOrchestrator.run",
                        lambda self, *a, **k: out.append("scoped"))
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
        assert client.post(path.replace(slug, "nope"), json=body).status_code == 404, path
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
