"""What chat proposes, a person confirms: the proposal, the press, and what a press may not do.

The tools are driven through the agent framework's own dispatch, the presses through the web route as a signed-in person.
Nothing here asks a model or reaches Egeria.
"""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from unittest import mock

import pytest
from fastapi.testclient import TestClient

from resource_explorer import chat_proposals
from resource_explorer.a2a_auth import CallerIdentity, current_caller
from resource_explorer.journal import PROPOSAL_WORDS, Journal
from resource_explorer.registry import Project, ProjectRegistry
from resource_explorer.rfas import flatten_rfas
from resource_explorer.run_rights import Viewer
from resource_explorer.work_lists import WorkLists
from tests.test_run_rights import as_user, private

QUESTION, ANSWER = "Who maintains it?", "alice, with 120 commits"
ANN, BEN = "ann", "ben"


@contextmanager
def _as(person: str):
    token = current_caller.set(CallerIdentity(user_id=person, egeria_token="", auth_source="app-jwt") if person else None)
    try:
        yield
    finally:
        current_caller.reset(token)


@pytest.fixture
def registry(tmp_path, monkeypatch):
    r = ProjectRegistry(db_path=str(tmp_path / "t.db"))
    r.add(Project(slug="repo-a", display_name="Repo A", github_url="https://github.com/x/a", description=""))
    r.add(Project(slug="repo-b", display_name="Repo B", github_url="https://github.com/x/b", description=""))
    monkeypatch.setattr(ProjectRegistry, "__init__",
                        lambda self, db_path=None, database_url=None: self.__dict__.update(r.__dict__))
    return r


@pytest.fixture
def client(registry):
    from resource_explorer.web.app import app

    return TestClient(app)


def _press(client, proposal, which="add", person=ANN):
    return client.post(f"/api/chat-proposals/{proposal['id']}/{which}", headers=as_user(person) if person else {}, json={})


def _dispatch(tool, args):
    async def go():
        return (await tool.run(args)).get_text_content()

    return asyncio.run(go())


def _ask(registry, calls, *, person=ANN, session="s1", investigation="", work_list=None, query="look into it", answer="Done."):
    """One chat turn, as the route runs it, in which the model makes `calls` ([(tool name, arguments)]). Returns the
    proposals for the pane."""
    from resource_explorer.agents.conversation_agent import ConversationAgent
    from resource_explorer.web.routes.query import _persist_turn

    agent = ConversationAgent(resource_slug=None)
    agent.session_id, agent.investigation = session, investigation

    def model(prompt):
        tools = {t.name: t for t in agent.tools()}
        for name, args in calls:
            try:
                _dispatch(tools[name], args)
            except Exception:                 # noqa: BLE001 - a call the framework refuses is a call that did nothing
                pass
        return answer

    log: dict = {}
    with _as(person), mock.patch.object(ConversationAgent, "_run_persistent", side_effect=model), \
         mock.patch.object(ConversationAgent, "_handle_work_list", lambda self, q, *a: model(q)):
        text = agent.handle(query, turn_log=log, work_list=work_list)
        return chat_proposals.keep(log["drafts"], _persist_turn(session, query, text, None))


def _rfa(slug="repo-a", summary="No licence", detail="Add a LICENSE file.", **more):
    return "create_rfa_from_finding", {"resource_slug": slug, "summary": summary, "detail": detail,
                                       "analysis_name": "licence", **more}


def _rfas(registry):
    return [r for r in flatten_rfas(registry) if r["from_chat"]]


def _earlier_turn(registry, person=ANN, session="s1"):
    registry.append_turn(session, "user", QUESTION, "repo_a", user_id=person)
    return registry.append_turn(session, "assistant", ANSWER, "repo_a", user_id=person)


def _investigation(registry):
    with _as(ANN):
        return registry.create_investigation("Licences")["slug"]


# ── a tool call writes nothing ────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("more", [{}, {"confirm": True}, {"confirm": "true"}])
def test_a_request_tool_call_only_proposes(registry, more):
    _ask(registry, [_rfa(**more)])
    assert _rfas(registry) == [] and registry.list_activity(operation="rfa") == []


