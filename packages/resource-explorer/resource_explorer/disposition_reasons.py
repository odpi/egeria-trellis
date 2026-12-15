"""The reason a person gave with a disposition: how long it may be, who may read it, and how its absence is said.

The text lives in `repo_disposition_history` and `repo_dispositions` (the resource's own record) and, since the decision
row keeps it too, in `decisions.reason_text`. Only the decision knows where the choice was made (its root), so it decides
who may read the reason: a reason given while working in a private investigation is that investigation's. The disposition
itself is the resource's and stays visible to everyone.

A history row is joined to its decision by the row's id, kept in the decision's choice (`history_id`). A row from before
that has no such link: its reason is withheld only where a decision that could be its own (the same kind of resource and
disposition, within `HIDE_SECONDS`) is one the reader may not see. With no such decision nothing is known against
showing it, and it reads as it always did.

A choice is saved in one press, so its reason may come after it (`add`): on that same decision, its history row and the
disposition still in force from it, in one transaction, once, and only from the person who chose.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime

#: A reason longer than this is refused, never cut short.
MAX_REASON_CHARS = 1000
#: A history row and its decision are written in one transaction, moments apart.
MATCH_SECONDS = 2.0
#: Wider, for withholding: hiding a reason that could have been shown costs less than showing a private one.
HIDE_SECONDS = 60.0
#: From this decision row version on, a blank reason means that none was given; before it, nothing was recorded.
REASON_VERSION = 2

GIVEN, NONE, NOT_RECORDED, HIDDEN = "given", "none", "not_recorded", "hidden"
WORDS = {NONE: "no reason given", NOT_RECORDED: "reason not recorded", HIDDEN: "reason not shown to you"}


class ReasonNotAdded(Exception):
    """A reason cannot be added to this decision. ``status`` is the HTTP one; the message never repeats the reason."""

    def __init__(self, status: int, words: str):
        super().__init__(words)
        self.status = status


class ReasonRefused(ValueError):
    """The reason is too long. The message never repeats it."""


def check(reason) -> str:
    """The reason as it is kept (its ends trimmed), or ReasonRefused when it is too long."""
    text = str(reason or "").strip()
    if len(text) > MAX_REASON_CHARS:
        raise ReasonRefused(f"The reason is {len(text):,} characters; at most {MAX_REASON_CHARS:,} are kept. "
                            "Shorten it and try again: nothing was changed.")
    return text


def said(text: str, schema_version, *, hidden: bool = False) -> dict:
    """`{reason, reason_state, reason_words}` for one choice."""
    text = "" if hidden else (text or "")
    state = (HIDDEN if hidden else GIVEN if text
             else NONE if int(schema_version or 0) >= REASON_VERSION else NOT_RECORDED)
    return {"reason": text, "reason_state": state, "reason_words": text or WORDS[state]}


def when(value) -> datetime | None:
    """A stored time as aware UTC (a naive one is UTC, as RE writes them); None when absent or unreadable."""
    try:
        d = value if isinstance(value, datetime) else datetime.fromisoformat(str(value or ""))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def choice_of(decision: dict) -> dict:
    try:
        got = json.loads(decision.get("choice_json") or "{}")
    except ValueError:
        return {}
    return got if isinstance(got, dict) else {}


def could_be(history: dict, decision: dict, choice: dict, seconds: float = MATCH_SECONDS) -> bool:
    """Whether this decision could be the one the history row was written with: same kind of resource, same disposition,
    within ``seconds``. The slug is not asked: a repository's may have changed since (an import, a rename)."""
    a, b = when(history.get("decided_at")), when(decision.get("ts"))
    return (a is not None and b is not None and abs((a - b).total_seconds()) <= seconds
            and decision.get("entity_type") == history.get("entity_type")
            and (choice.get("disposition") or "undecided") == (history.get("disposition") or "undecided"))


