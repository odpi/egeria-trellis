"""T71-6 S3b: a repository's one Publish as ONE queued server run (SYNTHETIC data only).

S3 ran the three parts (report, curate commit, architecture publish) from the page, so leaving the page stopped the parts
not yet started. Now the press enqueues one `repo_publish_chain` run and the worker runs the parts in strict order. The
Egeria-facing work of each part is replaced by a recorder here; what is pinned is the chain around it:
  * the parts run in order, with no page attached, and the chain's row says each part's words, joined " · ";
  * a failed part stops the rest and says which did not run; a part with nothing to do is skipped and the rest run;
  * the report runs as the person, from their held session; the commit and the architecture writes run as their own
    queued runs do (RE's daemon on the person's behalf), each on its own activity row with its own words;
  * the person's second press while it is going answers that run, never a second one; another person's press is refused
    by name and theirs is sent when they press again; a separate architecture press is refused;
  * where the session cannot be held here nothing is queued, and the page is told to run the parts itself;
  * a run lost to a restart is said "Interrupted" by the activity reconciler, never left running.
"""
from __future__ import annotations

import json

import pytest

pytestmark = pytest.mark.usefixtures("signed_in_caller")

TOKEN = "tok-test-caller"
KIND = "repo_publish_chain"
SLUG = "demo"


@pytest.fixture
def world(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from resource_explorer.auth import create_access_token
    from resource_explorer.registry import Project, ProjectRegistry
    from resource_explorer.web.app import app
    from tests.zone_fakes import open_access

    registry = ProjectRegistry(db_path=str(tmp_path / "publish-chain.db"))
    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **k: setattr(self, "__dict__", registry.__dict__) or None)
    open_access(monkeypatch, caller_if_none="publish-tester")
    registry.add(Project(slug=SLUG, display_name="Demo", github_url="https://github.com/org/demo"))
    monkeypatch.setattr("resource_explorer.run_queue.consumes_kind_here", lambda kind: True)
    headers = {"Authorization": "Bearer " + create_access_token(user_id="publish-tester", egeria_token=TOKEN)}
    return registry, TestClient(app), headers


def _detail(row):
    d = row.get("detail")
    return json.loads(d) if isinstance(d, str) else (d or {})


def _execute_one(registry):
    from resource_explorer import run_queue

    return run_queue.claim_and_execute_once(registry)


def _parts(monkeypatch, registry, *, report=None, commit_ok=True, arch_items=2, arch_bad=0, calls=None):
    """Each part's Egeria-facing work, recorded in `calls` with who it ran as."""
    from resource_explorer import architecture_publish as ap
    from resource_explorer import repo_publish, run_queue
    from resource_explorer.a2a_auth import current_caller
    from resource_explorer.activity_logger import log_survey
    from resource_explorer.web.routes import projects

    calls = [] if calls is None else calls

    def who():
        c = current_caller.get()
        return (getattr(c, "user_id", ""), getattr(c, "auth_source", ""))

    def publish_report(reg, slug, author, *, without_project=False):
        calls.append(("report", author, who(), without_project))
        return report if report is not None else {"sent": {}}

    monkeypatch.setattr(repo_publish, "publish_report", publish_report)
    monkeypatch.setattr(repo_publish, "publish_state", lambda reg, slug, viewer="": {"row": {"word": "published"}})

    def start_curate_commit(reg, slug, body, author):
        calls.append(("commit-check", author, who(), list(body.confirm)))
        act = log_survey(reg, entity_type="repo", entity_slug=slug, entity_name="Demo", entity_location="",
                         intent="curate", status="running", summary="Publishing Demo: 1 entities, 3 files and folders…")
        return {"id": "cur-1"}, act, reg.get(slug)

    monkeypatch.setattr(projects, "start_curate_commit", start_curate_commit)

    def handle_commit(target, result_ref):
        calls.append(("commit-run", who()))
        return run_queue.RunOutcome(state="succeeded" if commit_ok else "failed", error="" if commit_ok else "step x")

    monkeypatch.setattr(run_queue, "_handle_curate_commit", handle_commit)
    plan = {"label": "Publish 2 components", "components": {"to_write": [{"path": f"c{i}"} for i in range(arch_items)]},
            "blueprints": {"to_write": []}}
    monkeypatch.setattr(ap, "publish_plan", lambda reg, slug: plan)
    real_prepare = ap.prepare_publish

    def prepare(reg, project, p, *, authorize, only=None, in_chain=False):
        calls.append(("arch-check", who(), in_chain))
        return real_prepare(reg, project, p, authorize=lambda kind, key: None, only=only, in_chain=in_chain)

    monkeypatch.setattr(ap, "prepare_publish", prepare)

    def handle_arch(target, result_ref):
        calls.append(("arch-run", who(), list(target["paths"])))
        return run_queue.RunOutcome(state="succeeded")

    monkeypatch.setattr(run_queue, "_handle_publish_architecture", handle_arch)
    monkeypatch.setattr(ap, "last_results", lambda reg, slug: {"items": [{"status": "failed"}] * arch_bad})
    return calls