@pytest.mark.parametrize("args", [{}, {"confirm": True}, {"confirm": True, "note": "n"}])
def test_a_journal_tool_call_only_proposes(registry, args):
    slug = _investigation(registry)
    _earlier_turn(registry)
    _ask(registry, [("write_journal", args)], investigation=slug)
    assert Journal(registry).entries("investigation", slug) == []


# ── the press ─────────────────────────────────────────────────────────────────────────────────────────────────

def test_add_files_the_text_that_was_shown_and_names_who_confirmed(registry, client):
    [p] = _ask(registry, [_rfa()])
    assert (p["kind"], p["state"], p["cannot"], p["entity_name"]) == ("rfa", "open", "", "Repo A") and p["made_at"]
    r = _press(client, p)
    assert r.status_code == 200 and r.json()["written"] is True and r.json()["state"] == "added"
    [row] = _rfas(registry)
    assert (row["summary"], row["entity_slug"], row["analysis_name"], row["status"]) == ("No licence", "repo_a", "licence", "local")
    assert row["confirmed_by"] == ANN and row["entry_id"] == r.json()["result_id"]
    entry = registry.list_activity(operation="rfa")[0]
    assert entry["detail"] == p["detail"] == "Add a LICENSE file." and entry["actor"] == ANN


def test_the_press_carries_no_text(registry, client):
    [p] = _ask(registry, [_rfa()])
    client.post(f"/api/chat-proposals/{p['id']}/add", headers=as_user(ANN),
                json={"summary": "OTHER", "resource_slug": "repo-b", "owner": BEN})
    assert [(r["summary"], r["entity_slug"]) for r in _rfas(registry)] == [("No licence", "repo_a")]


@pytest.mark.parametrize("query,calls", [("save this to the journal", []), ("keep that for me", [("write_journal", {})])])
def test_a_journal_entry_has_the_same_box_however_it_was_asked_for(registry, client, query, calls):
    slug = _investigation(registry)
    about = _earlier_turn(registry)
    [p] = _ask(registry, calls, investigation=slug, query=query)
    assert (p["kind"], p["exchange_id"], p["investigation_name"]) == ("journal", about, "Licences")
    assert _press(client, p).json()["written"] is True
    [entry] = Journal(registry).entries("investigation", slug)
    assert entry["body"] == p["body"] and QUESTION in entry["body"] and entry["author"] == ANN


def _this(registry, slug):
    """The turn "save this to the journal" would add now."""
    [p] = _ask(registry, [], investigation=slug, query="save this to the journal", answer="unused")
    return p["exchange_id"]


def _newest(registry):
    return registry.load_exchanges("s1", user_id=ANN)[0]["exchange_id"]


def _control(client, slug, exchange_id):
    return client.post(f"/api/journal/investigation/{slug}/turn", headers=as_user(ANN),
                       json={"session_id": "s1", "exchange_id": exchange_id})


def test_a_question_asked_right_after_a_proposal_can_be_added_both_ways(registry, client):
    slug = _investigation(registry)
    first = _earlier_turn(registry)
    assert _this(registry, slug) == first
    _ask(registry, [], query="Which tests fail?", answer="Three of them.")
    second = _newest(registry)
    assert _control(client, slug, second).status_code == 200
    assert _this(registry, slug) == second


@pytest.mark.parametrize("reply", ["yes", "Yes, please.", "ok, add it", "no thanks", "Not now"])
def test_a_typed_reply_to_a_proposal_is_still_not_the_turn_to_add(registry, client, reply):
    slug = _investigation(registry)
    first = _earlier_turn(registry)
    _this(registry, slug)
    _ask(registry, [], query=reply, answer="Press Add for that.")
    assert _control(client, slug, _newest(registry)).status_code == 422
    assert _this(registry, slug) == first


