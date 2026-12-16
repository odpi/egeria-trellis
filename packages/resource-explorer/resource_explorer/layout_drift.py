"""Drift between two layout conformance checks of one file system (RE layout L3).

**Keep** (`keep`, called by the step host before the `fs_layout_conformance` result is stored): the step hands the host,
under `KEPT_VALUE_KEY`, each checked profile's conformance and part findings (slimmed) and its configuration record. The
host takes that key OUT of the result (so it is never stored with it, nor published) and keeps it in
`layout_findings_runs`: one row per chosen profile of the run, with its state, and one row with profile id '' for a run
that checked nothing. Only the newest two runs per file system are kept (`LAYOUT_FINDINGS_KEEP_RUNS`).

**Compare** (`compare`, for the Survey card): for each profile of the newest kept run, the run before it is compared with
pyegeria.layout's own `drift.diff`, fed from two outdirs rebuilt from the store (`classes.json` holding only `profile`
and `configuration`, `findings.jsonl` holding only the kept findings; Step 0 showed diff gives the same counts that way).
New, resolved, unchanged and changed, with the new and resolved lists capped and secret-looking names withheld.

The same record holds the units each profile recognised (`units`), which this module stores and never reads: they are
`layout_units`'.

**Absence is never "no change".** Every case where the two runs are not compared has its own words (`WORDS`), and "no
change" is said only when the two runs were compared and nothing was new, resolved or changed.

Paths stay in Resource Explorer. Nothing here contacts Egeria, opens a file of the surveyed tree, or publishes.
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

from resource_explorer.registry import LAYOUT_FINDINGS_KEEP_RUNS

STEP = "fs_layout_conformance"
#: The value key the step uses to hand its kept findings to the host (fs_layout_conformance.step.KEPT_VALUE_KEY).
KEPT_VALUE_KEY = "Layout Findings"
#: Set on the stored result when this run's findings could not be kept (the reason): the next comparison then says the
#: earlier findings are not kept, and the stored result says why.
NOT_KEPT_KEY = "Drift Not Kept"
#: The most entries of the new and of the resolved list the card is given; the counts are always whole.
LIST_CAP = 200

WORDS = {
    "retention": "compares the latest two checks; older ones are not kept",
    "no_runs": "not compared: no layout check has been kept yet",
    "first": "first check, nothing to compare yet",
    "latest_measured_nothing": "not compared: the latest check measured nothing ({reason})",
    "earlier_measured_nothing": "not compared: the earlier check measured nothing ({reason})",
    "earlier_did_not_check": "not compared: the earlier check didn't check this profile",
    "recognised_only": "recognised only, no findings to compare",
    "earlier_recognised_only": "not compared: the earlier check only recognised this profile, so it has no findings to compare",
    "not_here": "not compared: this layout doesn't start at this folder, so this check judged nothing",
    "earlier_not_here": "not compared: the earlier check judged nothing, because this layout doesn't start at this folder",
    "unreadable": "not compared: this check could not read this profile ({reason})",
    "earlier_unreadable": "not compared: the earlier check could not read this profile ({reason})",
    "too_many": "not compared: this check found {n:,} findings, more than the {cap:,} that are kept",
    "earlier_too_many": "not compared: the earlier check found {n:,} findings, more than the {cap:,} that are kept",
    "not_kept": "not compared: the earlier findings are no longer kept",
    "configuration_changed": "configuration changed, not compared: {what}",
    "configuration_unrecorded": "not compared: a check did not record its configuration",
    "major_version": "not compared: the profile's major version changed ({old} to {new})",
    "no_change": "no change since the earlier check",
    "changed": "{new:,} new · {resolved:,} resolved · {unchanged:,} unchanged ({changed:,} changed)",
}


# ── keep ──────────────────────────────────────────────────────────────────────────────────────────────────────────────

#: The step's state for a layout that does not start at this folder (fs_layout_conformance.step.NOT_HERE): nothing judged.
NOT_HERE = "not_here"


def not_here(registry, slug: str) -> set[str]:
    """The profiles whose layout the newest kept check found not to start at this folder."""
    runs = registry.layout_findings_runs(slug)
    return {r["profile_id"] for r in runs[0]["rows"] if r["state"] == NOT_HERE} if runs else set()


#: What a kept run keeps of each checked profile's block besides its findings: the score and counts the check card shows.
CHECK_SUMMARY_KEYS = ("score", "checked", "conformant", "findings_total")


def _rows_of(props: dict, kept: dict, state: str, reason: str) -> list[dict]:
    try:
        blocks = json.loads(props.get("Profiles") or "[]")
    except ValueError:
        blocks = None
    if not isinstance(blocks, list) or not blocks:
        return [{"profile_id": "", "state": "not_measured", "reason": reason or state or "nothing was measured"}]
    rows = []
    for b in blocks:
        pid = str(b.get("profile_id") or "")
        row = {"profile_id": pid, "state": b.get("state") or "unreadable", "reason": b.get("reason") or "",
               "profile_version": b.get("version") or "", "config_sha256": b.get("config_sha256") or ""}
        rec = kept.get(pid)
        if row["state"] in ("recognised_only", NOT_HERE) and isinstance(rec, dict):
            row["record"] = dict(rec)                      # its units (layout_units); it has no findings to compare
        if row["state"] == "checked":
            if not isinstance(rec, dict):
                row["reason"] = "the findings were not handed over"
                row["record"] = {}
            else:
                # The check's own score and counts beside its findings (RE layout L5): the comparison shows them as
                # Resource Explorer's own check, never as a parity score. Read by name; drift reads only its own keys.
                row["record"] = {**rec, "check": {k: b.get(k) for k in CHECK_SUMMARY_KEYS}}
                findings = rec.get("findings")
                row["findings_count"] = len(findings) if isinstance(findings, list) else None
                if rec.get("too_many"):
                    row["reason"] = f"too many findings to keep: {int(rec['too_many'])}"
        if row.get("record"):
            row["record"]["walk_run"] = str(props.get("asOf") or "")       # which walk the units were recognised on
        rows.append(row)
    return rows


def keep(registry, slug: str, run: str, annotations) -> list[str]:
    """Take the kept findings out of the step's annotations (in place) and keep them for this run. Returns the runs
    removed by retention. A store that fails does not stop the result from being stored: the card then says the earlier
    findings are not kept."""
    taken = [a.resource_properties.pop(KEPT_VALUE_KEY, None) for a in annotations]     # out first, whatever follows
    rows: list[dict] = []
    for a, raw in zip(annotations, taken):
        props = a.resource_properties
        try:
            kept = json.loads(raw) if raw else {}
        except ValueError:
            kept = {}
        env = a.envelope
        rows += _rows_of(props, kept if isinstance(kept, dict) else {}, env.result_state.value, env.result_state_reason or a.summary)
    if not rows:
        rows = [{"profile_id": "", "state": "not_measured", "reason": "the step returned no result"}]
    seen, unique = set(), []
    for r in rows:                                 # one row per (run, profile id)
        if r["profile_id"] not in seen:
            seen.add(r["profile_id"])
            unique.append(r)
    return registry.record_layout_findings_run(slug, run, unique)


# ── compare ───────────────────────────────────────────────────────────────────────────────────────────────────────────

def _outdir(base: Path, name: str, record: dict) -> Path:
    d = base / name
    d.mkdir()
    (d / "classes.json").write_text(json.dumps({"profile": record.get("profile"), "configuration": record.get("configuration")}),
                                    encoding="utf-8")
    with open(d / "findings.jsonl", "w", encoding="utf-8") as fh:
        fh.writelines(json.dumps(f, sort_keys=True) + "\n" for f in record.get("findings") or [])
    return d


def _withheld(items: list[dict]) -> list[dict]:
    from resource_explorer.layout_conformance_host import WITHHELD
    from resource_explorer.surveyors.filesystem.walk_extensions import looks_secret

    out = []
    for f in items:
        p = str(f.get("path", ""))
        x = {k: f.get(k) for k in ("path", "kind", "status", "rule_id", "reason") if k in f}
        if looks_secret(p.rpartition("/")[2]):
            x["path"] = WITHHELD
        out.append(x)
    return out


def _what_changed(change: dict) -> str:
    from trellis_layout.recognizer.drift import config_headline

    words = config_headline(change)
    return words.split(": ", 1)[1] if ": " in words else words


def diff_records(old: dict, new: dict) -> dict:
    """pyegeria's drift.diff over two kept records. Returns {state, words, ...}: state `compared`, `configuration_changed`,
    `configuration_unrecorded` or `major_version`."""
    from trellis_layout.recognizer.drift import DriftError, diff

    with tempfile.TemporaryDirectory(prefix="re-layout-drift-") as tmp:
        base = Path(tmp)
        try:
            d = diff(_outdir(base, "old", old), _outdir(base, "new", new))
        except DriftError:
            po, pn = old.get("profile") or {}, new.get("profile") or {}
            return {"state": "major_version",
                    "words": WORDS["major_version"].format(old=po.get("version", "?"), new=pn.get("version", "?"))}
    if "configuration_change" in d:
        change = d["configuration_change"]
        if change.get("status") == "CONFIGURATION UNRECORDED":
            return {"state": "configuration_unrecorded", "words": WORDS["configuration_unrecorded"]}
        return {"state": "configuration_changed", "words": WORDS["configuration_changed"].format(what=_what_changed(change)),
                "configuration_change": change}
    c = d["counts"]
    words = WORDS["no_change"] if not (c["new"] or c["resolved"] or c["changed"]) else WORDS["changed"].format(**c)
    return {"state": "compared", "words": words, "counts": c,
            "new": _withheld(d["new"][:LIST_CAP]), "resolved": _withheld(d["resolved"][:LIST_CAP]),
            "changed_items": _withheld([x for x in d["unchanged"] if x.get("changed")][:LIST_CAP]),
            "new_more": max(0, len(d["new"]) - LIST_CAP), "resolved_more": max(0, len(d["resolved"]) - LIST_CAP)}


def compare_row(row: dict, earlier_rows: list[dict] | None) -> dict:
    """One profile of the newest run against the run before it (`earlier_rows`: that run's rows, None when there is
    none). Returns {profile_id, state, words, ...}."""
    pid = row["profile_id"]
    base = {"profile_id": pid, "version": row.get("profile_version", "")}
    cap = _kept_cap()
    rec = row.get("record") or {}
    if row["state"] == "recognised_only":
        return {**base, "state": "recognised_only", "words": WORDS["recognised_only"]}
    if row["state"] == NOT_HERE:
        return {**base, "state": NOT_HERE, "words": WORDS["not_here"]}
    if row["state"] != "checked":
        return {**base, "state": "unreadable", "words": WORDS["unreadable"].format(reason=row.get("reason") or "unreadable")}
    if rec.get("too_many"):
        return {**base, "state": "too_many", "words": WORDS["too_many"].format(n=int(rec["too_many"]), cap=cap)}
    if not isinstance(rec.get("findings"), list):
        return {**base, "state": "not_kept", "words": WORDS["unreadable"].format(reason=row.get("reason") or "the findings were not kept")}
    if earlier_rows is None:
        return {**base, "state": "first", "words": WORDS["first"]}
    run_level = next((r for r in earlier_rows if r["profile_id"] == ""), None)
    if run_level is not None:
        return {**base, "state": "earlier_measured_nothing",
                "words": WORDS["earlier_measured_nothing"].format(reason=run_level.get("reason") or "no reason recorded")}
    prev = next((r for r in earlier_rows if r["profile_id"] == pid), None)
    if prev is None:
        return {**base, "state": "earlier_did_not_check", "words": WORDS["earlier_did_not_check"]}
    if prev["state"] == "recognised_only":
        return {**base, "state": "earlier_recognised_only", "words": WORDS["earlier_recognised_only"]}
    if prev["state"] == NOT_HERE:
        return {**base, "state": "earlier_not_here", "words": WORDS["earlier_not_here"]}
    if prev["state"] != "checked":
        return {**base, "state": "earlier_unreadable",
                "words": WORDS["earlier_unreadable"].format(reason=prev.get("reason") or "unreadable")}
    prec = prev.get("record") or {}
    if prec.get("too_many"):
        return {**base, "state": "earlier_too_many", "words": WORDS["earlier_too_many"].format(n=int(prec["too_many"]), cap=cap)}
    if not isinstance(prec.get("findings"), list):
        return {**base, "state": "not_kept", "words": WORDS["not_kept"]}
    return {**base, **diff_records(prec, rec)}


def _kept_cap() -> int:
    try:
        from fs_layout_conformance.step import MAX_KEPT_FINDINGS
    except ImportError:                       # the step is not installed here: the words still need a number
        return 100_000
    return int(MAX_KEPT_FINDINGS)


def compare(registry, slug: str) -> dict:
    """The Survey card's drift: {retention, latest_run, earlier_run, state, words, profiles: [compare_row ...]}."""
    runs = registry.layout_findings_runs(slug)
    out = {"slug": slug, "retention": WORDS["retention"], "keep_runs": LAYOUT_FINDINGS_KEEP_RUNS,
           "latest_run": runs[0]["run_id"] if runs else "", "earlier_run": runs[1]["run_id"] if len(runs) > 1 else ""}
    if not runs:
        return {**out, "state": "no_runs", "words": WORDS["no_runs"], "profiles": []}
    latest = runs[0]["rows"]
    run_level = next((r for r in latest if r["profile_id"] == ""), None)
    if run_level is not None:
        return {**out, "state": "latest_measured_nothing", "profiles": [],
                "words": WORDS["latest_measured_nothing"].format(reason=run_level.get("reason") or "no reason recorded")}
    earlier = runs[1]["rows"] if len(runs) > 1 else None
    return {**out, "state": "compared" if earlier is not None else "first", "words": "",
            "profiles": [compare_row(r, earlier) for r in latest]}
