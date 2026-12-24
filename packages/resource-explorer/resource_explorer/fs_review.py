"""Curate's review of a file system's proposals (C3, walk D3 / F-2): a person confirms or rejects each one.

Two lists, both RE's own records (nothing here calls Egeria):

* **folder descriptions**: the newest walk's `folder_narratives` (each README-type file's title and first paragraph,
  `walk_extensions.folder_narratives`), one proposal per narrative file;
* **data-class matches**: the newest `file_data_class_match` run's kept rows whose verdict is matched or partial_match
  (`file_class_match.PROPOSED_VERDICTS`: a profiled column that matches a data class Egeria holds), one proposal per file,
  column and class. TR-107: no_match and unmatched_patterned are findings, not proposals; the review only counts the
  patterned ones.

**The verdict store** is `resource_scope_events` (the signed, append-only selection record Curate's other choices already
use), not a new table. Its `locator` is free text, so a proposal's key (a file path, a column and a class) fits; its
`kind` says which list (`fs_folder_description`, `fs_data_class`, registered in `ProjectRegistry.OTHER_CHOICE_KINDS`,
so `current_resource_scope` never counts them as scope); `choice` is `confirm` or `reject`; `author` and `changed_at`
sign it; `proposal_rule` carries the run that proposed it (the walk's run id, or the match run's time). The newest row
for a key is the verdict; every earlier one stays. The database's own confirm/override store is
`catalogue_scope_events`, keyed by schema and table, which cannot hold a file path and a column: that is why it is not
reused.

**A re-run keeps verdicts** whose key is proposed again (the key holds no run id). A verdict whose proposal is no longer
proposed is listed as "no longer proposed", with who gave it and which run proposed it: never dropped.

A confirmed folder description stays in RE: it is not written to Egeria. A confirmed data-class match is written by
`EgeriaFileSystemSurveyor.publish_confirmed_data_classes` as a note on the file, and `file_column_links` links the column
itself to the data class once Egeria lists it.
"""
from __future__ import annotations

import logging

log = logging.getLogger(__name__)

KIND_FOLDER = "fs_folder_description"
KIND_CLASS = "fs_data_class"
KINDS = (KIND_FOLDER, KIND_CLASS)
CONFIRM, REJECT = "confirm", "reject"
VERDICTS = (CONFIRM, REJECT)

#: What the band says about the verdict whose proposal a later run did not make again.
GONE_WORDS = "no longer proposed"
#: One line under the band: where a confirmed proposal goes (TR-71: this is the only explanation).
STAYS_WORDS = "Confirmed descriptions stay in Resource Explorer; confirmed data classes go to Egeria with the page's next Publish, on Describe, and are linked to their column once Egeria lists it."


class ReviewRefused(ValueError):
    """A verdict this review cannot record (unknown kind, a key nobody proposes now)."""


# ── the proposals ───────────────────────────────────────────────────────────────────────────────────────────────

def folder_proposals(registry, slug: str) -> tuple[str, list[dict]]:
    """(the walk run that proposed them, one proposal per narrative file with something to say), from the newest stored
    walk that looked for narratives. `("", [])` when no walk has."""
    from resource_explorer.surveyors.filesystem import narrative_docs

    got = narrative_docs.newest_narratives(registry, slug)
    if not got:
        return "", []
    run, entries = got
    out = []
    for e in entries:
        key = str(e.get("file") or "")
        if not key or not (e.get("title") or e.get("description")):
            continue
        out.append({"key": key, "folder": str(e.get("folder") or ""), "title": str(e.get("title") or ""),
                    "description": str(e.get("description") or ""), "file": key})
    return run, out


def _sample_provenance(sample) -> dict:
    """How a match sampled (strategy, rows read, total rows, when), without any value it read; {} when not recorded."""
    if not isinstance(sample, dict):
        return {}
    keep = {"strategy": "strategy", "sample_rows": "sampleRows", "total_rows": "totalRows", "sampled_at": "sampledAt"}
    return {out: sample[k] for k, out in keep.items() if sample.get(k) not in (None, "")}


