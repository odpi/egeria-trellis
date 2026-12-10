"""Chat scoped to a work list (header/chat PR 2; the project owner's decision, 2026-12-10: "Yes, split, 8 and 50").

The list is stored for real (WorkLists over a SQLite registry); the compile and the model are stubbed at their seams,
so what is asserted is what the question was scoped to, what the prompt says, and what the answer reports as read.
Names are SYNTHETIC.
"""
from __future__ import annotations

import json
from typing import ClassVar

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from resource_explorer import work_list_chat as wlc
from resource_explorer.registry import ProjectRegistry
from resource_explorer.work_lists import WorkLists


@pytest.fixture
def registry(tmp_path):
    return ProjectRegistry(db_path=str(tmp_path / "wl-chat.db"))


def _make(registry, members, name="Trial list", slug="trial-list"):
    WorkLists(registry).create(name, members, slug=slug)
    return slug


def _members(n, kind="database", prefix="db"):
    return [{"entity_slug": f"{prefix}-{i:02d}", "entity_type": kind} for i in range(n)]


# ── the scope: 8 read, 50 named, the rest counted, datasets named only ─────────────────────────────────────────────

def test_the_first_8_are_read_50_named_and_the_rest_counted(registry):
    slug = _make(registry, _members(60))
    scope = wlc.list_scope(slug, registry)
    assert [m["entity_slug"] for m in scope.chosen] == [f"db-{i:02d}" for i in range(8)]
    assert len(scope.not_read) == 52 and len(scope.named) == 50 and scope.more == 10
    lines = "\n".join(wlc.prompt_lines(scope))
    assert "Work list: Trial list (60 members: 60 databases)." in lines
    assert "- db-49 (database)" in lines and "db-50 (database)" not in lines
    assert "- and 10 more, not named here." in lines
    # Nothing is said read before the compile has run.
    assert "Stored results" not in lines and "Not read" not in lines


def test_a_dataset_is_named_and_never_compiled_as_a_repository(registry):
    slug = _make(registry, [{"entity_slug": "trial-dataset", "entity_type": "open_data"}])
    scope = wlc.list_scope(slug, registry)
    assert scope.chosen == [] and scope.scope_words() == "1 dataset"
    assert "Datasets (trial-dataset): no stored evidence for datasets yet." in wlc.read_sentence(wlc.outcome(scope))
    assert wlc.compile_evidence(registry, scope, "q", budget=4000) is None


def test_mixed_kinds_read_only_compilable_members_and_say_the_kinds(registry):
    slug = _make(registry, [*_members(2, "repo", "repo"), {"entity_slug": "trial-dataset", "entity_type": "open_data"},
                            *_members(1, "filesystem", "fs")])
    scope = wlc.list_scope(slug, registry)
    # The list's own order (members added together come back by kind, then slug): the first compilable ones are read.
    assert [m["entity_slug"] for m in scope.chosen] == ["fs-00", "repo-00", "repo-01"]
    assert scope.scope_words() == "1 file system, 1 dataset, 2 repositories"


def test_an_unknown_list_is_none(registry):
    assert wlc.list_scope("no-such-list", registry) is None


# ── the guard on writes ────────────────────────────────────────────────────────────────────────────────────────────

def test_an_rfa_from_a_list_chat_names_one_member_never_the_list_or_an_outsider(registry):
    scope = wlc.list_scope(_make(registry, _members(2)), registry)
    assert wlc.refusal_for_rfa("db-01", scope) == ""
    assert "never the list" in wlc.refusal_for_rfa("trial-list", scope)
    assert "never the list" in wlc.refusal_for_rfa("", scope)
    assert "not on the work list Trial list" in wlc.refusal_for_rfa("someone-else", scope)
    assert wlc.refusal_for_rfa("someone-else", None) == "", "outside a list chat nothing is refused"


def _dispatch(tool, args):
    """Run a tool the way the agent framework does (`Tool.run`), on a fresh thread with its own event loop and no
    context copied from the caller: a guard that leaned on ambient per-turn state would fail open here."""
    import asyncio
    from concurrent.futures import ThreadPoolExecutor

    async def go():
        return (await tool.run(args)).get_text_content()

    with ThreadPoolExecutor(1) as ex:
        return ex.submit(asyncio.run, go()).result()


