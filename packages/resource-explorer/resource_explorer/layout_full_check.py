"""Resource Explorer's full check of a layout profile over the walk a comparison with Egeria makes, and which of Egeria's
findings it has too.

A published layout holds the rules Egeria's form can carry. A rule left out can make Egeria report something the profile
itself allows, and a check of that same published layout (`layout_compare`'s parity path) agrees with it. So each finding
both make is looked up here, in the profile's own check (`pyegeria.layout.recognize`, every rule) of the same entries: one
the full check does not have is never "agree".

Names only: no file is opened, and the names go to the recognizer through a private temporary folder that is removed.
Nothing here contacts Egeria.
"""
from __future__ import annotations

import json
import tempfile
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from pyegeria.core import egeria_layout_names as names

#: Why the full check does not have a finding of Egeria's.
INCOMPLETE = "incomplete"
HIDDEN = "hidden"
#: The recognizer reads files only: an empty folder, or a link to one, is given this one file, so that its name is judged.
PLACEHOLDER = "re-empty-folder"


class NotRun(Exception):
    """The full check could not be made (the reason)."""


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def file_list(entries: list[str]) -> list[str]:
    """`layout_compare.walk`'s entry lines as the recognizer's file paths, with PLACEHOLDER in each folder that holds
    nothing (a link to a folder is never followed, so it holds nothing here)."""
    files, folders, holding = [], [], set()
    for line in entries:
        path = line.removesuffix("\tsymlink")
        if any(c in path for c in "\t\n\r"):
            raise NotRun("a name holds a tab or a line break")
        (folders if path.endswith("/") else files).append(path.rstrip("/"))
        holding.add(path.rstrip("/").rpartition("/")[0])
    return sorted(files + [f"{d}/{PLACEHOLDER}" for d in folders if d not in holding])


@dataclass
class FullCheck:
    """The profile's own findings, indexed for `why_not`."""

    at: set = field(default_factory=set)                  # paths of findings about an entry that is there
    missing: dict = field(default_factory=dict)           # folder -> the next name on the way to each missing path
    misnamed: dict = field(default_factory=dict)          # folder -> the misnamed entries in it, lower case
    seen: set = field(default_factory=set)                # every path the profile does not hide, and the folders above it
    findings: list = field(default_factory=list)          # the findings themselves: path, status, rule_id, finding_id, reason

    def has(self, finding: dict) -> bool:
        path = _nfc(finding.get(names.OFFENDING_PATH) or "")
        if finding.get(names.VIOLATION_TYPE) != names.VIOLATION_MISSING_REQUIRED:
            return path in self.at
        from resource_explorer.layout_compare import _name_matches

        pattern = finding.get(names.EXPECTED_PATTERN) or ""
        if any(_name_matches(pattern, name) for name in self.missing.get(path, ())):
            return True
        # The full check reports a misnamed entry once, not as a missing one too.
        misnamed = self.misnamed.get(path, ())
        return bool(misnamed) if "{" in pattern else _nfc(pattern.rstrip("/")).lower() in misnamed

    def has_own(self, path: str, status: str) -> bool:
        """Whether this check has a finding of Resource Explorer's own with this path and status."""
        path = _nfc(path.rstrip("/"))
        folder, _, name = path.rpartition("/")
        return name in self.missing.get(folder, ()) if status == "missing" else path in self.at

    def why_not(self, finding: dict) -> str:
        """'' when the full check has Egeria's finding too, else why not: HIDDEN (the profile hides the entry, or
        everything in the folder an item is missing from, so the full check never judges it) or INCOMPLETE (the profile
        allows it, and the published layout does not say so)."""
        if self.has(finding):
            return ""
        path = _nfc(finding.get(names.OFFENDING_PATH) or "")
        missing = finding.get(names.VIOLATION_TYPE) == names.VIOLATION_MISSING_REQUIRED
        return INCOMPLETE if path in self.seen or (missing and not path) else HIDDEN


def _above(path: str):
    while path:
        yield path
        path = path.rpartition("/")[0]


def run(profile, entries: list[str]) -> FullCheck:
    """The profile's own check of `entries` (`layout_compare.walk`). Raises NotRun when it cannot be made."""
    from pyegeria.layout.profiles import ProfileError
    from pyegeria.layout.recognize import Recognizer

    files = file_list(entries)
    out = FullCheck()
    with tempfile.TemporaryDirectory(prefix="re-layout-full-") as tmp:
        listing, found = Path(tmp) / "paths.tsv", Path(tmp) / "out"
        listing.write_text("".join(f"{p}\t0\n" for p in files), encoding="utf-8", newline="\n")
        try:
            classes = Recognizer(profile).run(listing, found, per_file=True)
            if classes.get("conformance") is None:
                raise NotRun("the profile declares no conformance checks")
            with open(found / "findings.jsonl", encoding="utf-8") as fh:
                findings = [f for f in map(json.loads, fh) if f.get("grain") == "conformance"]
            with open(found / "findings-files.jsonl", encoding="utf-8") as fh:
                hidden = {f["path"] for f in map(json.loads, fh) if f.get("relevance") == "hidden"}
        except (ProfileError, OSError, ValueError) as exc:
            raise NotRun(str(exc)[:200]) from exc
    for f in findings:
        path = _nfc(f["path"])
        if path.rpartition("/")[2] == PLACEHOLDER:
            continue                                      # the file this check put there, not one of the folder's
        out.findings.append({"path": path, **{k: str(f.get(k) or "") for k in ("status", "rule_id", "finding_id", "reason")}})
        if f["status"] == "missing":
            for p in _above(path):
                folder, _, name = p.rpartition("/")
                out.missing.setdefault(folder, set()).add(name)
            continue
        out.at.add(path)
        if f["status"] == "misnamed":
            folder, _, name = path.rpartition("/")
            out.misnamed.setdefault(folder, set()).add(name.lower())
    for p in files:
        if p not in hidden:
            out.seen.update(_above(_nfc(p)))
    return out


def split(agree: list[dict], check: FullCheck) -> tuple[list[dict], list[dict]]:
    """(agree, egeria_only): the rows both engines made on the published layout, apart from those the full check does not
    have; each of those says `why`."""
    both, only = [], []
    for row in agree:
        why = check.why_not(row["egeria"])
        (only.append({**row, "only": "egeria", "why": why}) if why else both.append(row))
    return both, only
