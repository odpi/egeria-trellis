"""Curate's review of a database's data-class matches (DVA): a person confirms or rejects each one.

The proposals are the newest `database_column_matches` batch's `data_class_match` rows whose verdict is `matched` and that
carry the matched class's GUID: one proposal per column and class. A `partial_match` is NOT proposed (the Architect's
ruling: a VALIDATED assignment on a partial conformance overstates it). Every other verdict is a finding, not a proposal.

**The verdict store** is `resource_scope_events`, the signed, append-only record `fs_review` already uses, with the kind
`db_data_class` (registered in `ProjectRegistry.OTHER_CHOICE_KINDS`, so `current_resource_scope` never counts it as
scope). The locator is `schema.table.column › <class qualifiedName>`. The newest row for a key is the verdict; every
earlier one stays. A verdict whose proposal a later batch does not make again is listed as "no longer proposed".

**Nothing here calls Egeria.** A confirm or a reject records RE's verdict only. The database's one Publish is the only
write (its `data_values` step, `EgeriaDatabaseSurveyor.publish_confirmed_data_classes`): it makes or keeps each confirmed match's `DataValueAssignment` VALIDATED, and sets a sent match that was later rejected to
DEPRECATED. What Egeria holds for each key is read from the newest Publish's proof (`STEP_KEY`), never from the click.
"""
from __future__ import annotations

import logging

log = logging.getLogger(__name__)

KIND = "db_data_class"
CONFIRM, REJECT = "confirm", "reject"
VERDICTS = (CONFIRM, REJECT)
QUESTION = "data_class_match"
PROPOSED_VERDICT = "matched"
#: The proof a Publish leaves (one step-run row per press).
STEP_KEY = "db_data_class_assignment_publish"
#: Between the column's path and the class in a key.
SEP = " › "

GONE_WORDS = "no longer proposed"
STAYS_WORDS = ("Confirming or rejecting records your verdict in Resource Explorer; data classes go to Egeria "
               "with the database's next Publish, on Contents.")

# What Egeria holds for one key after a Publish (`EgeriaDatabaseSurveyor.publish_confirmed_data_classes`).
SENT_VALIDATED, SENT_DEPRECATED, NOT_SENT, SEND_FAILED = "validated", "deprecated", "not_sent", "failed"
#: Confirmed here, but a person deprecated the link in Egeria; and rejected here, but somebody else made the link.
LEFT_ALONE, OTHERS_LINK = "left_alone", "others_link"
#: Rejected here: a link somebody else only proposed, which our confirm had made valid, is back as it was.
PUT_BACK = "put_back"
#: The states a confirmed match is in when the next Publish has nothing to change for it.
SETTLED = (SENT_VALIDATED, LEFT_ALONE)
LEFT_ALONE_WORDS = "Someone withdrew this link in Egeria, so it is left alone. To use it again, change it in Egeria."
OTHERS_LINK_WORDS = "Someone else linked it in Egeria, so it is left alone"


#: A confirmed match whose column Egeria's cataloger has not listed yet: not a failure, it goes with a later Publish.
WAITING_WORDS = "waiting for Egeria to list the columns · goes with the next Publish"


def choose_schema_words(*schemas: str) -> str:
    """A confirmed match in a schema that is not chosen for Egeria: another Publish alone does not send it, unless Egeria
    has the schema's columns from somewhere else."""
    one = len(schemas) == 1
    return (f"goes once the schema {schemas[0]} is in Egeria · choose it on Contents, then Publish" if one else
            f"go once the schemas {', '.join(schemas)} are in Egeria · choose them on Contents, then Publish")


#: A newer match run ended while a Publish was going: its matches were not in the report that Publish sent.
NEWER_RUN_WORDS = "a newer data-class match finished during the last Publish · goes with the next Publish"
#: The assignment names the survey report that holds the match as its evidence: the match run's own, or the one a Publish
#: sends. With neither (the run's is not in Egeria, and Resource Explorer has no survey of its own to send) the match has
#: to be run again. The page puts a link beside these words.
MATCH_AGAIN = "run the data-class match again, then Publish"
NOT_READY_WORDS = f"not sent yet · the survey that found this match is not in Egeria · {MATCH_AGAIN}"
NOT_READY_NO_DB = ("not sent with the first Publish · once the database is in Egeria, " + MATCH_AGAIN)


class ReviewRefused(ValueError):
    """A verdict this review cannot record (unknown kind or verdict, a key nobody proposes now)."""