def test_an_answer_that_also_came_with_a_proposal_can_itself_be_added(registry, client):
    slug = _investigation(registry)
    _earlier_turn(registry)
    _ask(registry, [("write_journal", {})], investigation=slug, query="Which tests fail? And keep the last one.", answer="Three of them.")
    turn = _newest(registry)
    assert _control(client, slug, turn).status_code == 200
    assert _this(registry, slug) == turn


def test_a_second_press_writes_nothing_more(registry, client):
    [p] = _ask(registry, [_rfa()])
    first, second = _press(client, p).json(), _press(client, p)
    assert second.status_code == 200
    assert second.json() == {"state": "added", "written": False, "result_id": first["result_id"], "words": ""}
    assert _press(client, p, "close").json()["state"] == "added", "one already added is not closed"
    assert len(_rfas(registry)) == 1


def test_not_now_then_add_from_an_old_tab(registry, client):
    [p] = _ask(registry, [_rfa()])
    assert _press(client, p, "close").json()["state"] == "closed"
    late = _press(client, p).json()
    assert (late["state"], late["written"]) == ("closed", False) and "Not now was chosen" in late["words"]
    assert _rfas(registry) == []


def test_only_the_person_it_was_made_for(registry, client):
    [p] = _ask(registry, [_rfa()])
    for which in ("add", "close"):
        assert _press(client, p, which, person=BEN).status_code == 404
        assert _press(client, p, which, person="").status_code == 401
        assert _press(client, {"id": "no-such"}, which).json() == _press(client, p, which, person=BEN).json()
    assert _rfas(registry) == []
    assert _press(client, p).json()["written"] is True, "and it is still theirs to answer"


def test_a_decision_is_recorded_for_each_answer_and_none_for_a_repeat(registry, client):
    a, b = _ask(registry, [_rfa(), _rfa(summary="No tests")])
    for _ in range(2):
        _press(client, a)
        _press(client, b, "close")
    with registry._conn() as conn:
        rows = [dict(r) for r in conn.execute("SELECT kind, action, actor FROM decisions ORDER BY action").fetchall()]
    assert [(r["kind"], r["action"], r["actor"]) for r in rows] == [("proposal", "confirm", ANN), ("proposal", "not_now", ANN)]


# ── every check again at the press ────────────────────────────────────────────────────────────────────────────

def _refused(client, p, words):
    r = _press(client, p)
    assert r.status_code == 409 and words in r.json()["detail"], r.text


def test_a_request_filed_meanwhile_is_not_filed_twice(registry, client):
    [p], [q] = _ask(registry, [_rfa()]), _ask(registry, [_rfa(summary="no LICENCE")], person=BEN, session="s2")
    assert _press(client, p).json()["written"] is True
    r = _press(client, q, person=BEN)
    assert r.status_code == 409 and "already exists" in r.json()["detail"]
    assert len(_rfas(registry)) == 1


def test_a_refused_press_leaves_the_proposal_open(registry, client):
    [p], [q] = _ask(registry, [_rfa()]), _ask(registry, [_rfa()], person=BEN, session="s2")
    _press(client, q, person=BEN)
    _refused(client, p, "already exists")
    [row] = _rfas(registry)
    registry.upsert_rfa_action(rfa_id=row["id"], entry_id=row["entry_id"], annotation_index=0,
                               status="completed", activity_status="completed")
    assert _press(client, p).json()["written"] is True


def test_a_resource_that_has_become_private_to_someone_else(registry, client):
    [p] = _ask(registry, [_rfa()])
    private(registry, "repo", "repo-a", owner=BEN)
    with _as(ANN):
        assert not Viewer(registry, current_caller.get()).may_see_row({"entity_type": "repo", "entity_slug": "repo_a"})
    _refused(client, p, "not a registered")
    assert _rfas(registry) == []


def test_an_investigation_the_person_can_no_longer_see(registry, client):
    slug = _investigation(registry)
    _earlier_turn(registry)
    [p] = _ask(registry, [("write_journal", {})], investigation=slug)
    with registry._conn() as conn:
        conn.execute("UPDATE investigations SET created_by = ?, visibility = 'creator-only' WHERE slug = ?", (BEN, slug))
    with _as(ANN):
        assert registry.get_investigation(slug, user_id=ANN) is None      # control
    _refused(client, p, "no longer there for you")
    assert Journal(registry).entries("investigation", slug) == []


