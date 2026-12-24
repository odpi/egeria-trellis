"""What chat proposes and a person confirms: a request for action, or a journal entry.

The chat agent's two tools (`agents/rfa_tools.py`, `agents/journal_tool.py`) only make a draft. When the turn is stored, the
draft is kept here with that turn (`keep`), and the pane shows it with [Add] [Not now]. The person's press names the proposal
and nothing else (`add`, `close`), so what is written is the text that was shown.

* A proposal belongs to the person it was made for and to the chat turn it was made in. It has no expiry, and goes when the
  turn goes (ON DELETE CASCADE).
* Every check is made again at the press. If one fails nothing is written and the proposal stays open.
* It is used once. The claim, the write and the decision record are one transaction, so two presses at once write one record.
"""
from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone

log = logging.getLogger(__name__)

RFA, JOURNAL = "rfa", "journal"
OPEN, ADDED, CLOSED = "open", "added", "closed"
#: How many one turn may make: a model that loops must not fill the pane.
MOST_PER_TURN = 5

SIGN_IN = "Sign in, then ask again, to add this."
NOT_STORED = "This chat turn was not stored, so this cannot be added from here. Ask again to get a new proposal."
NOT_ON_FILE = "This proposal is not on file for you. Ask again to get a new one."
WAS_CLOSED = "Not now was chosen for this proposal, so nothing was added. Ask again to get a new one."


class ProposalRefused(Exception):
    """Nothing was written. `status` is the route's answer; the words are for the person."""

    def __init__(self, words: str, status: int = 409):
        super().__init__(words)
        self.status = status


def add_draft(drafts: list | None, draft: dict) -> bool:
    """Put `draft` on the turn's list. The same thing proposed twice in a turn is one proposal, the later text. False when the
    turn already has as many as it may."""
    if drafts is None:
        return True
    for i, d in enumerate(drafts):
        if d["kind"] == draft["kind"] and d["key"] == draft["key"]:
            drafts[i] = draft
            return True
    if len(drafts) >= MOST_PER_TURN:
        return False
    drafts.append(draft)
    return True


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _for_the_pane(kind: str, shown: dict, *, proposal_id: str | None, made_at: str, cannot: str = "") -> dict:
    return {"id": proposal_id, "kind": kind, "made_at": made_at, "state": OPEN, "cannot": cannot, **shown}


def keep(drafts: list | None, exchange_id: int | None, *, registry=None) -> list[dict]:
    """Store the turn's drafts with the turn they were made in, for the person who asked, and return what the pane shows.
    One that cannot be kept is still shown, with why it cannot be added. Never fails the turn."""
    if not drafts:
        return []
    from resource_explorer.registry import ProjectRegistry, current_user_id

    made_at, out = _now(), []
    owner = current_user_id()
    cannot = SIGN_IN if not owner else NOT_STORED if exchange_id is None else ""
    for d in drafts:
        proposal_id, why = None, cannot
        if not why:
            try:
                registry = registry or ProjectRegistry()
                new_id = uuid.uuid4().hex
                with registry._conn() as conn:
                    conn.execute(
                        "INSERT INTO chat_proposals (id, exchange_id, owner, kind, payload_json, state, made_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (new_id, exchange_id, owner, d["kind"],
                         json.dumps({"shown": d["shown"], "kept": d.get("kept") or {}}), OPEN, made_at))
                proposal_id = new_id
            except Exception:
                log.warning("a chat proposal could not be stored", exc_info=True)
                why = NOT_STORED                      # said in the box, in place of the buttons
        out.append(_for_the_pane(d["kind"], d["shown"], proposal_id=proposal_id, made_at=made_at,
                                 cannot=why))
    return out


def made_a_journal_proposal(registry, exchange_ids: list[int]) -> set[int]:
    """Which of these chat turns proposed a journal entry."""
    if not exchange_ids:
        return set()
    with registry._conn() as conn:
        rows = conn.execute("SELECT exchange_id FROM chat_proposals WHERE kind = ? AND exchange_id IN "  # noqa: S608
                            f"({','.join('?' * len(exchange_ids))})", (JOURNAL, *exchange_ids)).fetchall()
    return {r["exchange_id"] for r in rows}


def terminal_words(drafts: list | None) -> str:
    """The proposals of a turn asked in a terminal, which has no button: what they are, and that nothing was saved."""
    if not drafts:
        return ""
    lines = []
    for d in drafts:
        s = d["shown"]
        if d["kind"] == RFA:
            lines.append(f"Proposed request for action on {s['entity_type']} {s['entity_name']}: {s['summary']}")
            if s["detail"]:
                lines.append(s["detail"])
        else:
            lines += [f"Proposed journal entry for the investigation {s['investigation_name']}:", s["body"]]
    lines.append("Nothing was saved. To add it, ask in the chat of the Resource Explorer web page and press Add there.")
    return "\n".join(lines)


# ── the press ────────────────────────────────────────────────────────────────────────────────────────────────

def _load(conn, proposal_id: str, person: str):
    """The person's own proposal, while its chat turn is on file; else refused in the words of an unknown one."""
    row = conn.execute(
        "SELECT p.* FROM chat_proposals p JOIN conversation_history h ON h.id = p.exchange_id AND h.user_id = p.owner "
        "WHERE p.id = ? AND p.owner = ?", (proposal_id, person)).fetchone()
    if row is None:
        raise ProposalRefused(NOT_ON_FILE, 404)
    return dict(row)


