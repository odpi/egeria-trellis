"""Egeria's findings from a folder layout specification survey (its 0583 model) beside Resource Explorer's full check of
the same profile, over the same folder (`layout_compare.compare` has shown the fingerprints equal before this runs).

Resource Explorer's side is `layout_full_check.run`: the profile's own check, every rule, names only. pyegeria's
`check_layout` follows the older layout model and is not used, and Egeria's checker is not ported.

**Pairing.** An entry that is there pairs by path, whatever each side calls the fault. A missing item pairs on the folder
and the expected name: Resource Explorer's path includes the missing name, Egeria's is the folder.

**What is left over:**
  * Egeria's, on something the profile hides, or about what is inside a file: Only Egeria;
  * Egeria's, on something the profile allows: a difference (the published layout says something else than the profile);
  * Resource Explorer's, explained by an item of the specification's own not-carried list: a known gap. An item explains a
    finding only when it names the finding's rule, or a folder pattern the finding is in; having a list is not enough
    (`explained_by`);
  * Resource Explorer's, when Egeria listed fewer violations than it counted: not listed, never a difference;
  * any other: a difference.
"""
from __future__ import annotations

import unicodedata

from pyegeria.core import egeria_layout_names as names

from resource_explorer import layout_full_check

CONTENT = "content"
CONTENT_KINDS = (names.VIOLATION_MISSING_CONTENT_FIELD, names.VIOLATION_INVALID_CONTENT_VALUE,
                 names.VIOLATION_UNREADABLE_CONTENT)

# The forms of a not-carried item (pyegeria.layout.specification, `_Builder.skip`).
_CONTENTS = " contents"
_SOME_FOLDERS = " in some folders"
_HOLDS_ONE_OF = "holds one of: "


def _nfc(text) -> str:
    return unicodedata.normalize("NFC", str(text or "").rstrip("/"))


def _above(path: str) -> list[str]:
    """The folders above `path`, the nearest first and the surveyed folder ("") last."""
    out = []
    while path:
        path = path.rpartition("/")[0]
        out.append(path)
    return out


def _explains(item: dict, finding: dict, patterns: dict, present: set, required_folders: dict) -> bool:
    from resource_explorer.layout_compare import _accepted_everywhere, _name_matches

    what, path = str(item.get("item") or ""), _nfc(finding["path"])
    rule, status = finding.get("rule_id") or "", finding.get("status") or ""
    above = _above(path)
    if rule and what == rule:
        return True
    if rule and what == rule + _SOME_FOLDERS:
        # Egeria asks it of the other folders, so the rule's name alone says nothing: this folder must hold one of them.
        _, found, listed = str(item.get("what") or "").partition(_HOLDS_ONE_OF)
        folder = above[0] if above else ""
        return bool(found) and any(f"{folder}/{name.strip()}".lstrip("/") in present for name in listed.split(","))
    if item.get("files") and item.get("folders"):
        return status == "unexpected" and _accepted_everywhere(path, item)
    if what.endswith(_CONTENTS):
        # Only what such a folder requires is checked, so an item missing right in it is not explained, nor is anything
        # in a folder it requires: Egeria looks inside that one.
        pattern = what.removesuffix(_CONTENTS)
        top = pattern == names.TOP_FOLDER
        key = names.TOP_FOLDER if top else f"{getattr(patterns.get(pattern), 'pattern', '')}/"
        for folder in above[1:] if status == "missing" else above:
            if folder != "" if top else not _matches(patterns, pattern, folder):
                continue
            child, _, deeper = path.removeprefix(f"{folder}/" if folder else "").partition("/")
            return not (deeper and any(_name_matches(p, child) for p in required_folders.get(key, ())))
        return False
    # "<pattern id> (<tokens>)": the pattern itself was left out, with everything below it.
    pattern = what.partition(" (")[0]
    return pattern in patterns and any(_matches(patterns, pattern, folder) for folder in [path, *above])


def _matches(patterns: dict, pattern_id: str, folder: str) -> bool:
    pattern = patterns.get(pattern_id)
    return bool(folder) and pattern is not None and pattern.match(folder) is not None


def explained_by(finding: dict, not_carried: list[dict], patterns: dict, present: set,
                 required_folders: dict | None = None) -> dict | None:
    """The not-carried item that explains this finding of Resource Explorer's own, or None. `patterns`: the profile's path
    patterns by id; `present`: every path in the folder; `required_folders`: `Prepared.required_folders`."""
    return next((n for n in not_carried if _explains(n, finding, patterns, present, required_folders or {})), None)


def _partners(violation: dict, findings: list[dict]) -> list[int]:
    """Which of Resource Explorer's findings are the same fault as Egeria's violation (their places in `findings`)."""
    from resource_explorer.layout_compare import _name_matches

    where = _nfc(violation.get(names.OFFENDING_PATH))
    if violation.get(names.VIOLATION_TYPE) != names.VIOLATION_MISSING_REQUIRED:
        return [i for i, f in enumerate(findings) if f["status"] != "missing" and _nfc(f["path"]) == where]
    pattern = str(violation.get(names.EXPECTED_PATTERN) or "")

    def on_the_way(path: str) -> bool:
        return any(p.rpartition("/")[0] == where and _name_matches(pattern, p.rpartition("/")[2])
                   for p in [path, *_above(path)] if p)

    out = [i for i, f in enumerate(findings) if f["status"] == "missing" and on_the_way(_nfc(f["path"]))]
    if out:
        return out
    # The full check reports a misnamed entry once, not as a missing one too (`FullCheck.has`).
    expected = _nfc(pattern).lower()
    return [i for i, f in enumerate(findings) if f["status"] == "misnamed"
            and _nfc(f["path"]).rpartition("/")[0] == where
            and ("{" in pattern or _nfc(f["path"]).rpartition("/")[2].lower() == expected)]