def column_path(schema: str, table: str, column: str) -> str:
    return f"{schema}.{table}.{column}"


def split_key(key: str) -> tuple[str, str]:
    """(the column path, the class qualifiedName) of a key."""
    path, _, cls = key.partition(SEP)
    return path, cls


# ── the proposals ───────────────────────────────────────────────────────────────────────────────────────────────

def _detail(row: dict) -> dict:
    d = row.get("detail_json")
    if isinstance(d, str):
        import json

        try:
            d = json.loads(d)
        except ValueError:
            d = {}
    return d if isinstance(d, dict) else {}


def class_proposals(registry, slug: str) -> tuple[str, list[dict]]:
    """(the batch's `surveyed_at`, one proposal per matched column and class), from the newest stored batch.
    `("", [])` when no batch is stored. A row with no class GUID is not proposed: nothing could be sent for it."""
    rows = registry.query_detail_rows("database_column_matches", slug)
    if not rows:
        return "", []
    batch = str(rows[0].get("surveyed_at") or "")
    out, seen = [], set()
    for r in rows:
        if r.get("question") != QUESTION or r.get("verdict") != PROPOSED_VERDICT:
            continue
        guid = str(r.get("matched_guid") or "")
        cls = str(r.get("matched_qualified_name") or guid)
        schema, table, column = (str(r.get(k) or "") for k in ("schema_name", "table_name", "column_name"))
        if not (guid and schema and table and column):
            continue
        path = column_path(schema, table, column)
        key = f"{path}{SEP}{cls}"
        if key in seen:
            continue
        seen.add(key)
        out.append({"key": key, "path": path, "schema": schema, "table": table, "column": column,
                    "data_class": str(r.get("matched_display_name") or cls), "data_class_qn": cls,
                    "data_class_guid": guid, "confidence": int(r.get("confidence") or 0),
                    "evidence": str(_detail(r).get("evidence") or ""),
                    "is_draft": bool(r.get("matched_element_is_draft")),
                    "privacy_relevant": bool(r.get("privacy_relevant")), "surveyed_at": batch})
    return batch, out


# ── the verdicts and what Egeria holds ──────────────────────────────────────────────────────────────────────────

def current_verdicts(registry, slug: str) -> dict[str, dict]:
    """key -> the newest verdict row for that key."""
    return {ev["locator"]: ev for ev in registry.newest_resource_scope_choices("database", slug, kinds=(KIND,),
                                                                                 choices=VERDICTS)}


def sent_state(registry, slug: str) -> dict[str, dict]:
    """key -> what the newest Publish says Egeria holds for it (`{state, why, relationship_guid, at}`). `{}` before any
    Publish. A Publish carries forward every key an earlier one reported, so this is the whole history's latest word."""
    rows = registry.query_step_runs(slug=slug, step_key=STEP_KEY, entity_type="database", limit=1)
    m = (rows[0].get("metrics") or {}) if rows else {}
    held = m.get("assignments") or {}
    return held if isinstance(held, dict) else {}


def _in_egeria(held: dict | None) -> dict | None:
    """The assignment an earlier Publish made, or may have made, for a match: what a later reject has to withdraw. A failed
    write counts, since it can have landed. None when there is none, or it was withdrawn."""
    held = held or {}
    if held.get("state") in (SENT_VALIDATED, SEND_FAILED):
        return held
    return held.get("in_egeria") or None


def withdrawn_link(held: dict | None) -> str:
    """The link Resource Explorer itself withdrew for a match and has not made valid again, or ''. A link found already
    deprecated was withdrawn by a person."""
    held = held or {}
    if held.get("state") == SENT_DEPRECATED and held.get("outcome") == "deprecated":
        return str(held.get("relationship_guid") or "")
    return str(held.get("withdrawn_link") or "")


def was_before(held: dict | None) -> dict | None:
    """`{link, status}`: the link somebody else made that our confirm made valid, and the status it had. None for any other."""
    return (held or {}).get("was") or None


