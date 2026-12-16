"""The units a file system's layout profiles recognised (a campaign, a design point, a package), from the newest kept run
of the `fs_layout_conformance` step.

The step hands every component finding to the host beside the findings kept for drift, and `layout_drift.keep` stores
them in the same record (`layout_findings_runs.record_json`, key `units`). This module reads them back. Units stay in
Resource Explorer: they are not in the stored step result and are not published.

**Absence is never "none".** "No units recognised" is said only when a profile ran, its units were kept and there were
none; every other case has its own words (`WORDS`). A unit with a secret-looking name in its path is counted and shown
without its path, its parent or the values in its name.

Nothing here contacts Egeria or opens a file of the surveyed tree.
"""
from __future__ import annotations

from resource_explorer import layout_profile_choice
from resource_explorer.layout_conformance_host import WITHHELD
from resource_explorer.layout_drift import NOT_HERE
from resource_explorer.surveyors.filesystem.walk_extensions import looks_secret

WORDS = {
    "no_profile": "no units: no layout profile is chosen for this file system",
    "no_walk": "no units: no walk has kept per-file rows yet, so walk first",
    "not_run": "no units: the layout check has not been run yet",
    "measured_nothing": "no units: the newest layout check measured nothing ({reason})",
    "none": "no units recognised",
    "before_units": "units not kept: this check ran before Resource Explorer kept them; check the layout again",
    "too_many": "units not kept: {n:,} were recognised, more than are kept for one profile",
    "unreadable": "units not kept: the check could not read this profile ({reason})",
    "not_kept": "units not kept: they could not be read from the check ({reason})",
    "profile_not_run": "no units: the newest layout check did not include this profile; check the layout again",
}


def label_of(unit: dict) -> str:
    """What a unit is called: the profile's own word for it (`yields`), else its kind."""
    return str(unit.get("yields") or unit.get("kind") or "unit").replace("-", " ")


def _plural(label: str) -> str:
    if label.endswith("y") and label[-2:-1] not in "aeiou":
        return label[:-1] + "ies"
    return label + ("es" if label.endswith(("s", "x", "ch", "sh")) else "s")


def count_words(units: list[dict]) -> tuple[list[dict], str]:
    """([{label, count}], "2 campaigns, 66 design points recognised"): whole units before their parts."""
    counts: dict[str, int] = {}
    for u in sorted(units, key=lambda u: bool(u.get("part_of"))):
        counts[label_of(u)] = counts.get(label_of(u), 0) + 1
    words = ", ".join(f"{n:,} {label if n == 1 else _plural(label)}" for label, n in counts.items())
    return [{"label": label, "count": n} for label, n in counts.items()], f"{words} recognised" if words else WORDS["none"]


def _shown(unit: dict) -> dict:
    out = {k: unit[k] for k in ("finding_id", "path", "kind", "part_of", "rule_id", "yields", "tokens") if k in unit}
    if any(looks_secret(part) for part in str(unit.get("path", "")).split("/")):
        out = {k: v for k, v in out.items() if k not in ("part_of", "tokens")}
        out["path"] = WITHHELD.replace("a file", "a unit")
    return {**out, "label": label_of(unit)}


def _profile(row: dict, chosen: list[str], limit: int | None) -> dict:
    rec = row.get("record") or {}
    out = {"profile_id": row["profile_id"], "version": row.get("profile_version") or "",
           "chosen": row["profile_id"] in chosen, "walk_run": rec.get("walk_run") or "",
           "count": None, "counts": [], "units": [], "more": 0}

    def absent(state: str, **fmt) -> dict:
        return {**out, "state": state, "words": WORDS[state].format(**fmt)}

    if row["state"] not in ("checked", "recognised_only", NOT_HERE):
        return absent("unreadable", reason=row.get("reason") or "no reason recorded")
    if "units" not in rec:
        return absent("before_units")
    if rec.get("units_too_many"):
        return {**absent("too_many", n=int(rec["units_too_many"])), "count": int(rec["units_too_many"])}
    if not isinstance(rec["units"], list):
        return absent("not_kept", reason=rec.get("units_unreadable") or "no reason recorded")
    units = rec["units"]
    counts, words = count_words(units)
    shown = units if limit is None else units[:limit]
    return {**out, "state": "recognised" if units else "none", "words": words, "count": len(units), "counts": counts,
            "units": [_shown(u) for u in shown], "more": len(units) - len(shown)}


def units_of(registry, slug: str, limit: int | None = None) -> dict:
    """The newest kept run's units: {slug, state, words, run, profiles: [...]}. `state` is `kept` when that run has a row
    per profile, else why there is nothing to list. Each profile says its version, the walk its units came from
    (`walk_run`, which is that walk's time), `count`, `counts` by label and at most `limit` units (`more` counts the
    rest); a profile chosen since that run is listed as not run."""
    chosen = layout_profile_choice.chosen(registry, slug)
    runs = registry.layout_findings_runs(slug)
    newest = runs[0] if runs else {"run_id": "", "rows": []}
    rows = [r for r in newest["rows"] if r["profile_id"]]
    out = {"slug": slug, "run": newest["run_id"], "profiles": []}
    if rows:
        seen = {r["profile_id"] for r in rows}
        waiting = [{"profile_id": p, "version": "", "chosen": True, "walk_run": "", "count": None, "counts": [], "units": [],
                    "more": 0, "state": "profile_not_run", "words": WORDS["profile_not_run"]}
                   for p in chosen if p not in seen]
        return {**out, "state": "kept", "words": "", "profiles": [_profile(r, chosen, limit) for r in rows] + waiting}
    state = ("no_profile" if not chosen else "no_walk" if not registry.list_filesystem_walk_runs(slug)
             else "measured_nothing" if newest["rows"] else "not_run")
    reason = newest["rows"][0].get("reason") if newest["rows"] else ""
    return {**out, "state": state, "words": WORDS[state].format(reason=reason or "no reason recorded")}