def _press(client, headers, **body):
    return client.post(f"/api/egeria/{SLUG}/publish-all", headers=headers,
                       json={"commit": {"confirm": ["CodeRepository"], "resurvey_stale": False}, **body})


def test_the_three_parts_run_in_order_with_no_page_attached(world, monkeypatch):
    registry, client, headers = world
    calls = _parts(monkeypatch, registry)
    body = _press(client, headers).json()
    assert body["status"] == "started" and body["activity_id"]
    assert registry.get_activity(body["activity_id"])["status"] == "running", "queued: the press returned at once"
    assert calls == [], "nothing ran in the request"
    assert _execute_one(registry) is not None
    assert [c[0] for c in calls] == ["report", "commit-check", "commit-run", "arch-check", "arch-run"]
    row = registry.get_activity(body["activity_id"])
    assert row["status"] == "ok"
    assert row["summary"].endswith("report sent · contents published · architecture: 2 written")
    d = _detail(row)
    assert d["press_id"] == "repo-publish" and d["stage"] == "finished" and "failed_part" not in d
    assert [d["parts"][p]["state"] for p in ("report", "contents", "architecture")] == ["done", "done", "done"]


@pytest.mark.parametrize("stamped,words", [
    ({"ownership": True, "ownership_outcome": "set"}, ""),
    ({"ownership": True, "ownership_outcome": "kept"}, "the owner already recorded in Egeria was kept"),
    ({"ownership": False, "ownership_outcome": "not_read"},
     "the owner in Egeria could not be read, so none was written"),
    ({"ownership": False}, "Ownership was not recorded")])
@pytest.mark.parametrize("read_back", [True, False])
def test_the_page_reads_what_the_publish_did_about_the_owner(world, monkeypatch, stamped, words, read_back):
    """The one Publish, the REAL report part against a recorder of a publisher: the state the page reads afterwards
    carries the owner's words on the report's own row, and none when there is nothing to say."""
    from resource_explorer import repo_publish
    from resource_explorer.surveyors import survey_snapshot
    from resource_explorer.surveyors.survey_report import ClassificationAnnotation

    registry, client, headers = world
    real_report, real_state = repo_publish.publish_report, repo_publish.publish_state
    _parts(monkeypatch, registry, arch_items=0)
    monkeypatch.setattr(repo_publish, "publish_report", real_report)
    monkeypatch.setattr(repo_publish, "publish_state", real_state)
    monkeypatch.setattr("resource_explorer.single_publish.send_with_publish", lambda *a, **k: {})
    survey_snapshot.record_step(registry, SLUG, "repo_language", "2026-12-28T01:00:00",
                                [ClassificationAnnotation(summary="s", analysis_step="repo_language", check_name="c")])

    class Publisher:
        report_reused = False

        def __init__(self, registry=None, **k):
            self.last_governance = {"asset": stamped, "report": {"ownership": True, "ownership_outcome": "set"}}

        def publish(self, result, **k):
            registry.set_egeria_asset_guid(SLUG, "asset")
            return "report"

        def get_survey_reports_by_guid(self, guid):
            return [{"guid": "report", "qualified_name": "q", "annotation_count": 1}] if read_back else []

    monkeypatch.setattr("resource_explorer.surveyors.egeria_publisher.EgeriaPublisher", Publisher)
    body = _press(client, headers, without_project=True).json()
    assert _execute_one(registry) is not None
    assert registry.get_activity(body["activity_id"])["status"] == "ok"
    row = client.get(f"/api/egeria/{SLUG}/publish-state", headers=headers).json()["row"]
    assert row["word"] == ("published" if read_back else "sent")
    assert row["owner_words"] == words