def withhold(registry, rows: list[dict], user_id: str | None = None) -> list[dict]:
    """Blank the reason, and set `reason_hidden`, on each row whose decision this reader may not see. `rows` are history
    rows (with their `id`) or current dispositions. Nothing is read when no row has a reason."""
    from resource_explorer.decision_log import visible_to
    from resource_explorer.registry import SHARED_USER_ID, viewer_user_id

    uid = viewer_user_id() if user_id is None else user_id
    need = [r for r in rows if r.get("reason")]
    if uid == SHARED_USER_ID or not need:
        return rows
    with registry._conn() as conn:
        # Only a choice made inside something can be private. One made through an investigation's own control writes no
        # history row, so it is never a history row's decision.
        rooted = [dict(r) for r in conn.execute(
            "SELECT id, ts, actor, root_type, root_slug, visibility, entity_type, choice_json FROM decisions "
            "WHERE kind = 'disposition' AND root_type <> 'unfiled' AND stage <> 'investigation'").fetchall()]
        if not rooted:
            return rows
        ids = {}
        current = [r for r in need if "id" not in r]
        for i in range(0, len(current), 400):
            chunk = current[i:i + 400]
            marks = ",".join("?" * len(chunk))
            for h in conn.execute(
                    f"SELECT id, entity_type, entity_slug, decided_at FROM repo_disposition_history "
                    f"WHERE entity_slug IN ({marks})", tuple(r["entity_slug"] for r in chunk)).fetchall():
                ids[(h["entity_type"], h["entity_slug"], str(h["decided_at"]))] = h["id"]
    linked, loose = {}, []
    for d in rooted:
        choice = choice_of(d)
        if choice.get("history_id") is not None:
            linked[str(choice["history_id"])] = d
        else:
            loose.append((d, choice))
    seen: dict[str, bool] = {}

    def may(d: dict) -> bool:
        if d["id"] not in seen:
            seen[d["id"]] = visible_to(registry, d, uid)
        return seen[d["id"]]

    for r in need:
        hid = r["id"] if "id" in r else ids.get((r["entity_type"], r["entity_slug"], str(r["decided_at"])))
        own = linked.get(str(hid))
        mine = [own] if own is not None else [d for d, c in loose if could_be(r, d, c, HIDE_SECONDS)]
        if not all(may(d) for d in mine):
            r["reason"], r["reason_hidden"] = "", True
    return rows


def add(registry, decision_id: str, reason, user_id: str) -> dict:
    """Add the reason to a choice already saved without one: the decision named by its id, whatever has been chosen
    since. Its history row gets it too, and the current disposition only while it is still this choice. Raises
    ReasonRefused (too long) or ReasonNotAdded; then nothing has changed, and the choice stands."""
    from resource_explorer.decision_log import SERVICE_ACTOR, visible_to
    from resource_explorer.registry import SHARED_USER_ID, SIGNED_OUT_VIEWER

    text = check(reason)
    if not text:
        raise ReasonNotAdded(400, "Type a reason to add one.")
    if user_id in (SHARED_USER_ID, SIGNED_OUT_VIEWER, SERVICE_ACTOR):
        raise ReasonNotAdded(401, "Sign in to add a reason to a choice you made.")
    with registry._conn() as conn:
        got = conn.execute("SELECT * FROM decisions WHERE id = ? AND kind = 'disposition'", (decision_id,)).fetchone()
    d = dict(got) if got else None
    if d is None or not visible_to(registry, d, user_id):
        raise ReasonNotAdded(404, "No such choice.")
    if d["actor"] != user_id:
        raise ReasonNotAdded(403, "Only the person who made this choice can add its reason.")
    history_id, inside = choice_of(d).get("history_id"), d["stage"] == "investigation"
    if history_id is None and not inside:
        raise ReasonNotAdded(409, "This choice was made before reasons were kept, so one cannot be added to it.")
    with registry._conn() as conn:
        # the condition, not the read above, decides: of two at once, one is refused
        if not conn.execute("UPDATE decisions SET reason_text = ? WHERE id = ? AND reason_text = ''",
                            (text, decision_id)).rowcount:
            raise ReasonNotAdded(409, "This choice already has a reason.")
        if inside:
            _to_investigation(conn, d, text)
        else:
            conn.execute("UPDATE repo_disposition_history SET reason = ? WHERE id = ? AND COALESCE(reason, '') = ''",
                         (text, history_id))
            h = conn.execute("SELECT entity_type, entity_slug, decided_at FROM repo_disposition_history WHERE id = ?",
                             (history_id,)).fetchone()
            if h is not None:
                conn.execute("UPDATE repo_dispositions SET reason = ? WHERE entity_type = ? AND entity_slug = ? "
                             "AND decided_at = ? AND COALESCE(reason, '') = ''",
                             (text, h["entity_type"], h["entity_slug"], h["decided_at"]))
    return {"decision_id": decision_id, **said(text, d["schema_version"])}