def still_held(before: dict | None, now: dict) -> dict:
    """What to keep for a match after a Publish that left `now`. A match in Egeria stays so when this Publish could not
    send it again: not sending changes nothing there. Where the new word has to show (its column is gone, or the write
    failed) the assignment's GUIDs stay with it, so a later reject still withdraws it. That Resource Explorer withdrew the
    link itself is kept until the link is valid again, and that a person did is kept while Egeria can't be asked. The
    status somebody else's link had before our confirm is kept for as long as the link may be valid because of it."""
    if (was := was_before(before)) and not now.get("was") and now["state"] in (SENT_VALIDATED, NOT_SENT, SEND_FAILED):
        now = {**now, "was": was}
    if (link := withdrawn_link(before)) and now["state"] in (NOT_SENT, SEND_FAILED, SENT_DEPRECATED):
        now = {**now, "withdrawn_link": link}
    if (before or {}).get("state") == LEFT_ALONE and now["state"] == NOT_SENT and not now.get("column_gone"):
        return {**before, "last_try": {"at": now.get("at"), "why": now.get("why")}}
    link = _in_egeria(before)
    if link is None or now["state"] not in (NOT_SENT, SEND_FAILED):
        return now
    if now["state"] == NOT_SENT and link.get("state") == SENT_VALIDATED and link is before and not now.get("column_gone"):
        return {**before, "last_try": {"at": now.get("at"), "why": now.get("why")}}
    if now.get("column_guid") and now.get("class_guid"):
        return now
    return {**now, "in_egeria": {k: link.get(k) or "" for k in ("column_guid", "class_guid", "relationship_guid")}}


def not_ready(registry, slug: str, run: str) -> str:
    """Why the matches of batch `run` cannot go with the next Publish, or '' when they can: its survey was published
    (RE's own record), or the next Publish sends a survey report of RE's own, which carries them. RE's rows only; the
    Publish itself asks Egeria."""
    if not run:
        return ""
    rows = registry.query_step_runs(slug=slug, step_key="egeria_publish", surveyed_at=run, entity_type="database", limit=1)
    if rows and (rows[0].get("metrics") or {}).get("report_guid"):
        return ""
    if registry.latest_measured_database_survey(slug) is not None:
        return ""
    db = registry.get_database(slug, allow_unreadable=True)
    return NOT_READY_WORDS if db is not None and db.egeria_asset_guid else NOT_READY_NO_DB


def not_chosen(registry, slug: str, schemas) -> set[str]:
    """Which of `schemas` nobody has chosen for Egeria on Contents (undecided or left out). RE's rows only."""
    from resource_explorer.catalogue_scope import CATALOGUE, current_schema_choice

    return {s for s in set(schemas) if current_schema_choice(registry, slug, s) != CATALOGUE}


def egeria_words(verdict: dict | None, sent: dict | None, blocked: str = "", unchosen: str = "") -> str:
    """The row's Egeria state in words: what the last Publish left, or what the next one will do. '' for a row with no
    verdict and nothing sent (no new characters). `blocked`: `not_ready` for the batch the row is in. `unchosen`: the
    match's schema, when it is not chosen for Egeria."""
    choice = (verdict or {}).get("choice") or ""
    state = (sent or {}).get("state") or ""
    if choice == CONFIRM:
        if state == SENT_VALIDATED:
            return "assigned in Egeria (validated)"
        if state == LEFT_ALONE:
            return LEFT_ALONE_WORDS
        if blocked:
            return blocked
        if unchosen and (not state or sent.get("waiting") or sent.get("match_again")) and not (sent or {}).get("newer_run"):
            return choose_schema_words(unchosen)
        if state == NOT_SENT and not sent.get("match_again"):     # that reason ended with the newer match run
            return (NEWER_RUN_WORDS if sent.get("newer_run") else WAITING_WORDS if sent.get("waiting")
                    else f"not published: {sent.get('why') or 'no reason recorded'}")
        if state == SEND_FAILED:
            return f"publish failed: {sent.get('why') or 'no reason recorded'} · tried again on the next Publish"
        return "goes with the next Publish"
    if choice == REJECT:
        if state == PUT_BACK:
            return f"back to '{str(sent.get('back_to') or '').lower()}' in Egeria"
        if state == SENT_VALIDATED and (was := was_before(sent)):
            return f"goes back to '{was['status'].lower()}' in Egeria on the next Publish"
        if state == OTHERS_LINK or (state == SENT_VALIDATED and sent.get("ours") is False):
            return OTHERS_LINK_WORDS
        if state == LEFT_ALONE:
            return "withdrawn by someone in Egeria"
        if state == SENT_VALIDATED:
            return "withdrawn in Egeria on the next Publish"
        if state == SENT_DEPRECATED:
            return "deprecated in Egeria"
        if state == SEND_FAILED and sent.get("action") == "deprecate":
            return f"deprecate failed: {sent.get('why') or 'no reason recorded'} · tried again on the next Publish"
        return "withdrawn in Egeria on the next Publish" if _in_egeria(sent) else ""
    if state == SENT_VALIDATED:
        return "assigned in Egeria (validated)"
    if state == SENT_DEPRECATED:
        return "deprecated in Egeria"
    return ""