def test_a_journal_turn_added_meanwhile_by_its_own_control(registry, client):
    slug = _investigation(registry)
    about = _earlier_turn(registry)
    [p] = _ask(registry, [("write_journal", {})], investigation=slug)
    r = client.post(f"/api/journal/investigation/{slug}/turn", headers=as_user(ANN),
                    json={"session_id": "s1", "exchange_id": about, "confirm": True})
    assert r.json()["written"] is True, r.text
    _refused(client, p, "Already in the investigation journal")
    assert len(Journal(registry).entries("investigation", slug)) == 1


def test_a_member_taken_off_the_work_list_meanwhile(registry, client):
    from resource_explorer.work_list_chat import list_scope

    lists = WorkLists(registry)
    slug = lists.create("Trial", ["repo-a", "repo-b"], entity_type="repo", created_by=ANN)["slug"]
    a, b = _ask(registry, [_rfa(), _rfa("repo-b")], work_list=list_scope(slug, registry))
    assert _press(client, a).json()["written"] is True, "a member still on the list is filed"
    lists.remove_member(slug, "repo-b", entity_type="repo")
    _refused(client, b, "is not on the work list")
    assert len(_rfas(registry)) == 1


def test_a_proposal_goes_with_its_chat_turn(registry, client):
    [p] = _ask(registry, [_rfa()])
    with registry._conn() as conn:
        conn.execute("DELETE FROM conversation_history WHERE session_id = 's1'")
        assert conn.execute("SELECT COUNT(*) FROM chat_proposals").fetchone()[0] == 0
    assert _press(client, p).status_code == 404 and _rfas(registry) == []


# ── what cannot be kept, and where there is no button ─────────────────────────────────────────────────────────

def test_signed_out_or_unstored_it_is_shown_with_why_it_cannot_be_added(registry):
    [p] = _ask(registry, [_rfa()], person="")
    assert p["id"] is None and "Sign in" in p["cannot"] and p["summary"] == "No licence"
    with _as(ANN):
        [q] = chat_proposals.keep([{"kind": "rfa", "shown": {"summary": "x"}}], None, registry=registry)
    assert q["id"] is None and "not stored" in q["cannot"]


def test_the_stream_and_the_plain_answer_carry_the_proposals(registry, client):
    import json

    from resource_explorer.agents.conversation_agent import ConversationAgent

    def handle(self, query, **kw):
        kw["turn_log"]["drafts"] = [{"kind": "rfa", "key": ["repo_a", "x"], "kept": {"asked": "repo-a", "work_list": ""}, "shown": {
            "resource_slug": "repo_a", "entity_type": "repo", "entity_name": "Repo A", "summary": query, "detail": "", "analysis_name": "x"}}]
        return "ok"

    body = {"query": "one", "session_id": "s7"}
    with mock.patch.object(ConversationAgent, "handle", handle):
        plain = client.post("/api/query/", json=body, headers=as_user(ANN)).json()
        stream = client.post("/api/query/stream", json={**body, "query": "two"}, headers=as_user(ANN)).text
    done = json.loads(stream.strip().split("data: ")[-1])
    for [p], words in ((plain["proposals"], "one"), (done["proposals"], "two")):
        assert p["summary"] == words and _press(client, p).json()["written"] is True


