"""A chat session's resource follows every request, "none" included (header/chat PR 1).

While a work list is open the page sends questions with no resource. The session agent used to keep the resource it
last had (`_get_or_create_session` only overwrote it when one was sent), so the answer was still compiled for the last
resource selected: the same wrong answer the header fix removes, from the server side.
"""
from __future__ import annotations

from unittest.mock import patch

import pytest

from resource_explorer.web.routes import query as query_routes


@pytest.fixture(autouse=True)
def _no_sessions():
    query_routes._sessions.clear()
    with patch("resource_explorer.registry.ProjectRegistry") as reg:
        reg.return_value.load_turns.return_value = []
        yield
    query_routes._sessions.clear()


def test_a_request_with_no_resource_clears_the_sessions_resource():
    agent = query_routes._get_or_create_session("s1", "alpha_repo", "repo")
    assert agent.resource_slug == "alpha_repo"
    again = query_routes._get_or_create_session("s1", None, "repo")
    assert again is agent, "the same conversation: its memory stays"
    assert agent.resource_slug is None


def test_a_request_naming_a_resource_still_moves_the_session_to_it():
    agent = query_routes._get_or_create_session("s2", "alpha_repo", "repo")
    query_routes._get_or_create_session("s2", "orders_db", "database")
    assert (agent.resource_slug, agent.resource_type) == ("orders_db", "database")


def test_no_resource_reaches_handle_as_no_resource(monkeypatch):
    """handle() falls back to the agent's own resource: with it cleared, a question naming none compiles nothing."""
    agent = query_routes._get_or_create_session("s3", "alpha_repo", "repo")
    query_routes._get_or_create_session("s3", None, "repo")
    compiled_for = []
    monkeypatch.setattr(type(agent), "_compiled_evidence",
                        lambda self, q, slug, p, resource_type="repo": compiled_for.append(slug) or [])
    monkeypatch.setattr(type(agent), "_infer_project_slug", lambda self, q: None)
    monkeypatch.setattr(type(agent), "_run_persistent", lambda self, prompt: "an answer")
    assert agent.handle("what is in these?", resource_slug=None, resource_type="repo") == "an answer"
    assert compiled_for == []