def _verdict_view(ev: dict | None) -> dict | None:
    if not ev:
        return None
    return {"verdict": ev["choice"], "by": ev["author"], "at": ev["changed_at"], "run": ev.get("proposal_rule") or ""}


def _item(p: dict, verdicts: dict, sent: dict, blocked: str = "", unchosen: set[str] = frozenset()) -> dict:
    return {**p, "listed": True, "verdict": _verdict_view(verdicts.get(p["key"])),
            "egeria": egeria_words(verdicts.get(p["key"]), sent.get(p["key"]), blocked,
                                   p["schema"] if p["schema"] in unchosen else "")}


def _counts(items: list[dict]) -> dict:
    confirmed = sum(1 for i in items if (i["verdict"] or {}).get("verdict") == CONFIRM)
    rejected = sum(1 for i in items if (i["verdict"] or {}).get("verdict") == REJECT)
    return {"proposed": len(items), "confirmed": confirmed, "rejected": rejected,
            "to_review": len(items) - confirmed - rejected}


def build_review(registry, slug: str) -> dict:
    """The proposals with each one's verdict and Egeria state, the verdicts no longer proposed, the counts, and how
    many matches the next Publish holds (`to_send`). Read-only, RE's own rows."""
    run, proposals = class_proposals(registry, slug)
    verdicts = current_verdicts(registry, slug)
    sent = sent_state(registry, slug)
    blocked = not_ready(registry, slug, run)
    unchosen = not_chosen(registry, slug, (p["schema"] for p in proposals))
    items = [_item(p, verdicts, sent, blocked, unchosen) for p in proposals]
    here = {p["key"] for p in proposals}
    gone = []
    for k, ev in verdicts.items():
        if k in here:
            continue
        path, cls = split_key(k)
        gone.append({"key": k, "listed": False, "words": GONE_WORDS, "path": path, "data_class": cls,
                     "verdict": _verdict_view(ev), "egeria": egeria_words(ev, sent.get(k))})
    _, to_validate, to_deprecate = send_plan(registry, slug, proposals=(run, proposals), verdicts=verdicts, sent=sent)
    return {"run": run, "items": items, "gone": gone, **_counts(items),
            "to_send": len(to_validate) + len(to_deprecate), "stays": STAYS_WORDS,
            "match_again": match_again(registry, slug)}


def save_verdict(registry, slug: str, *, key: str, verdict: str, author: str, kind: str = KIND) -> dict:
    """Record one signed verdict. RE only: no Egeria call. Refuses another kind, a verdict that is not confirm or
    reject, and a key nobody proposes now. Returns `{item, proposed, confirmed, rejected, to_review}`, the changed row
    as the review lists it and the counts, read after the write."""
    if kind != KIND:
        raise ReviewRefused(f"'{kind}' is not something this review holds")
    if verdict not in VERDICTS:
        raise ReviewRefused(f"a verdict is one of {', '.join(VERDICTS)}")
    run, proposals = class_proposals(registry, slug)
    if key not in {p["key"] for p in proposals}:
        raise ReviewRefused(f"'{key}' is not proposed now")
    registry.append_resource_scope_event("database", slug, locator=key, kind=KIND, choice=verdict, source="proposal",
                                         proposal_rule=run, author=author)
    verdicts = current_verdicts(registry, slug)
    sent = sent_state(registry, slug)
    unchosen = not_chosen(registry, slug, (p["schema"] for p in proposals))
    items = [_item(p, verdicts, sent, not_ready(registry, slug, run), unchosen) for p in proposals]
    return {"kind": KIND, "item": next(i for i in items if i["key"] == key), **_counts(items)}