def class_proposals(registry, slug: str) -> tuple[str, list[dict], dict]:
    """(the match run's time, one proposal per data-class match, the run's counts), from the newest
    `file_data_class_match` run. `("", [], counts)` when it never ran.

    TR-107 R1: a proposal is a kept row whose verdict is in `file_class_match.PROPOSED_VERDICTS` (matched,
    partial_match). no_match and unmatched_patterned are findings: never proposed, only counted (`patterned`).
    The counts: `columns_not_kept` (an old run's `matches_not_kept`, read as columns), `matched_not_kept` (None for an
    old run, which never counted it) and `patterned` (the run's unmatched_patterned columns)."""
    from resource_explorer.surveyors.filesystem import file_class_match as fcm

    rows = registry.query_step_runs(slug=slug, step_key=fcm.STEP_KEY, entity_type="filesystem", limit=1)
    m = (rows[0].get("metrics") or {}) if rows else {}
    counts = {"columns_not_kept": fcm.columns_not_kept(m), "matched_not_kept": fcm.matched_not_kept(m),
              "patterned": int((m.get("verdicts") or {}).get("unmatched_patterned") or 0)}
    if not m:
        return "", [], counts
    out = []
    for d in m.get("matches") or []:
        if d.get("verdict") not in fcm.PROPOSED_VERDICTS:
            continue
        cls = d.get("matched_qualified_name") or d.get("matched_guid") or ""
        file_path, column = str(d.get("file_path") or ""), str(d.get("column") or "")
        if not (file_path and column and cls):
            continue
        out.append({"key": f"{file_path}::{column}::{cls}", "file": file_path, "column": column,
                    "data_class": str(d.get("matched_display_name") or cls), "data_class_guid": str(d.get("matched_guid") or ""),
                    "confidence": d.get("confidence"), "privacy_relevant": bool(d.get("privacy_relevant")),
                    # TR-126: where the values came from, when RE read them for matching only (an Egeria-profiled file)
                    "read_note": str(d.get("read_note") or ""),
                    # What the match measured, as fractions, and how it sampled: never a value it read.
                    "match_verdict": str(d.get("verdict") or ""), "conformance": d.get("sampled_conformance"),
                    "coverage": d.get("value_coverage"), "sample": _sample_provenance(d.get("sample"))})
    return str(m.get("ran_at") or ""), out, counts


# ── the verdicts ────────────────────────────────────────────────────────────────────────────────────────────────

def current_verdicts(registry, slug: str, kinds: tuple[str, ...] = KINDS) -> dict[str, dict[str, dict]]:
    """kind -> key -> the newest verdict row (who, when, which choice, which run proposed it), for the `kinds` asked for
    only. TR-107 S3 P2: the registry reads only this resource's verdict rows of those kinds, newest per key AMONG them (a
    later clear or another kind's event on the same locator never hides a verdict; the larger id wins), each kind's keys
    in the order of their first verdict, as the old read-everything-and-filter loop kept them."""
    out: dict[str, dict[str, dict]] = {k: {} for k in kinds}
    for ev in registry.newest_resource_scope_choices("filesystem", slug, kinds=tuple(kinds), choices=VERDICTS):
        out[ev["kind"]][ev["locator"]] = ev
    return out


def _verdict_view(ev: dict | None) -> dict | None:
    if not ev:
        return None
    return {"verdict": ev["choice"], "by": ev["author"], "at": ev["changed_at"], "run": ev.get("proposal_rule") or ""}


def _item(p: dict, verdicts: dict[str, dict]) -> dict:
    """One proposal as a section's `items` lists it."""
    return {**p, "listed": True, "verdict": _verdict_view(verdicts.get(p["key"]))}


def _with_egeria_words(registry, slug: str, run: str, items: list[dict]) -> list[dict]:
    """Each data-class row with what Egeria holds of it, in words."""
    from resource_explorer import file_column_links

    links, notes = file_column_links.held(registry, slug), file_column_links.class_notes(registry, slug, run)
    return [{**i, "egeria": file_column_links.row_words(
        links.get(f"{file_column_links.CLASS}|{i['key']}"), (i["verdict"] or {}).get("verdict") or "", notes.get(i["key"]),
        partial=i.get("match_verdict") == "partial_match")} for i in items]


def _counts(items: list[dict]) -> dict:
    confirmed = sum(1 for i in items if (i["verdict"] or {}).get("verdict") == CONFIRM)
    rejected = sum(1 for i in items if (i["verdict"] or {}).get("verdict") == REJECT)
    return {"proposed": len(items), "confirmed": confirmed, "rejected": rejected,
            "to_review": len(items) - confirmed - rejected}


def _section(kind: str, run: str, proposals: list[dict], verdicts: dict[str, dict], *, not_kept: int = 0,
             **counts) -> dict:
    items = [_item(p, verdicts) for p in proposals]
    here = {p["key"] for p in proposals}
    gone = [{"key": k, "listed": False, "words": GONE_WORDS, "verdict": _verdict_view(ev),
             **_gone_fields(kind, k)} for k, ev in verdicts.items() if k not in here]
    return {"kind": kind, "run": run, "items": items, "gone": gone, "not_kept": not_kept, **counts, **_counts(items)}