def _rule_note(violation: dict, profile_id: str) -> str:
    """Which other layout a rule came from (`<profile>:<rule>`), when it is not the folder's own."""
    owner, found, _ = str(violation.get(names.RULE_ID) or "").partition(":")
    return f"a rule of {owner}" if found and profile_id and owner != profile_id else ""


def _egeria_row(violation: dict, mine: list[dict], profile_id: str) -> dict:
    from resource_explorer.layout_compare import finding_id, pair_key

    key = pair_key(violation)
    row = {"finding_id": finding_id(key), names.VIOLATION_TYPE: key[0], names.OFFENDING_PATH: key[1],
           "resource_explorer": mine[0] if mine else None, "egeria": violation}
    if note := _rule_note(violation, profile_id):
        row["note"] = note
    return row


def _own_row(finding: dict) -> dict:
    return {"finding_id": finding["finding_id"], names.OFFENDING_PATH: finding["path"], "kind": finding["status"],
            "rule_id": finding["rule_id"], "resource_explorer": finding, "egeria": None, "only": "resource_explorer",
            "note": f"rule {finding['rule_id']}" if finding["rule_id"] else ""}


def group(violations: list[dict], check: layout_full_check.FullCheck, entries: list[str], *, not_carried: list[dict],
          patterns: dict, profile_id: str, capped: bool, required_folders: dict | None = None) -> dict:
    """The groups: agree, disagreement, egeria_only, known_gap, and not_listed when Egeria's list was cut short."""
    from resource_explorer.layout_compare import pair_key

    present = {_nfc(e.removesuffix("\tsymlink")) for e in entries}
    agree, differ, only, paired = [], [], [], set()
    for violation in {pair_key(v): v for v in violations}.values():
        if violation.get(names.VIOLATION_TYPE) in CONTENT_KINDS:
            # Never paired: a finding of Resource Explorer's on the same file is about its name or place.
            only.append({**_egeria_row(violation, [], profile_id), "only": "egeria", "why": CONTENT})
            continue
        places = _partners(violation, check.findings)
        paired.update(places)
        row = _egeria_row(violation, [check.findings[i] for i in places], profile_id)
        if places:
            agree.append(row)
        elif check.why_not(violation) == layout_full_check.HIDDEN:
            only.append({**row, "only": "egeria", "why": layout_full_check.HIDDEN})
        else:
            differ.append({**row, "only": "egeria"})
    gaps, left = [], []
    for i, finding in enumerate(check.findings):
        if i in paired:
            continue
        item = explained_by(finding, not_carried, patterns, present, required_folders)
        if item is None:
            left.append(_own_row(finding))
            continue
        gaps.append({**finding, "gap": None, "owner": "", "direction": "", "kind": finding["status"],
                     "note": f"rule {finding['rule_id']} · Egeria will not check {item.get('item')}: {item.get('what')}"})
    out = {"agree": agree, "disagreement": differ, "egeria_only": only, "known_gap": gaps}
    if capped:
        out["not_listed"] = left
    else:
        differ += left
    for rows in (agree, differ, only):
        rows.sort(key=lambda r: (r[names.OFFENDING_PATH], r["finding_id"]))
    gaps.sort(key=lambda r: (r["path"], r["finding_id"]))
    return out


def looked_note(egeria, entries: list[str]) -> str:
    """Said when Egeria looked at under half of the folder's entries, so a high score is not read as the whole folder's.
    Names that start with a dot are left out: Egeria skips them."""
    if egeria.checked_count is None:
        return ""
    looked = egeria.checked_count + (egeria.unchecked_count or 0)
    total = sum(not any(part.startswith(".") for part in e.removesuffix("\tsymlink").split("/")) for e in entries)
    if looked * 2 >= total:
        return ""
    return (f"Egeria looked at {looked:,} of {total:,} entries. It doesn't look inside a folder that is unexpected or "
            "marked not checked")


def result(egeria, check: layout_full_check.FullCheck, here, *, not_carried: list[dict], patterns: dict,
           profile_id: str, required_folders: dict | None = None) -> dict:
    """The comparison of a specification survey, in the same form as `layout_compare.compare`'s."""
    from resource_explorer import layout_compare as lc

    capped = egeria.list_complete is False
    rows = group(egeria.findings, check, here.entries, not_carried=not_carried, patterns=patterns, profile_id=profile_id,
                 capped=capped, required_folders=required_folders)
    rows["known_gap"], caught = lc.caught_elsewhere(rows["known_gap"], egeria.nested_rules)
    out = {"state": lc.COMPARED, "compared": True, "layout_model": "specification", "report_guid": egeria.report_guid,
           "surveyed_at": egeria.report_at, "enforcement_mode": egeria.enforcement_mode,
           "layout_specification": egeria.layout_standard,
           "counts": {**{k: len(v) for k, v in rows.items()}, "caught_elsewhere": len(caught),
                      **({"egeria_listed": egeria.listed_count or 0} if capped else {})},
           "full_check": {"state": "ran", "words": ""}, **rows, "caught_elsewhere": caught,
           "scores": {"egeria": lc.specification_score(egeria)}, "unreadable_directories": here.unreadable}
    if note := looked_note(egeria, here.entries):
        out["looked_note"] = note
    if note := lc.cross_check_note(egeria):
        out["cross_check_note"] = note
    return out