def test_a_terminal_chat_shows_it_and_says_nothing_was_saved(registry, monkeypatch):
    from resource_explorer.agents.conversation_agent import ConversationAgent
    from resource_explorer.cli.interactive import InteractiveSession

    said = iter(["look into it", "exit"])
    monkeypatch.setattr("resource_explorer.cli.interactive.Prompt.ask", lambda *a, **k: next(said))
    monkeypatch.setattr("resource_explorer.observability.feedback_collector.FeedbackCollector.prompt_and_collect", lambda *a: None)
    session = InteractiveSession(resource_slug="repo-a")

    def model(self, prompt):
        name, args = _rfa(summary="No [bold]licence[/bold]", confirm=True)
        _dispatch({t.name: t for t in self.tools()}[name], {k: v for k, v in args.items() if k != "confirm"})
        return "Here it is."

    with mock.patch.object(ConversationAgent, "_run_persistent", model), session.console.capture() as out:
        session.run()
    text = " ".join(out.get().split())
    assert "Proposed request for action on repo Repo A: No [bold]licence[/bold]" in text
    assert "Nothing was saved." in text and "press Add" in text
    assert registry.list_activity(operation="rfa") == []
    with registry._conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM chat_proposals").fetchone()[0] == 0


def test_an_older_request_from_chat_is_told_apart_from_the_others(registry):
    from resource_explorer.activity_logger import log_rfa

    log_rfa(registry, "repo", "repo_a", "Repo A", "local", "older, from chat")
    log_rfa(registry, "repo", "repo_a", "Repo A", "pending", "from a schedule")
    log_rfa(registry, "filesystem", "f", "F", "local", "from a finding", items=[{"type": "filesystem", "slug": "f"}],
            extra={"finding_key": "k"})
    assert {r["summary"]: (r["from_chat"], r["confirmed_by"]) for r in flatten_rfas(registry)} == {
        "older, from chat": (True, ""), "from a schedule": (False, ""), "from a finding": (False, "")}


# ── two at once ───────────────────────────────────────────────────────────────────────────────────────────────

def _at_once(registry, ids, *, locked=True):
    """Press Add on each of `ids` together. `locked` False leaves out this process's own lock, as two processes would."""
    import contextlib
    import threading

    gate = threading.Barrier(len(ids))

    def press(pid):
        with _as(ANN):
            gate.wait()
            try:
                return chat_proposals.add(registry, pid, ANN, Viewer(registry, current_caller.get()))["written"]
            except chat_proposals.ProposalRefused:
                return False

    lock = contextlib.nullcontext() if locked else mock.patch("resource_explorer.journal.ONE_WRITE_AT_A_TIME", contextlib.nullcontext())
    with lock, ThreadPoolExecutor(len(ids)) as ex:
        return sorted(ex.map(press, ids))


def test_two_presses_at_once_write_one_record(registry):
    [p] = _ask(registry, [_rfa()])
    assert _at_once(registry, [p["id"]] * 4) == [False, False, False, True]
    assert len(_rfas(registry)) == 1


def test_two_proposals_of_the_same_thing_pressed_at_once_write_one_record(registry):
    ids = [_ask(registry, [_rfa()], session=f"s{i}")[0]["id"] for i in range(3)]
    assert _at_once(registry, ids) == [False, False, True]
    assert len(_rfas(registry)) == 1


@pytest.mark.requires_pgvector
def test_on_postgres_two_processes_pressing_at_once_write_one_record_and_the_turn_takes_it_away(pg_registry, monkeypatch):
    r = pg_registry
    if r.get("chat_prop_repo") is None:
        r.add(Project(slug="chat_prop_repo", display_name="Chat proposals", github_url="https://github.com/x/cp", description=""))
    monkeypatch.setattr(ProjectRegistry, "__init__",
                        lambda self, db_path=None, database_url=None: self.__dict__.update(r.__dict__))
    try:
        [p] = _ask(r, [_rfa("chat_prop_repo")], session="cp1")
        assert _at_once(r, [p["id"]] * 4, locked=False) == [False, False, False, True]
        assert len([x for x in _rfas(r) if x["entity_slug"] == "chat_prop_repo"]) == 1
        with r._conn() as conn:
            conn.execute("DELETE FROM conversation_history WHERE session_id = 'cp1'")
            assert conn.execute("SELECT COUNT(*) FROM chat_proposals WHERE id = ?", (p["id"],)).fetchone()[0] == 0
    finally:
        r.remove("chat_prop_repo")