def test_the_agents_own_rfa_tool_refuses_off_list_through_real_dispatch(registry, monkeypatch):
    from resource_explorer.agents import rfa_tools
    from resource_explorer.agents.conversation_agent import ConversationAgent

    written = []
    monkeypatch.setattr("resource_explorer.activity_logger.log_rfa", lambda *a, **k: written.append((a, k)))
    agent = ConversationAgent(resource_slug=None)
    [rfa] = [t for t in agent.tools() if t.name == "create_rfa_from_finding"]
    assert rfa is not rfa_tools.create_rfa_from_finding, "the agent's RFA tool is its own, bound to the agent"
    agent._turn_work_list = wlc.list_scope(_make(registry, _members(2)), registry)
    out = _dispatch(rfa, {"resource_slug": "someone-else", "summary": "a gap", "confirm": True})
    assert "not on the work list Trial list" in out
    out = _dispatch(rfa, {"resource_slug": "trial-list", "summary": "a gap", "confirm": True})
    assert "never the list" in out
    assert written == []
    # The next turn has no list: the same tool no longer refuses on list grounds.
    agent._turn_work_list = None
    assert "work list" not in _dispatch(rfa, {"resource_slug": "someone-else", "summary": "a gap"})


# ── the agent: the prompt is about the list; nothing is inferred from the question ─────────────────────────────────

def _agent(registry, monkeypatch, prompts, compiled_text="EVIDENCE", packed_into=("db_00", "db_01", "db_02")):
    from resource_explorer.agents.conversation_agent import ConversationAgent

    agent = ConversationAgent(resource_slug=None)
    agent.registry = registry
    monkeypatch.setattr(ConversationAgent, "_run_persistent", lambda self, p: prompts.append(p) or "an answer")
    monkeypatch.setattr(ConversationAgent, "_infer_project_slug",
                        lambda self, q: pytest.fail("a list chat infers no resource from the question"))

    class _C:
        text, derivation, compile_id = compiled_text, {}, "c1"
        manifest: ClassVar[dict] = {"gaps": [], "packed": [{"key": "schema", "resource_slug": s} for s in packed_into]}

    calls = []
    monkeypatch.setattr(wlc, "compile_evidence", lambda reg, scope, q, **k: calls.append([m["entity_slug"] for m in scope.chosen]) or _C())
    return agent, calls


def test_the_agent_answers_about_the_list_with_the_members_evidence(registry, monkeypatch):
    slug = _make(registry, _members(3))
    prompts = []
    agent, calls = _agent(registry, monkeypatch, prompts, packed_into=("db_00", "db_01", "db_02"))
    out = agent.handle("which of these is biggest?", resource_slug=None, work_list=wlc.list_scope(slug, registry))
    assert out == "an answer" and calls == [["db-00", "db-01", "db-02"]]
    assert "Work list: Trial list" in prompts[0] and "EVIDENCE" in prompts[0]
    assert "Stored results in this prompt for: db-00, db-01, db-02." in prompts[0]
    assert prompts[0].rstrip().endswith("Question: which of these is biggest?")
    assert agent.work_list_read["read"] == ["db-00", "db-01", "db-02"] and agent._last_compiled is not None
    assert agent._turn_work_list is not None
    # The next turn with no list clears it:
    monkeypatch.setattr(type(agent), "_infer_project_slug", lambda self, q: None)
    monkeypatch.setattr(type(agent), "_compiled_evidence", lambda self, *a, **k: [])
    agent.handle("and now?", resource_slug=None)
    assert agent._turn_work_list is None and agent.work_list_read is None


def test_a_failed_compile_is_said_and_nothing_is_claimed_read(registry, monkeypatch):
    slug = _make(registry, _members(2))
    prompts = []
    agent, _ = _agent(registry, monkeypatch, prompts)

    def boom(*a, **k):
        raise RuntimeError("store down")

    monkeypatch.setattr(wlc, "compile_evidence", boom)
    agent.handle("what are these?", resource_slug=None, work_list=wlc.list_scope(slug, registry))
    assert "could not be read (RuntimeError: store down)" in prompts[0]
    assert "Stored results in this prompt" not in prompts[0]
    o = agent.work_list_read
    assert o["read"] == [] and o["no_results"] == [] and o["not_read"] == ["db-00", "db-01"]
    assert o["compile_failed"] == "RuntimeError: store down"



def test_an_agent_failure_answers_from_search_and_claims_no_member_was_read(registry, monkeypatch):
    from resource_explorer.agents.conversation_agent import ConversationAgent

    slug = _make(registry, _members(2))
    agent, _ = _agent(registry, monkeypatch, [])

    def fail(self, p):
        raise RuntimeError("model gone")

    class _Rag:
        def query(self, q, resource_slug=None):
            assert resource_slug is None
            return "from search"

    monkeypatch.setattr(ConversationAgent, "_run_persistent", fail)
    agent._rag = _Rag()
    out = agent.handle("what are these?", resource_slug=None, work_list=wlc.list_scope(slug, registry))
    assert out == "from search"
    assert agent.work_list_read["read"] == [] and agent.work_list_read["not_read"] == ["db-00", "db-01"]
    assert agent.work_list_read["compile_failed"].startswith("the chat agent failed (RuntimeError)")


