"""Who sees a queued run, and who may cancel one (`run_rights`), through the routes.

Decision (project owner, 2026-12-15): a run is cancelled by the person who asked for it, or by someone who may start
work on its resource; and the run list leaves out a run on a resource in someone else's private investigation."""
from __future__ import annotations

import types

import pytest

from resource_explorer import run_rights as rr
from resource_explorer.a2a_auth import CallerIdentity, current_caller
from resource_explorer.registry import ProjectRegistry

ME, OTHER, OWNER = "bob", "carol", "dana"

#: One kind of run per kind of resource.
RUNS = [("scouting_scan", "repo", {"slug": "alpha"}),
        ("database_analysis_run", "database", {"slug": "alpha", "analysis_id": "x"}),
        ("filesystem_press_run", "filesystem", {"slug": "alpha", "press": "survey"})]
each_kind = pytest.mark.parametrize("kind,entity_type,target", RUNS, ids=[r[1] for r in RUNS])


@pytest.fixture
def registry(tmp_path):
    return ProjectRegistry(db_path=str(tmp_path / "runs.db"))


@pytest.fixture
def client(registry, monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None: setattr(self, "__dict__", registry.__dict__) or None)
    from resource_explorer.web.app import app

    return TestClient(app)


@pytest.fixture
def rule(monkeypatch):
    """The start rule: every one allowed but those in `refused`. `asked` is what it was asked."""
    got = types.SimpleNamespace(refused=set(), asked=[])

    def access(reg, entity_type, slug, write, **kw):
        got.asked.append((entity_type, slug, write))
        return types.SimpleNamespace(allowed=slug not in got.refused, reason="zone draft does not grant it")

    monkeypatch.setattr("resource_explorer.workflows.curate.resource_access", access)
    return got


def as_user(user, role=""):
    from resource_explorer.auth import create_access_token

    more = {"role": role, "role_claims": {"role_source": "egeria"}} if role else {}
    return {"Authorization": "Bearer " + create_access_token(user_id=user, egeria_token="t", **more)}


def private(registry, entity_type, slug, owner=OWNER):
    reset = current_caller.set(CallerIdentity(user_id=owner, egeria_token=None, auth_source="app-jwt"))
    try:
        inv = registry.create_investigation("Her own", project_classification="PersonalProject")
        registry.add_working_set_member(registry.get_or_create_working_set(inv["slug"])["slug"], entity_type, slug)
    finally:
        current_caller.reset(reset)
    assert registry.private_owner_for_entity(entity_type, slug) == owner


def cancel(client, run_id, user=None, role=""):
    return client.post(f"/api/runs/{run_id}/cancel", headers=as_user(user, role) if user else {})


def listed(client, user, query=""):
    r = client.get(f"/api/runs/{query}", headers=as_user(user))
    assert r.status_code == 200
    return [x["id"] for x in r.json()]


def state(registry, run_id):
    return registry.get_run(run_id)["state"]


# ── cancelling ──────────────────────────────────────────────────────────────────────────────────────────────────────

@each_kind
def test_the_person_who_asked_cancels_it_whatever_the_rule_says(client, registry, rule, kind, entity_type, target):
    run_id = registry.enqueue_run(kind, target, requested_by=ME)
    rule.refused = {"alpha"}
    assert cancel(client, run_id, ME).status_code == 200 and state(registry, run_id) == "cancelled"


@each_kind
def test_someone_who_may_start_work_there_cancels_it(client, registry, rule, kind, entity_type, target):
    run_id = registry.enqueue_run(kind, target, requested_by=ME)
    assert cancel(client, run_id, OTHER).status_code == 200 and state(registry, run_id) == "cancelled"
    assert rule.asked == [(entity_type, "alpha", "start_action")]


