"""A repository's first index asks the start rule (`start_action`), as its refresh does, and a yes is taken back only by
the person who said it or by someone who may start work on that repository.

Decision (project owner, 2026-12-15): the same rule for the first index."""
from __future__ import annotations

import types

import pytest

from resource_explorer.a2a_auth import CallerIdentity, current_caller
from tests.test_first_index_consent import add, as_user, client, registry  # noqa: F401 - fixtures and helpers reused

ME, OTHER = "bob", "carol"
REASON = "zone draft does not grant bob attach to it in Egeria"


@pytest.fixture
def decide(monkeypatch):
    """Who may start work, by repository: every one but those in `refused`. `asked` is what the rule was asked."""
    got = types.SimpleNamespace(refused=set(), asked=[])

    def access(reg, entity_type, slug, write, **kw):
        got.asked.append((entity_type, slug, write))
        return types.SimpleNamespace(allowed=slug not in got.refused, reason="" if slug not in got.refused else REASON)

    monkeypatch.setattr("resource_explorer.workflows.curate.resource_access", access)
    return got


def _queue(client, *slugs, user=ME, **body):
    return client.post("/api/first-index/queue", headers=as_user(user), json={"slugs": list(slugs), **body})


def _runs(registry, **kw):
    return registry.list_runs(kind="first_index", **kw)


def _private(registry, slug, owner):
    reset = current_caller.set(CallerIdentity(user_id=owner, egeria_token=None, auth_source="app-jwt"))
    try:
        inv = registry.create_investigation("Her own", project_classification="PersonalProject")
        registry.add_working_set_member(registry.get_or_create_working_set(inv["slug"])["slug"], "repo", slug)
    finally:
        current_caller.reset(reset)
    assert registry.private_owner_for_entity("repo", slug) == owner


# ── saying yes ──────────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_permitted_person_is_asked_about_each_repository_and_queues_them(client, registry, decide):
    add(registry, "alpha"), add(registry, "beta")
    body = _queue(client, "alpha", "beta").json()
    assert [q["slug"] for q in body["queued"]] == ["alpha", "beta"] and body["refused"] == []
    assert decide.asked == [("repo", "alpha", "start_action"), ("repo", "beta", "start_action")]
    assert body["who_can"] == ""


def test_a_mixed_press_queues_the_permitted_and_names_the_rest(client, registry, decide):
    add(registry, "alpha"), add(registry, "beta")
    decide.refused = {"beta"}
    r = _queue(client, "alpha", "beta")
    body = r.json()
    assert r.status_code == 200 and [q["slug"] for q in body["queued"]] == ["alpha"]
    assert body["refused"] == [{"slug": "beta", "reason": REASON, "status": 403}]
    assert "ResourceExplorerCurators or ResourceExplorerAdmins" in body["who_can"]
    assert len(_runs(registry)) == 1


@pytest.mark.parametrize("slugs", [("alpha",), ("alpha", "beta")])
def test_every_repository_refused_is_a_403_and_queues_nothing(client, registry, decide, slugs):
    add(registry, "alpha"), add(registry, "beta")
    decide.refused = {"alpha", "beta"}
    r = _queue(client, *slugs, batch_id="b1", batch_total=2)
    assert r.status_code == 403
    assert REASON in r.json()["detail"] and "ResourceExplorerCurators or ResourceExplorerAdmins" in r.json()["detail"]
    assert _runs(registry) == [] and registry.get_activity("b1") is None


def test_todays_answers_come_first(client, registry, decide):
    """Already indexed, already waiting and unknown are said as before, to someone the rule refuses too."""
    add(registry, "done", collections=["done_python_code"]), add(registry, "alpha")
    _queue(client, "alpha")
    decide.refused = {"done", "alpha"}
    r = _queue(client, "done", "alpha", "nope")
    assert r.status_code == 200
    got = {x["slug"]: (x["status"], x["reason"]) for x in r.json()["refused"]}
    assert "already has an index of its own" in got["done"][1] and got["done"][0] == 409
    assert "already waiting" in got["alpha"][1]
    assert got["nope"] == (404, "Project 'nope' not found.")