def test_read_is_what_went_in_and_compiled_with_nothing_stored_is_said_apart(registry, monkeypatch):
    slug = _make(registry, _members(3))
    prompts = []
    # Stamped as the compile stamps it (ProjectRegistry._normalize_slug): "db-01" comes back as "db_01".
    agent, _ = _agent(registry, monkeypatch, prompts, packed_into=("db_01",))
    agent.handle("what are these?", resource_slug=None, work_list=wlc.list_scope(slug, registry))
    o = agent.work_list_read
    assert o["read"] == ["db-01"] and o["no_results"] == ["db-00", "db-02"]
    assert "Stored results in this prompt for: db-01." in prompts[0]
    assert "Compiled, with no stored results: db-00, db-02." in prompts[0]


@pytest.mark.parametrize("case", ["empty_text", "returns_none", "evidence_off"])
def test_nothing_is_claimed_read_when_nothing_went_in(registry, monkeypatch, case):
    slug = _make(registry, _members(2))
    prompts = []
    agent, _ = _agent(registry, monkeypatch, prompts, compiled_text="" if case == "empty_text" else "EVIDENCE")
    if case == "returns_none":
        monkeypatch.setattr(wlc, "compile_evidence", lambda *a, **k: None)
    if case == "evidence_off":
        agent.compiled_evidence = False
        monkeypatch.setattr(wlc, "compile_evidence", lambda *a, **k: pytest.fail("evidence is off: nothing compiles"))
    agent.handle("what are these?", resource_slug=None, work_list=wlc.list_scope(slug, registry))
    o = agent.work_list_read
    assert o["read"] == []
    assert "Stored results in this prompt for" not in prompts[0]
    assert "No member's stored results are in this prompt" in prompts[0]
    assert o["evidence_off"] is (case == "evidence_off")
    if case == "evidence_off":
        assert o["not_read"] == ["db-00", "db-01"] and "compiled evidence is off" in prompts[0]
    elif case == "empty_text":
        assert o["no_results"] == ["db-00", "db-01"] and o["not_read"] == []   # compiled, nothing in it
    else:
        assert o["no_results"] == [] and o["not_read"] == ["db-00", "db-01"]   # nothing compiled

# ── the route ──────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def client(registry, monkeypatch):
    from resource_explorer.web.routes import query as query_routes

    seen = {}

    class _Agent:
        work_list_read: ClassVar[dict] = {"slug": "trial-list", "read": ["db-00"]}

        def handle(self, q, **kw):
            seen.update(kw)
            return "listed"

    monkeypatch.setattr(query_routes, "_ephemeral_session", lambda slug, kind=None: seen.update(session_slug=slug) or _Agent())
    monkeypatch.setattr(query_routes, "_log_chat_query", lambda *a, **k: None)
    monkeypatch.setattr(query_routes, "_compiled_payload", lambda a: None)
    monkeypatch.setattr(query_routes, "_named_resource_check",
                        lambda *a, **k: pytest.fail("a list chat checks no single resource"))
    monkeypatch.setattr(wlc, "list_scope", lambda s, reg=None: wlc.ListScope(s, "Trial list", _members(1)) if s == "trial-list" else None)
    app = FastAPI()
    app.include_router(query_routes.router, prefix="/api/query")
    return TestClient(app), seen


def _stream(c, body):
    r = c.post("/api/query/stream", json=body)
    assert r.status_code == 200
    events = [json.loads(line[6:]) for line in r.text.split("\n\n") if line.startswith("data: ")]
    return [e for e in events if e["t"] == "chunk"], next(e for e in events if e["t"] == "done")


def test_the_stream_scopes_to_the_list_and_ignores_a_stale_resource(client):
    c, seen = client
    _chunks, done = _stream(c, {"query": "what is here?", "project_slug": "db-old", "work_list_slug": "trial-list"})
    assert seen["session_slug"] is None and seen["resource_slug"] is None
    assert seen["work_list"].slug == "trial-list"
    assert done["work_list"] == {"slug": "trial-list", "read": ["db-00"]}
    assert "alias_suggestion" not in done


def test_an_unknown_list_is_said_and_nothing_is_asked(client):
    c, seen = client
    _chunks, done = _stream(c, {"query": "what is here?", "work_list_slug": "gone"})
    assert done["work_list_error"].startswith("The work list gone was not found")
    assert "resource_slug" not in seen