def test_the_report_runs_as_the_person_and_the_writes_after_it_as_their_own_runs_do(world, monkeypatch):
    registry, client, headers = world
    calls = _parts(monkeypatch, registry)
    _press(client, headers)
    run = registry.list_runs(kind=KIND)[0]
    target = json.loads(run["target"])
    assert target["presser"] == "publish-tester" and target.get("held_by")
    assert TOKEN not in run["target"], "the token is held in memory only"
    _execute_one(registry)
    by = {c[0]: c for c in calls}
    assert by["report"][1] == "publish-tester" and by["report"][2] == ("publish-tester", "held-session")
    assert by["commit-check"][2] == ("publish-tester", "held-session"), "the commit's checks as the person"
    assert by["arch-check"][1] == ("publish-tester", "held-session") and by["arch-check"][2] is True
    assert by["commit-run"][1] == ("publish-tester", "queued-run"), "the commit writes as its queued run does"
    assert by["arch-run"][1] == ("publish-tester", "queued-run"), "the architecture writes as its queued run does"
    assert all(TOKEN not in json.dumps(r) for r in registry.list_activity(entity_slug=SLUG, limit=50))


def test_each_part_keeps_its_own_activity_row_closed_with_its_own_words(world, monkeypatch):
    registry, client, headers = world
    _parts(monkeypatch, registry)
    body = _press(client, headers).json()
    _execute_one(registry)
    others = [r for r in registry.list_activity(entity_slug=SLUG, limit=50) if r["id"] != body["activity_id"]]
    summaries = sorted(r["summary"] for r in others)
    assert len(others) == 2 and all(r["status"] == "ok" for r in others)
    assert any(s.startswith("Cataloged demo") for s in summaries)
    assert any(s.startswith("Published 2 accepted item(s) of demo") for s in summaries)
    assert all(_detail(r).get("_runner", {}).get("pid") for r in others), "a restart is found on these rows too"


def test_a_failed_report_stops_the_rest_and_says_which_did_not_run(world, monkeypatch):
    registry, client, headers = world
    calls = _parts(monkeypatch, registry, report={"sent": {"findable": {"error": "Egeria said no"}}})
    body = _press(client, headers).json()
    _execute_one(registry)
    assert [c[0] for c in calls] == ["report"]
    row = registry.get_activity(body["activity_id"])
    assert row["status"] == "error"
    assert row["summary"].endswith("report not finished · contents and architecture not run")
    d = _detail(row)
    assert d["failed_part"] == "report" and d["parts"]["report"]["failures"] == ["tags and group not sent · Egeria said no"]


def test_a_failed_commit_stops_the_architecture(world, monkeypatch):
    registry, client, headers = world
    calls = _parts(monkeypatch, registry, commit_ok=False)
    body = _press(client, headers).json()
    _execute_one(registry)
    assert "arch-check" not in [c[0] for c in calls] and "arch-run" not in [c[0] for c in calls]
    row = registry.get_activity(body["activity_id"])
    assert row["summary"].endswith("report sent · contents not finished · architecture not run")
    assert _detail(row)["failed_part"] == "contents"


def test_a_blocked_commit_is_skipped_and_said_and_the_architecture_still_runs(world, monkeypatch):
    registry, client, headers = world
    calls = _parts(monkeypatch, registry)
    body = client.post(f"/api/egeria/{SLUG}/publish-all", headers=headers,
                       json={"commit": {"skip": "nothing chosen to publish"}}).json()
    _execute_one(registry)
    assert [c[0] for c in calls] == ["report", "arch-check", "arch-run"]
    row = registry.get_activity(body["activity_id"])
    assert row["status"] == "ok"
    assert row["summary"].endswith("report sent · contents skipped · nothing chosen to publish · architecture: 2 written")


def test_nothing_accepted_waiting_is_skipped_and_said(world, monkeypatch):
    registry, client, headers = world
    calls = _parts(monkeypatch, registry, arch_items=0)
    body = _press(client, headers).json()
    _execute_one(registry)
    assert "arch-run" not in [c[0] for c in calls]
    assert registry.get_activity(body["activity_id"])["summary"].endswith("architecture: nothing accepted waiting")


def test_the_project_gate_stops_the_rest_and_is_carried_for_the_page(world, monkeypatch):
    registry, client, headers = world
    calls = _parts(monkeypatch, registry, report={"gate": "context_required", "sentence": "x", "sent": {}})
    body = _press(client, headers).json()
    _execute_one(registry)
    assert [c[0] for c in calls] == ["report"]
    d = _detail(registry.get_activity(body["activity_id"]))
    assert d["report_gate"] == "context_required" and d["parts"]["report"]["word"] == "report needs a project"