@each_kind
def test_nobody_else_does_and_the_reply_names_neither_person_nor_resource(client, registry, rule, kind, entity_type, target):
    run_id = registry.enqueue_run(kind, target, requested_by=ME)
    rule.refused = {"alpha"}
    r = cancel(client, run_id, OTHER)
    assert r.status_code == 403 and r.json()["detail"].startswith(rr.NOT_YOURS)
    assert ME not in r.json()["detail"].split() and "alpha" not in r.text and state(registry, run_id) == "queued"


@each_kind
def test_signed_out_cancels_nothing_and_is_not_told_what_exists(client, registry, rule, kind, entity_type, target):
    run_id = registry.enqueue_run(kind, target, requested_by="")       # nobody asked: signed out is not "nobody"
    r, unknown = cancel(client, run_id), cancel(client, "no-such-run")
    assert r.status_code == unknown.status_code == 401 and r.text == unknown.text
    assert state(registry, run_id) == "queued"


@each_kind
def test_a_hidden_run_reads_as_an_unknown_one_even_to_a_curator(client, registry, rule, kind, entity_type, target):
    run_id = registry.enqueue_run(kind, target, requested_by=ME)
    private(registry, entity_type, "alpha")
    for role in ("", "curator"):
        r, unknown = cancel(client, run_id, OTHER, role), cancel(client, "no-such-run", OTHER, role)
        assert r.status_code == unknown.status_code == 404 and r.text.replace(run_id, "no-such-run") == unknown.text
    assert state(registry, run_id) == "queued"
    assert cancel(client, run_id, ME).status_code == 200, "the person who asked still may"


def test_a_run_over_several_resources_needs_the_rule_on_every_one(client, registry, rule, monkeypatch):
    monkeypatch.setattr(type(registry), "resources_for_asset_guid",
                        lambda self, guid: {"g1": [("database", "one")], "g2": [("repo", "two")]}[guid])
    run = {"id": "r", "kind": "engine_action", "requested_by": ME, "target":
           '{"entity_type": "database", "slug": "one", "action_targets": [{"guid": "g1"}, {"guid": "g2"}]}'}
    assert rr.resources_of(registry, run) == [("database", "one"), ("repo", "two")]
    viewer = rr.Viewer(registry, CallerIdentity(user_id=OTHER, egeria_token=None, auth_source="app-jwt"))
    assert viewer.cancel_refusal(run) is None
    rule.refused = {"two"}
    assert viewer.cancel_refusal(run)[0] == 403
    private(registry, "repo", "two")
    fresh = rr.Viewer(registry, CallerIdentity(user_id=OTHER, egeria_token=None, auth_source="app-jwt"))
    assert fresh.cancel_refusal(run) == (404, "") and fresh.hidden(run), "one private resource hides the run"


@pytest.mark.parametrize("kind,target", [("discovery_expand", {"org": "acme"}), ("reindex", {"slug": "alpha"})])
def test_no_resource_or_a_rebuild_is_for_the_asker_or_an_admin_or_curator(client, registry, rule, kind, target):
    run_ids = [registry.enqueue_run(kind, target, requested_by=ME) for _ in range(3)]
    r = cancel(client, run_ids[0], OTHER)
    assert r.status_code == 403 and r.json()["detail"].startswith(rr.NOT_YOURS_NO_RESOURCE) and rule.asked == []
    for run_id, (user, role) in zip(run_ids, [(ME, ""), (OTHER, "curator"), (OTHER, "admin")]):
        assert cancel(client, run_id, user, role).status_code == 200


def test_a_private_rebuild_is_hidden_too(client, registry, rule):
    run_id = registry.enqueue_run("reindex", {"slug": "alpha"}, requested_by=ME)
    private(registry, "repo", "alpha")
    assert cancel(client, run_id, OTHER, "admin").status_code == 404