def _to_investigation(conn, d: dict, text: str) -> None:
    """The investigation's own current disposition, when this decision is still its newest one for the resource."""
    newest = conn.execute(
        "SELECT id FROM decisions WHERE kind = 'disposition' AND stage = 'investigation' AND root_type = ? "
        "AND root_slug = ? AND entity_type = ? AND entity_slug = ? ORDER BY ts DESC LIMIT 1",
        (d["root_type"], d["root_slug"], d["entity_type"], d["entity_slug"])).fetchone()
    if newest is None or newest["id"] != d["id"]:
        return
    conn.execute(
        "UPDATE working_set_members SET membership_rationale = ? WHERE entity_type = ? AND entity_slug = ? "
        "AND COALESCE(membership_rationale, '') = '' AND working_set_slug IN ("
        "SELECT ws.slug FROM working_sets ws JOIN investigation_resource_lists rl ON rl.working_set_slug = ws.slug "
        "WHERE rl.investigation_slug = ? AND ws.collection_kind = 'working_set' AND ws.disposition = ?)",
        (text, d["entity_type"], d["entity_slug"], d["root_slug"], choice_of(d).get("disposition") or ""))


def history(registry, entity_type: str, entity_slug: str) -> list[dict]:
    """A resource's dispositions, oldest first, each with its reason said: its own record, and the ones chosen inside an
    investigation this reader can see, labelled with it (`investigation`, `investigation_name`)."""
    from resource_explorer.decision_log import visible_to
    from resource_explorer.registry import viewer_user_id

    uid = viewer_user_id()
    rows = registry.get_disposition_history_for_entity(entity_type, entity_slug, with_ids=True)
    version: dict[str, int] = {}
    with registry._conn() as conn:
        for i in range(0, len(rows), 100):
            chunk = rows[i:i + 100]
            for d in conn.execute("SELECT choice_json, schema_version FROM decisions WHERE kind = 'disposition' AND ("
                                  + " OR ".join(["choice_json LIKE ?"] * len(chunk)) + ")",
                                  tuple(f'%"history_id": {int(r["id"])}}}' for r in chunk)).fetchall():
                version[str(choice_of(dict(d)).get("history_id"))] = int(d["schema_version"] or 0)
        inside = [dict(d) for d in conn.execute(
            "SELECT id, ts, actor, root_type, root_slug, visibility, choice_json, reason_text, schema_version "
            "FROM decisions WHERE kind = 'disposition' AND stage = 'investigation' AND root_type = 'investigation' "
            "AND entity_type = ? AND entity_slug = ?", (entity_type, entity_slug)).fetchall()]
    out = []
    for r in rows:
        hidden = bool(r.pop("reason_hidden", False))
        out.append({**r, **said(r.get("reason") or "", version.get(str(r.pop("id")), 0), hidden=hidden)})
    for d in out:
        d.pop("id", None)
    names: dict[str, str] = {}
    for d in inside:
        if not visible_to(registry, d, uid):
            continue
        slug = d["root_slug"]
        if slug not in names:
            names[slug] = str((registry.get_investigation(slug, user_id=uid) or {}).get("display_name") or slug)
        out.append({"disposition": choice_of(d).get("disposition") or "undecided", "decided_by": d["actor"],
                    "decided_at": d["ts"], "depth_offer": None, "investigation": slug, "investigation_name": names[slug],
                    **said(d["reason_text"], d["schema_version"])})
    floor = datetime.min.replace(tzinfo=UTC)
    return sorted(out, key=lambda r: when(r["decided_at"]) or floor)
