"""The chat's journal tool: propose the LAST chat turn as an entry in the open investigation's journal.

It writes nothing. The proposal is shown under the answer and a person confirms it (``chat_proposals``), which ends in
``journal.write_turn_entry``, the same function the pane's per-turn control reaches through
``POST /api/journal/investigation/{slug}/turn``, so the two ways in cannot produce different rows for the same turn.

The entry is derived from the turn, never from what the model says about it: "this" is the last exchange of the
session, read from the stored conversation, so the tool takes no argument a small model could paraphrase into. Only the
in-app chat gets this tool (``BaseExplorerAgent.allow_writes``).
"""
from __future__ import annotations

from contextvars import ContextVar

from beeai_framework.tools import tool

from resource_explorer.journal import (  # noqa: F401  (re-exported: the conversation agent and the tests import them here)
    ALREADY_WORDS, JOURNAL_VERB, NO_EARLIER_ANSWER, NO_INVESTIGATION, PROPOSAL_WORDS, SERVICE_ANSWERS,
    derive_turn_entry, find_turn_entry, is_journal_request, last_turn_exchange, turn_key,
)

#: Where the tool finds the session and the open investigation. Set by the conversation agent at the start of a
#: turn; a ContextVar rather than a tool argument because the model must not choose either.
_context: ContextVar[dict] = ContextVar("_journal_context", default={})
#: The proposals made this turn (`chat_proposals`). The agent's own list, not a value: BeeAI runs tools in child tasks whose
#: own `set` would not reach the caller, but an append to this one list does (same shape as tools._turn_facts).
_drafts: ContextVar[list | None] = ContextVar("_journal_drafts", default=None)


def set_journal_context(session_id: str | None, investigation: str | None, drafts: list | None = None) -> None:
    _context.set({"session_id": session_id or "", "investigation": (investigation or "").strip()})
    _drafts.set([] if drafts is None else drafts)


def turn_drafts() -> list:
    return list(_drafts.get() or [])


def last_turn(registry, session_id: str) -> dict | None:
    """The last question/answer pair of the session that was not itself a journal exchange, read from the STORED
    conversation (the caller's own rows only). The same source the pane's route reads."""
    if not session_id:
        return None
    from resource_explorer.chat_proposals import made_a_journal_proposal

    exchanges = registry.load_exchanges(session_id)
    # A turn in which the model proposed an entry is a journal exchange too, whatever its own words were.
    asked = made_a_journal_proposal(registry, [e["exchange_id"] for e in exchanges])
    return last_turn_exchange([{**e, "answer": PROPOSAL_WORDS} if e["exchange_id"] in asked else e for e in exchanges])


def investigation_visible(registry, investigation: str) -> bool:
    """The route's `_check_investigation`, for the tool: `get_investigation` answers None both for "no such slug" and
    for "not yours", so another person's private investigation is indistinguishable from none."""
    return bool(investigation) and bool(registry.get_investigation(investigation))


def propose_journal_entry(*, registry=None, author: str | None = None) -> str:
    from resource_explorer import chat_proposals
    from resource_explorer.registry import ProjectRegistry, current_user_id

    ctx = _context.get()
    investigation = ctx.get("investigation") or ""
    if not investigation:
        return NO_INVESTIGATION
    registry = registry or ProjectRegistry()
    # The client names the open investigation; this checks the caller may see it before anything is proposed.
    if not investigation_visible(registry, investigation):
        return NO_INVESTIGATION
    ex = last_turn(registry, ctx.get("session_id") or "")
    if ex is None:
        return NO_EARLIER_ANSWER
    who = current_user_id() if author is None else author
    if who and find_turn_entry(registry, investigation=investigation, author=who, key=turn_key(ex["question"], ex["answer"])):
        return ALREADY_WORDS
    derived = derive_turn_entry(registry, question=ex["question"], answer=ex["answer"], compile_id=ex.get("compile_id"),
                                investigation=investigation, resource_slug=ex.get("resource_slug") or None)
    named = registry.get_investigation(investigation) or {}
    added = chat_proposals.add_draft(_drafts.get(), {
        "kind": chat_proposals.JOURNAL, "key": [investigation, ex["exchange_id"]],
        "shown": {"investigation": investigation, "investigation_name": named.get("display_name") or investigation,
                  "exchange_id": ex["exchange_id"], "body": derived["body"]},
        "kept": {"turn": derived["turn"]}})
    return PROPOSAL_WORDS if added else f"This answer already has {chat_proposals.MOST_PER_TURN} proposals."


@tool(
    description=(
        "Propose the LAST chat turn (the question just answered and its answer, with the evidence it cited) as an entry "
        "in the open investigation's journal. Use it when the person asks to save, add, put or note this/that in the "
        "journal; never answer that you cannot. The entry is derived from the stored turn, so you pass no text. This "
        "writes nothing: the person is shown the entry with your answer and adds it by pressing Add. Do not say it has "
        "been added."
    )
)
def write_journal() -> str:
    return propose_journal_entry()