def _gone_fields(kind: str, key: str) -> dict:
    """What a vanished proposal can still say about itself: its key's own parts."""
    if kind == KIND_CLASS:
        file_path, _, rest = key.partition("::")
        column, _, cls = rest.partition("::")
        return {"file": file_path, "column": column, "data_class": cls}
    return {"file": key, "folder": key.rpartition("/")[0], "title": "", "description": ""}


def build_review(registry, slug: str) -> dict:
    """Both lists with each proposal's verdict, and the counts the collapsed band reads. Read-only."""
    verdicts = current_verdicts(registry, slug)
    f_run, f_items = folder_proposals(registry, slug)
    c_run, c_items, c_counts = class_proposals(registry, slug)
    folders = _section(KIND_FOLDER, f_run, f_items, verdicts[KIND_FOLDER])
    # `not_kept` keeps its meaning (columns the run did not keep); the "showing … of N matches" line reads matched_not_kept
    classes = _section(KIND_CLASS, c_run, c_items, verdicts[KIND_CLASS], not_kept=c_counts["columns_not_kept"],
                       matched_not_kept=c_counts["matched_not_kept"], patterned=c_counts["patterned"])
    for part in ("items", "gone"):
        classes[part] = _with_egeria_words(registry, slug, c_run, classes[part])
    return {"folders": folders, "classes": classes,
            "to_review": folders["to_review"] + classes["to_review"],
            "confirmed": folders["confirmed"] + classes["confirmed"],
            "proposed": folders["proposed"] + classes["proposed"], "stays": STAYS_WORDS}


def save_verdict(registry, slug: str, *, kind: str, key: str, verdict: str, author: str) -> dict:
    """Record one signed verdict. Refuses a kind this review does not have, a verdict that is not confirm or reject,
    and a key nobody proposes now (a verdict is on a proposal that stands).

    TR-107 S3 P3: returns the delta, not a rebuilt review: `{kind, item, proposed, confirmed, rejected, to_review}`.
    `item` is the changed row exactly as its section's `items` lists it; the counts are that section's, from the
    proposals the refusal check read and this kind's verdicts read after the write. The other section is not read (a
    data-class verdict never decodes the walks). Only this row and these counts are fresh: another reviewer's verdict
    on another row, or a newer run's proposals, show at the next read of the review."""
    if kind not in KINDS:
        raise ReviewRefused(f"'{kind}' is not something this review holds")
    if verdict not in VERDICTS:
        raise ReviewRefused(f"a verdict is one of {', '.join(VERDICTS)}")
    if kind == KIND_FOLDER:
        run, items = folder_proposals(registry, slug)
    else:
        run, items, _ = class_proposals(registry, slug)
    if key not in {p["key"] for p in items}:
        raise ReviewRefused(f"'{key}' is not proposed now")
    registry.append_resource_scope_event("filesystem", slug, locator=key, kind=kind, choice=verdict, source="proposal",
                                         proposal_rule=run, author=author)
    verdicts = current_verdicts(registry, slug, (kind,))[kind]
    items = [_item(p, verdicts) for p in items]
    item = next(i for i in items if i["key"] == key)
    if kind == KIND_CLASS:
        (item,) = _with_egeria_words(registry, slug, run, [item])
    return {"kind": kind, "item": item, **_counts(items)}


def confirmed_classes(registry, slug: str) -> tuple[str, list[dict]]:
    """(the match run, the proposals a person confirmed and the newest run still proposes). A rejected, unreviewed or
    no-longer-proposed match is never in it."""
    run, items, _ = class_proposals(registry, slug)
    verdicts = current_verdicts(registry, slug, (KIND_CLASS,))[KIND_CLASS]
    return run, [{**p, "verdict": _verdict_view(verdicts[p["key"]])} for p in items
                 if (verdicts.get(p["key"]) or {}).get("choice") == CONFIRM]


def waiting(registry, slug: str) -> int:
    """How many confirmed data-class matches the newest publish does not say Egeria holds, and rejected ones whose link the
    next Publish withdraws."""
    from resource_explorer import file_column_links

    run, confirmed = confirmed_classes(registry, slug)
    held = file_column_links.class_notes(registry, slug, run) if confirmed else {}
    return sum(1 for c in confirmed if c["key"] not in held) + file_column_links.to_withdraw(registry, slug, file_column_links.CLASS)