def test_someone_allowed_is_still_told_why_a_started_run_cannot_be_cancelled(client, registry, rule):
    run_id = registry.enqueue_run("scouting_scan", {"slug": "alpha"}, requested_by=ME)
    registry.claim_next_run("h:1")
    assert cancel(client, run_id, OTHER).status_code == 409
    rule.refused = {"alpha"}
    assert cancel(client, run_id, OTHER).status_code == 403


# ── the list, and one run by its id ─────────────────────────────────────────────────────────────────────────────────

@each_kind
def test_a_private_run_is_left_out_of_the_list_and_unknown_by_its_id(client, registry, kind, entity_type, target):
    run_id = registry.enqueue_run(kind, target, requested_by=ME)
    open_one = registry.enqueue_run(kind, {**target, "slug": "beta"}, requested_by=ME)
    private(registry, entity_type, "alpha")
    assert listed(client, OTHER) == [open_one]
    r, unknown = (client.get(f"/api/runs/{i}", headers=as_user(OTHER)) for i in (run_id, "no-such-run"))
    assert r.status_code == unknown.status_code == 404 and r.text.replace(run_id, "no-such-run") == unknown.text
    for user in (ME, OWNER):                                            # who asked, and whose investigation it is
        assert set(listed(client, user)) == {run_id, open_one}
        assert client.get(f"/api/runs/{run_id}", headers=as_user(user)).json()["id"] == run_id


def test_every_spelling_of_the_resource_is_asked(client, registry):
    run_id = registry.enqueue_run("scouting_scan", {"slug": "my_repo"}, requested_by=ME)
    private(registry, "repo", "my-repo")
    assert listed(client, OTHER) == [] and listed(client, ME) == [run_id]


def test_hidden_runs_are_taken_out_before_the_limit(client, registry):
    seen = [registry.enqueue_run("scouting_scan", {"slug": "beta"}, requested_by=ME, now=f"2026-12-01T00:00:0{i}")
            for i in range(3)]
    for i in range(30):                                                 # newer than all three
        registry.enqueue_run("scouting_scan", {"slug": "alpha"}, requested_by=ME, now=f"2026-12-02T00:00:{i:02d}")
    private(registry, "repo", "alpha")
    assert listed(client, OTHER, "?limit=2") == [seen[2], seen[1]]
    assert listed(client, OTHER, "?limit=50") == seen[::-1]
    assert listed(client, OTHER, "?limit=0") == []
    assert listed(client, OTHER, "?kind=reindex") == []


def test_when_what_is_private_cannot_be_read_a_run_is_hidden(client, registry, rule, monkeypatch, caplog):
    run_id = registry.enqueue_run("scouting_scan", {"slug": "alpha"}, requested_by=ME)
    no_resource = registry.enqueue_run("discovery_expand", {"org": "acme"}, requested_by=ME)

    def fail(self, *a):
        raise RuntimeError("alpha is dana's")

    monkeypatch.setattr(type(registry), "private_owner_for_entity", fail)
    assert listed(client, OTHER) == [no_resource]
    assert client.get(f"/api/runs/{run_id}", headers=as_user(OTHER)).status_code == 404
    assert cancel(client, run_id, OTHER).status_code == 404 and state(registry, run_id) == "queued"
    assert "dana" not in caplog.text
    assert run_id in listed(client, ME)


def test_a_run_whose_target_cannot_be_read_is_hidden_from_everyone_but_its_asker(registry):
    run = {"id": "r", "kind": "scouting_scan", "requested_by": ME, "target": "{not json"}
    who = {u: rr.Viewer(registry, CallerIdentity(user_id=u, egeria_token=None, auth_source="app-jwt")) for u in (ME, OTHER)}
    assert who[OTHER].hidden(run) and who[OTHER].cancel_refusal(run) == (404, "")
    assert not who[ME].hidden(run) and who[ME].cancel_refusal(run) is None


def test_every_kind_of_run_says_what_it_works_on():
    assert set(rr.RESOURCE_OF_KIND) == set(ProjectRegistry.RUN_KINDS)