def test_without_a_project_is_passed_to_the_report(world, monkeypatch):
    registry, client, headers = world
    calls = _parts(monkeypatch, registry)
    _press(client, headers, without_project=True)
    _execute_one(registry)
    assert calls[0][0] == "report" and calls[0][3] is True


def test_a_second_press_follows_the_running_publish_and_starts_no_other(world, monkeypatch):
    registry, client, headers = world
    _parts(monkeypatch, registry)
    first = _press(client, headers).json()
    second = _press(client, headers).json()
    assert second["status"] == "running" and second["activity_id"] == first["activity_id"]
    assert "already going" in second["words"]
    assert len(registry.list_runs(kind=KIND)) == 1


def test_another_persons_publish_is_never_answered_with_the_one_running(world, monkeypatch):
    from resource_explorer.auth import create_access_token

    registry, client, headers = world
    calls = _parts(monkeypatch, registry)
    other = {"Authorization": "Bearer " + create_access_token(user_id="ben", egeria_token="tok-ben")}
    first = _press(client, headers).json()
    r = _press(client, other, commit={"skip": "ben's own choice"})
    assert r.status_code == 409 and "publish-tester's Publish is already going on this repository" in r.json()["detail"], r.text
    assert "Yours was not sent" in r.json()["detail"] and first["activity_id"] not in r.text
    assert len(registry.list_runs(kind=KIND)) == 1
    _execute_one(registry)
    assert [c[1] for c in calls if c[0] == "report"] == ["publish-tester"]
    mine = _press(client, other, commit={"skip": "ben's own choice"}).json()
    assert mine["status"] == "started" and mine["activity_id"] != first["activity_id"]
    _execute_one(registry)
    assert [c[1] for c in calls if c[0] == "report"] == ["publish-tester", "ben"], "and then theirs goes, as themselves"
    assert "ben's own choice" in registry.get_activity(mine["activity_id"])["summary"]


def test_a_separate_architecture_press_is_refused_while_the_publish_is_going(world, monkeypatch):
    from resource_explorer import architecture_publish as ap

    registry, client, headers = world
    _parts(monkeypatch, registry)
    _press(client, headers)
    with pytest.raises(ap.PublishAlreadyRunning):
        ap.prepare_publish(registry, registry.get(SLUG), ap.publish_plan(registry, SLUG), authorize=lambda k, key: None)


def test_where_the_session_cannot_be_held_nothing_is_queued_and_the_page_is_told(world, monkeypatch):
    registry, client, headers = world
    _parts(monkeypatch, registry)
    monkeypatch.setattr("resource_explorer.run_queue.consumes_kind_here", lambda kind: False)
    body = _press(client, headers).json()
    assert body["status"] == "not_queued" and "leaving the page stops" in body["words"]
    assert registry.list_runs(kind=KIND) == []


def test_a_publish_lost_to_a_restart_is_said_not_left_running(world, monkeypatch):
    from resource_explorer import repo_publish, run_reconciler

    registry, client, headers = world
    _parts(monkeypatch, registry)
    body = _press(client, headers).json()
    captured = {}

    def die(reg, slug, author, *, without_project=False):     # the worker dies during the report
        captured["row"] = registry.get_activity(body["activity_id"])
        raise SystemExit

    monkeypatch.setattr(repo_publish, "publish_report", die)
    with pytest.raises(SystemExit):
        _execute_one(registry)
    assert captured["row"]["status"] == "running" and _detail(captured["row"])["_runner"]["pid"]
    monkeypatch.setattr(run_reconciler, "_is_alive", lambda owner: False)
    assert run_reconciler.reconcile_one(registry, registry.get_activity(body["activity_id"])) is True
    lost = registry.get_activity(body["activity_id"])
    assert lost["status"] == "interrupted" and "no longer running" in lost["summary"]


def test_signed_out_is_refused_and_nothing_is_queued(world, monkeypatch):
    registry, client, _headers = world
    _parts(monkeypatch, registry)
    monkeypatch.setattr("resource_explorer.web.routes.egeria.get_current_user", lambda request: None)
    assert client.post(f"/api/egeria/{SLUG}/publish-all", json={}).status_code == 401
    assert registry.list_runs(kind=KIND) == []