def send_plan(registry, slug: str, *, proposals=None, verdicts=None, sent=None) -> tuple[str, list[dict], list[dict]]:
    """(the batch, the proposals to make or keep VALIDATED, the keys to set DEPRECATED) for the next Publish.

    To validate: every proposal of the newest batch whose newest verdict is confirm (whatever an earlier Publish did: it
    reads Egeria and changes nothing that is already VALIDATED). To deprecate: every key whose newest verdict is
    reject and that a Publish made, or may have made, in Egeria (`_in_egeria`). A match rejected before any Publish is in neither: nothing goes to Egeria
    for it."""
    run, items = proposals if proposals is not None else class_proposals(registry, slug)
    verdicts = verdicts if verdicts is not None else current_verdicts(registry, slug)
    sent = sent if sent is not None else sent_state(registry, slug)
    to_validate = [{**p, "verdict": _verdict_view(verdicts[p["key"]])} for p in items
                   if (verdicts.get(p["key"]) or {}).get("choice") == CONFIRM]
    to_deprecate = []
    for k, ev in verdicts.items():
        held = _in_egeria(sent.get(k))
        was = was_before(sent.get(k))
        if ev.get("choice") == REJECT and held and (was or held.get("ours") is not False):       # somebody else's link stays
            path, cls = split_key(k)
            to_deprecate.append({"key": k, "path": path, "data_class_qn": cls,
                                 "data_class_guid": str(held.get("class_guid") or ""),
                                 "column_guid": str(held.get("column_guid") or ""),
                                 "relationship_guid": str(held.get("relationship_guid") or ""), "was": was,
                                 "verdict": _verdict_view(ev)})
    return run, to_validate, to_deprecate


def has_work(registry, slug: str) -> bool:
    """Whether a Publish has any match to make or keep, or to withdraw."""
    _, to_validate, to_deprecate = send_plan(registry, slug)
    return bool(to_validate or to_deprecate)


def waiting(registry, slug: str) -> int:
    """How many matches the next Publish would change: confirmed and not known to be in Egeria, or withdrawn since. The
    confirmed ones that cannot go yet (`match_again`) are not among them."""
    run, new, to_deprecate = _to_change(registry, slug)
    return (0 if new and not_ready(registry, slug, run) else len(new)) + len(to_deprecate)


def match_again(registry, slug: str) -> dict | None:
    """The confirmed matches that go only after the match is run again: {count, words}, or None."""
    run, new, _ = _to_change(registry, slug)
    words = not_ready(registry, slug, run) if new else ""
    return {"count": len(new), "words": words} if words else None


def _to_change(registry, slug: str) -> tuple[str, list[dict], list[dict]]:
    sent = sent_state(registry, slug)
    run, to_validate, to_deprecate = send_plan(registry, slug, sent=sent)
    return run, [p for p in to_validate if (sent.get(p["key"]) or {}).get("state") not in SETTLED], to_deprecate


def step_outcome(proof: dict) -> tuple[str, str]:
    """(state, words) of one Publish's matches: "done", "skipped" (nothing went: some wait or were left alone) or `PARTLY_SENT`."""
    from resource_explorer.single_publish import PARTLY_SENT

    rows = proof.get("results") or []
    later = [r for r in rows if r["state"] == NOT_SENT and r.get("waiting")]
    bad = [r for r in rows if r["state"] == SEND_FAILED or (r["state"] == NOT_SENT and not r.get("waiting"))]
    words = []
    if bad:
        words.append(f"{len(bad)} not published: {bad[0].get('why') or 'no reason recorded'}"
                     + (f" (and {len(bad) - 1} more)" if len(bad) > 1 else ""))
    if n := sum(1 for r in rows if r["state"] == SENT_VALIDATED):
        words.append(f"{n} confirmed data-class match{'es' if n != 1 else ''} in Egeria")
    if n := sum(1 for r in rows if r["state"] == SENT_DEPRECATED):
        words.append(f"{n} withdrawn")
    if n := sum(1 for r in rows if r["state"] == PUT_BACK):
        words.append(f"{n} put back as {'it was' if n == 1 else 'they were'}: linked by someone else in Egeria")
    left = [r for r in rows if r["state"] in (LEFT_ALONE, OTHERS_LINK)]
    if n := sum(1 for r in left if r["state"] == LEFT_ALONE):
        words.append(f"{n} left alone: withdrawn by someone in Egeria")
    if n := sum(1 for r in left if r["state"] == OTHERS_LINK):
        words.append(f"{n} left alone: linked by someone else in Egeria")
    choose = [r for r in later if r.get("choose_schema")]
    if n := len(later) - len(choose):
        words.append(f"{n} {NEWER_RUN_WORDS if later[0].get('newer_run') else WAITING_WORDS}")
    if choose:
        words.append(f"{len(choose)} {choose_schema_words(*sorted({r['choose_schema'] for r in choose}))}")
    went = len(rows) - len(later) - len(bad) - len(left)
    return (PARTLY_SENT if bad else "done" if went else "skipped"), " · ".join(words) or "nothing to publish"