def _settle(conn, proposal_id: str, person: str, state: str) -> bool:
    """Take the open proposal to `state`; True for the one press that did. The row is locked until the transaction ends."""
    return bool(conn.execute(
        "UPDATE chat_proposals SET state = ?, settled_at = ? WHERE id = ? AND owner = ? AND state = ?",
        (state, _now(), proposal_id, person, OPEN)).rowcount)


def _subject(row: dict) -> tuple[str, str]:
    shown = json.loads(row["payload_json"])["shown"]
    if row["kind"] == RFA:
        return shown["entity_type"], shown["resource_slug"]
    return "investigation", shown["investigation"]


def add(registry, proposal_id: str, person: str, viewer) -> dict:
    """The person pressed Add. {"state", "written", "result_id", "words"}; raises `ProposalRefused` with nothing written.
    `viewer`: `run_rights.Viewer` for the person asking."""
    from resource_explorer import decision_log
    from resource_explorer.journal import ONE_WRITE_AT_A_TIME

    # One at a time in this process: two proposals of the same thing, pressed together, must meet in the duplicate check.
    with ONE_WRITE_AT_A_TIME:
        with registry._conn() as conn:
            row = _load(conn, proposal_id, person)
        entity_type, slug = _subject(row)
        with decision_log.decision(registry, "proposal", "confirm", entity_type=entity_type, entity_slug=slug,
                                   offer={"proposal_id": proposal_id, "kind": row["kind"]}) as d:
            # Its own block inside the decision's: a refusal takes the claim back with everything after it.
            with registry.ambient_transaction() as conn:
                if not _settle(conn, proposal_id, person, ADDED):
                    d.skip = True
                    row = _load(conn, proposal_id, person)
                    return {"state": row["state"], "written": False, "result_id": row["result_id"],
                            "words": WAS_CLOSED if row["state"] == CLOSED else ""}
                payload = json.loads(row["payload_json"])
                write = _write_rfa if row["kind"] == RFA else _write_journal
                result_id = write(registry, conn, payload, person, viewer)
                conn.execute("UPDATE chat_proposals SET result_id = ? WHERE id = ?", (result_id, proposal_id))
            d.choice = {"result_id": result_id}
    return {"state": ADDED, "written": True, "result_id": result_id, "words": ""}


def close(registry, proposal_id: str, person: str) -> dict:
    """The person pressed Not now: the proposal can no longer be added, from this tab or another."""
    from resource_explorer import decision_log

    with registry._conn() as conn:
        row = _load(conn, proposal_id, person)
    entity_type, slug = _subject(row)
    with decision_log.decision(registry, "proposal", "not_now", entity_type=entity_type, entity_slug=slug,
                               offer={"proposal_id": proposal_id, "kind": row["kind"]}, choice={"done": True}) as d:
        with registry.ambient_transaction() as conn:
            d.skip = not _settle(conn, proposal_id, person, CLOSED)
            row = _load(conn, proposal_id, person)
    return {"state": row["state"], "written": False, "result_id": row["result_id"], "words": ""}


def _write_rfa(registry, conn, payload: dict, person: str, viewer) -> str:
    from resource_explorer import work_list_chat
    from resource_explorer.activity_logger import log_rfa
    from resource_explorer.agents.rfa_tools import RfaRefused, check_rfa

    shown, scope = payload["shown"], None
    entity_type = shown["entity_type"]                # one of the three `check_rfa` finds
    list_slug = payload["kept"].get("work_list") or ""
    if list_slug:
        scope = work_list_chat.list_scope(list_slug, registry)
        if scope is None or not viewer.may_see_row({"entity_type": "work_list", "entity_slug": list_slug}):
            raise ProposalRefused("The work list this was proposed from is no longer there for you, so nothing was added.")
    try:
        now = check_rfa(registry, payload["kept"]["asked"], shown["summary"], shown["detail"], shown["analysis_name"],
                        work_list=scope, may_see=viewer.may_see_row)
    except RfaRefused as exc:
        raise ProposalRefused(f"Not added: {exc}") from None
    if (now["entity_type"], now["resource_slug"]) != (entity_type, shown["resource_slug"]):
        raise ProposalRefused("Not added: that name now belongs to a different kind of resource.")
    return log_rfa(registry, entity_type, shown["resource_slug"], shown["entity_name"], "local", shown["summary"],
                   detail=shown["detail"], analysis_name=shown["analysis_name"],
                   extra={"from_chat": True, "confirmed_by": person})


def _write_journal(registry, conn, payload: dict, person: str, viewer) -> str:
    from resource_explorer.journal import ALREADY_WORDS, write_turn_entry

    shown, kept = payload["shown"], payload["kept"]
    slug = shown["investigation"]
    if not registry.get_investigation(slug, user_id=person):
        raise ProposalRefused("Not added: this investigation is no longer there for you.")
    if conn.execute("SELECT 1 FROM conversation_history WHERE id = ? AND user_id = ?",
                    (shown["exchange_id"], person)).fetchone() is None:
        raise ProposalRefused("Not added: the chat turn it was made from is no longer on file.")
    turn = kept["turn"]
    entry = write_turn_entry(registry, investigation=slug, author=person, question=turn["question"], answer=turn["answer"],
                             compile_id=turn.get("compile_id"), resource_slug=turn.get("resource_slug"),
                             derived={"body": shown["body"], "turn": turn})
    if entry["already"]:
        raise ProposalRefused(ALREADY_WORDS)
    return entry["id"]
