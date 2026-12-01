"""Curate's review of a database's data-class matches (DVA): a person confirms or rejects each one.

The proposals are the newest `database_column_matches` batch's `data_class_match` rows whose verdict is `matched` and that
carry the matched class's GUID: one proposal per column and class. A `partial_match` is NOT proposed (the Architect's
ruling: a VALIDATED assignment on a partial conformance overstates it). Every other verdict is a finding, not a proposal.

**The verdict store** is `resource_scope_events`, the signed, append-only record `fs_review` already uses, with the kind
`db_data_class` (registered in `ProjectRegistry.OTHER_CHOICE_KINDS`, so `current_resource_scope` never counts it as
scope). The locator is `schema.table.column › <class qualifiedName>`. The newest row for a key is the verdict; every
earlier one stays. A verdict whose proposal a later batch does not make again is listed as "no longer proposed".

**Nothing here calls Egeria.** A confirm or a reject records RE's verdict only (the project owner, 2026-12-01: "Write to
egeria when send is pressed"). Send (`EgeriaDatabaseSurveyor.publish_confirmed_data_classes`) is the only write: it makes
or keeps each confirmed match's `DataValueAssignment` VALIDATED, and sets a sent match that was later rejected to
DEPRECATED. What Egeria holds for each key is read from the newest Send's proof (`STEP_KEY`), never from the click.
"""
from __future__ import annotations

import logging

log = logging.getLogger(__name__)

KIND = "db_data_class"
CONFIRM, REJECT = "confirm", "reject"
VERDICTS = (CONFIRM, REJECT)
QUESTION = "data_class_match"
PROPOSED_VERDICT = "matched"
#: The proof a Send leaves (one step-run row per press).
STEP_KEY = "db_data_class_assignment_publish"
#: Between the column's path and the class in a key.
SEP = " › "

GONE_WORDS = "no longer proposed"
STAYS_WORDS = ("Confirming or rejecting records your verdict in Resource Explorer; data classes go to Egeria "
               "only when you press Send.")

# What Egeria holds for one key after a Send (`EgeriaDatabaseSurveyor.publish_confirmed_data_classes`).
SENT_VALIDATED, SENT_DEPRECATED, NOT_SENT, SEND_FAILED = "validated", "deprecated", "not_sent", "failed"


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
    """key -> what the newest Send says Egeria holds for it (`{state, why, relationship_guid, at}`). `{}` before any
    Send. A Send carries forward every key an earlier Send reported, so this is the whole history's latest word."""
    rows = registry.query_step_runs(slug=slug, step_key=STEP_KEY, entity_type="database", limit=1)
    m = (rows[0].get("metrics") or {}) if rows else {}
    held = m.get("assignments") or {}
    return held if isinstance(held, dict) else {}


def egeria_words(verdict: dict | None, sent: dict | None) -> str:
    """The row's Egeria state in words: what the last Send left, or what the next Send will do. '' for a row with no
    verdict and nothing sent (no new characters)."""
    choice = (verdict or {}).get("choice") or ""
    state = (sent or {}).get("state") or ""
    if choice == CONFIRM:
        if state == SENT_VALIDATED:
            return "assigned in Egeria (validated)"
        if state == NOT_SENT:
            return f"not sent: {sent.get('why') or 'no reason recorded'}"
        if state == SEND_FAILED:
            return f"send failed: {sent.get('why') or 'no reason recorded'} · will be tried on Send"
        return "will be assigned on Send"
    if choice == REJECT:
        if state == SENT_VALIDATED:
            return "will be deprecated on Send"
        if state == SENT_DEPRECATED:
            return "deprecated in Egeria"
        if state == SEND_FAILED and sent.get("action") == "deprecate":
            return f"deprecate failed: {sent.get('why') or 'no reason recorded'} · will be tried on Send"
        return ""
    if state == SENT_VALIDATED:
        return "assigned in Egeria (validated)"
    if state == SENT_DEPRECATED:
        return "deprecated in Egeria"
    return ""


def _verdict_view(ev: dict | None) -> dict | None:
    if not ev:
        return None
    return {"verdict": ev["choice"], "by": ev["author"], "at": ev["changed_at"], "run": ev.get("proposal_rule") or ""}


def _item(p: dict, verdicts: dict, sent: dict) -> dict:
    return {**p, "listed": True, "verdict": _verdict_view(verdicts.get(p["key"])),
            "egeria": egeria_words(verdicts.get(p["key"]), sent.get(p["key"]))}


def _counts(items: list[dict]) -> dict:
    confirmed = sum(1 for i in items if (i["verdict"] or {}).get("verdict") == CONFIRM)
    rejected = sum(1 for i in items if (i["verdict"] or {}).get("verdict") == REJECT)
    return {"proposed": len(items), "confirmed": confirmed, "rejected": rejected,
            "to_review": len(items) - confirmed - rejected}


def build_review(registry, slug: str) -> dict:
    """The proposals with each one's verdict and Egeria state, the verdicts no longer proposed, the counts, and how
    many changes the next Send would make (`to_send`). Read-only, RE's own rows."""
    run, proposals = class_proposals(registry, slug)
    verdicts = current_verdicts(registry, slug)
    sent = sent_state(registry, slug)
    items = [_item(p, verdicts, sent) for p in proposals]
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
            "to_send": len(to_validate) + len(to_deprecate), "stays": STAYS_WORDS}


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
    items = [_item(p, verdicts, sent) for p in proposals]
    return {"kind": KIND, "item": next(i for i in items if i["key"] == key), **_counts(items)}


def send_plan(registry, slug: str, *, proposals=None, verdicts=None, sent=None) -> tuple[str, list[dict], list[dict]]:
    """(the batch, the proposals to make or keep VALIDATED, the keys to set DEPRECATED) for the next Send.

    To validate: every proposal of the newest batch whose newest verdict is confirm (whatever an earlier Send did: the
    Send reads Egeria and changes nothing that is already VALIDATED). To deprecate: every key whose newest verdict is
    reject and that a Send reported VALIDATED. A match rejected before any Send is in neither: nothing goes to Egeria
    for it."""
    run, items = proposals if proposals is not None else class_proposals(registry, slug)
    verdicts = verdicts if verdicts is not None else current_verdicts(registry, slug)
    sent = sent if sent is not None else sent_state(registry, slug)
    to_validate = [{**p, "verdict": _verdict_view(verdicts[p["key"]])} for p in items
                   if (verdicts.get(p["key"]) or {}).get("choice") == CONFIRM]
    to_deprecate = []
    for k, ev in verdicts.items():
        held = sent.get(k) or {}
        if ev.get("choice") == REJECT and (held.get("state") == SENT_VALIDATED
                                           or (held.get("state") == SEND_FAILED and held.get("action") == "deprecate")):
            path, cls = split_key(k)
            to_deprecate.append({"key": k, "path": path, "data_class_qn": cls,
                                 "data_class_guid": str(held.get("class_guid") or ""),
                                 "column_guid": str(held.get("column_guid") or ""),
                                 "relationship_guid": str(held.get("relationship_guid") or ""),
                                 "verdict": _verdict_view(ev)})
    return run, to_validate, to_deprecate