@pytest.mark.parametrize("collections", [(), ("secret_python_code",)])
def test_a_repository_the_person_cannot_see_reads_as_an_unknown_one(client, registry, decide, collections):
    """In someone else's private investigation and refused: no reason, no state of it, nothing that says it exists."""
    add(registry, "secret", collections=collections)
    _private(registry, "secret", OTHER)
    decide.refused = {"secret"}
    r, unknown = _queue(client, "secret"), _queue(client, "nope")
    assert r.status_code == unknown.status_code
    assert r.text.replace("secret", "nope") == unknown.text
    assert _runs(registry) == []


def test_when_what_is_private_cannot_be_read_a_refused_repository_reads_as_unknown(client, registry, decide, monkeypatch):
    add(registry, "alpha")
    decide.refused = {"alpha"}

    def fail(self, *a):
        raise RuntimeError("no answer")

    monkeypatch.setattr(type(registry), "private_owner_for_entity", fail)
    assert _queue(client, "alpha").json()["refused"][0]["status"] == 404


def test_the_owner_of_the_private_investigation_gets_the_reason(client, registry, decide):
    add(registry, "secret")
    _private(registry, "secret", ME)
    decide.refused = {"secret"}
    assert REASON in _queue(client, "secret").json()["detail"]


# ── taking a yes back ───────────────────────────────────────────────────────────────────────────────────────────────

PATHS = ["/api/first-index/withdraw/{}", "/api/runs/{}/cancel"]


def _waiting(client, registry) -> str:
    add(registry, "alpha")
    return _queue(client, "alpha").json()["queued"][0]["run_id"]


@pytest.mark.parametrize("path", PATHS)
def test_a_person_takes_back_their_own_yes_whatever_the_rule_says(client, registry, decide, path):
    run_id = _waiting(client, registry)
    decide.refused = {"alpha"}
    assert client.post(path.format(run_id), headers=as_user(ME)).status_code == 200
    assert registry.get_run(run_id)["state"] == "cancelled"


@pytest.mark.parametrize("path", PATHS)
def test_someone_who_may_start_work_there_can_take_back_anothers(client, registry, decide, path):
    run_id = _waiting(client, registry)
    assert client.post(path.format(run_id), headers=as_user(OTHER)).status_code == 200


@pytest.mark.parametrize("path", PATHS)
def test_nobody_else_can_and_the_reply_does_not_say_whose_it_is(client, registry, decide, path):
    run_id = _waiting(client, registry)
    decide.refused = {"alpha"}
    r = client.post(path.format(run_id), headers=as_user(OTHER))
    assert r.status_code == 403 and "Only the person who said yes" in r.json()["detail"]
    assert ME not in r.json()["detail"].split() and registry.get_run(run_id)["state"] == "queued"


@pytest.mark.parametrize("path", PATHS)
def test_signed_out_takes_nothing_back(client, registry, decide, path):
    run_id = _waiting(client, registry)
    assert client.post(path.format(run_id)).status_code == 401
    assert registry.get_run(run_id)["state"] == "queued"


@pytest.mark.parametrize("path", PATHS)
def test_a_yes_for_a_repository_the_person_cannot_see_reads_as_no_run(client, registry, decide, path):
    run_id = _waiting(client, registry)
    _private(registry, "alpha", "dana")
    decide.refused = {"alpha"}
    r, unknown = (client.post(path.format(i), headers=as_user(OTHER)) for i in (run_id, "no-such-run"))
    assert r.status_code == unknown.status_code and r.text.replace(run_id, "no-such-run") == unknown.text
    assert registry.get_run(run_id)["state"] == "queued"


def _why_not(client, run_id):
    r = client.post(PATHS[0].format(run_id), headers=as_user(ME))
    return r.status_code, r.json()["detail"]


def test_a_yes_that_cannot_be_taken_back_says_what_became_of_it(client, registry, decide):
    run_id = _waiting(client, registry)
    registry.claim_next_run("h:1")
    assert _why_not(client, run_id) == (409, "It has already started indexing, and nothing interrupts that.")
    said = set()
    for state in ("succeeded", "failed", "cancelled"):
        registry.finish_run(run_id, state)
        status, words = _why_not(client, run_id)
        assert status == 409 and "already started" not in words
        said.add(words)
    assert len(said) == 3
    assert _why_not(client, "no-such-run") == (404, "No such first index.")
