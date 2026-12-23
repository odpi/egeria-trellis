"""Egeria's layout findings beside Resource Explorer's, for one folder bound to a published profile (RE layout L5).

Design: the L5 brief and its Step 0 (accepted with conditions, 2026-12-11); DESIGN-RE-EGERIA-LAYOUT-TYPES REV-1 §2 (the
gap rows) and §6 (the shared conformance suite).

**Egeria's side** is read from ONE stored survey report (`read_egeria`):
  * the conformance annotation (DirectoryStructureAnnotation, "Directory Layout Conformance"): its `jsonProperties`
    hold the violations, advisory or enforced, with `checkedCount` and `violationCount`. The count is the true total;
    the list stops at the survey's maxPathViolations (100 by default, 0 allowed), so nothing is said to be absent from
    Egeria's findings on the strength of a list shorter than the count (`EgeriaLayout.list_complete`). Its `expression` is the layout
    template Egeria checked; `conformanceScore` the score;
  * the root change fingerprint (FingerprintAnnotation, "Change Fingerprint", `additionalProperties.relativePath` "."),
    absent when the survey ran with changeDetection=NONE;
  * the path violations (PathViolationAnnotation), written only under an enforced rule: a cross-check. Their
    annotationType is "Path Violation" before Egeria b66fa79c67 (2026-12-07) and one value per kind after it; both are
    read.
Both the fingerprint and the conformance annotation come from the same report, so they describe the same run: since
odpi/egeria #9499 an annotation is reused and linked to every report whose run made it again, and a later survey with
layoutAnalysis=NONE refreshes the fingerprint without the conformance (Reviewer, Step 0 condition 2). Either missing
from the report is "not comparable", never a guess from an older report.

**Resource Explorer's side** is the parity path, `pyegeria.layout.egeria_check.check_layout`, run on Egeria's own
`expression` over RE's walk of the folder now (`walk`). It already applies REV-1's normalisations: a missing finding is
the parent plus the expected pattern (gap 3), dot entries are skipped (gap 7), a link is checked by name and never
descended (gap 8), Egeria's score formula (gap 10), and relevance hides nothing (gap 12).

**The same tree.** `walk` recomputes Egeria's change fingerprint (`DirectoryFingerprinter`, file-survey-connectors,
origin/main 4d9badd5aa): names sorted as Java's String.compareTo sorts them (UTF-16 code units), one entry per name,
"F|name|length|lastModifiedMillis", "D|name|<the directory's fingerprint>" or "L|name" for a symbolic link (tested
before the directory test, as Java does), each UTF-8 and followed by a NUL byte; "unreadable" for a directory that
cannot be listed; SHA-256 in hex. Dot entries are hashed (only check_layout skips them), and names are hashed exactly
as they are on disk, never NFC-normalised (Step 0 condition 1). Different fingerprints are "not comparable".
Egeria fingerprints at the START of its survey (setUpChangeDetection runs before its walk), so a change made while
Egeria's survey ran is not caught by this test (Step 0 condition 3).

**Pairing** (Step 0 item 2, accepted): NFC-normalised (violationType, offendingPath), plus expectedPattern for
MISSING_REQUIRED only, the same as Egeria's own annotationSubject (FolderSurveyService :1046). A pair whose expected
patterns differ still agrees, with a note.

**Groups:** Agree (both engines on the published layout, and Resource Explorer's full check of the profile on the same
walk, `layout_full_check`; a misnamed hint rides on an unexpected entry, gap 2 being closed); Known gap
(Resource Explorer's own findings that Egeria's layouts cannot make: gap 1 conditional requirements, gap 5 checks
Egeria's layouts do not have, gap 13 grid checks, and whatever else the published layout cannot show: `not_shown`);
Disagreement (one engine only, with no gap to explain it; never
hidden); Only Egeria (both engines on the published layout, but not the full check: the published layout leaves out
something the profile allows, or the profile hides the entry).

**Egeria's 0583 model** (a survey whose conformance names `layoutSpecification`): the parity path is of the older
layout model, so Egeria's findings are paired with Resource Explorer's full check of the profile instead
(`layout_spec_compare`). When that cannot be done (no fingerprint, the folder changed, the full check could not run),
Egeria's findings are shown on their own (`egeria_alone`), counted by the eight violation types and carrying each broken
rule's `ruleId`, and the state says why nothing was compared. A layout is "this profile's" in either model by its
profile id and version (`same_layout`).

**Absence is never agreement** (`STATE_WORDS`): not published, Egeria cannot reach the folder, no Egeria survey yet,
no layout check in Egeria's newest survey, no change fingerprint (or a report read back before Resource
Explorer kept fingerprints), the folder changed, Resource Explorer cannot read the
folder. "0 disagreements" is said only of a comparison that ran.

Nothing here writes to Egeria.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import stat
import unicodedata
from dataclasses import dataclass, field

from pyegeria.core import egeria_layout_names as names

FINGERPRINT_ALGORITHM = "MerkleTree(name,size,lastModified)/SHA-256"
CONFORMANCE_ANNOTATION_TYPE = "Directory Layout Conformance"
FINGERPRINT_ANNOTATION = "FingerprintAnnotation"
FINGERPRINT_ANNOTATION_TYPE = "Change Fingerprint"
ROOT_RELATIVE_PATHS = (".", "")
VIOLATION_ANNOTATION_TYPES = (names.PATH_VIOLATION_LEGACY_ANNOTATION_TYPE, *names.PATH_VIOLATION_ANNOTATION_TYPES)

# ── states ────────────────────────────────────────────────────────────────────────────────────────────────────────────
COMPARED = "compared"
NOT_PUBLISHED = "not_published"
NO_REACH = "no_reach"
MOUNTS_UNKNOWN = "mounts_unknown"
NO_SURVEY = "no_survey"
NO_LAYOUT_CHECK = "no_layout_check"
OTHER_LAYOUT = "other_layout"
NO_FINGERPRINT = "no_fingerprint"
CHANGED = "changed"
RE_UNREADABLE = "re_unreadable"
TWO_LAYOUT_CHECKS = "two_layout_checks"
SPECIFICATION = "specification"
FINGERPRINT_NOT_KEPT = "fingerprint_not_kept"

STATE_WORDS = {
    NOT_PUBLISHED: "No layout: this profile has no layout bound to the folder in Egeria, so there is nothing to "
                   "compare and nothing conforms or fails",
    NO_REACH: "Egeria can't reach this folder: it is not mounted in Egeria's platform, so only Resource Explorer "
              "checks it",
    MOUNTS_UNKNOWN: "Not compared: Egeria's mounts are unknown on this deployment, so whether Egeria can reach this "
                    "folder is not known",
    NO_SURVEY: "No Egeria survey yet: run Egeria's folder survey, then compare",
    NO_LAYOUT_CHECK: "No layout check: Egeria's newest folder survey did not check a layout (it ran without layout "
                     "analysis, or before the layout was bound), so it says nothing about conformance: run Egeria's "
                     "folder survey again",
    OTHER_LAYOUT: "Not compared: Egeria's newest folder survey checked a different layout ({checked}), not this "
                  "profile's ({ours}): publish this profile's layout to the folder again if the card says it has "
                  "changed, then run Egeria's folder survey again",
    NO_FINGERPRINT: "Not comparable: Egeria's survey ran without change detection, so it can't be shown that both "
                    "engines saw the same folder: run Egeria's folder survey again",
    FINGERPRINT_NOT_KEPT: "Not comparable: this survey report was read back before Resource Explorer kept Egeria's "
                          "change fingerprints, so it can't be shown that both engines saw the same folder: read "
                          "Egeria's survey back again",
    CHANGED: "Not comparable: the folder has changed since Egeria's survey ({at}): run Egeria's folder survey again",
    RE_UNREADABLE: "Not comparable: Resource Explorer can't read the folder ({reason})",
    TWO_LAYOUT_CHECKS: "Not compared: Egeria's newest folder survey checked this folder against {n} ({rules}), "
                       "and none of them is this profile's",
    SPECIFICATION: "Egeria's findings on their own: Egeria checked this folder against its folder layout "
                   "specification. {reason}",
}
#: TWO_LAYOUT_CHECKS when more than one of the rules is this profile's: said apart, since no survey would change it.
TWO_OF_OURS_WORDS = ("Not compared: Egeria's newest folder survey checked this folder against {n} ({rules}), "
                     "{ours} of them this profile's, and Resource Explorer compares one at a time")

#: file_reach states in which Egeria cannot read the folder (file_reach.py: re_only, egeria_cannot, nobody, remote,
#: remote_unreachable).
NO_REACH_STATES = ("re_only", "egeria_cannot", "nobody", "remote", "remote_unreachable")
MOUNTS_UNKNOWN_STATES = ("mounts_unknown",)

# ── the gaps Resource Explorer's own findings can stand in (REV-1 §2) ─────────────────────────────────────────────────
GAP_ROWS = {
    1: {"owner": "Egeria", "direction": "Egeria to add a conditional requirement"},
    5: {"owner": "the project owner, then Egeria", "direction": "undecided, per check family"},
    10: {"owner": "Egeria", "direction": "none planned: a layout accepts a name in every folder of a kind, or in none"},
    13: {"owner": "the project owner, then Egeria", "direction": "undecided: a grid declaration in Egeria's layout, "
                                                                "or Resource Explorer findings only"},
}
_GRID_STATUSES = ("duplicate", "off-grid")
#: Said of a finding of Resource Explorer's own that the published layout cannot show, when no gap row above names it.
NOT_INSIDE_NOTE = "Egeria checks that the folder belongs here, not what is inside it"
ACCEPTED_NOTE = "the published layout does not say this, so Egeria cannot report it"


# ── RE's walk: Egeria's change fingerprint and the entries check_layout reads ─────────────────────────────────────────
@dataclass
class Walk:
    fingerprint: str
    entries: list = field(default_factory=list)          # check_layout's entry lines
    unreadable: list = field(default_factory=list)       # relative paths of directories that could not be listed


def _java_order(name: str) -> bytes:
    """Java's String.compareTo order: UTF-16 code units, compared as numbers (big-endian bytes compare the same)."""
    return name.encode("utf-16-be", "surrogatepass")


def _entry(digest, text: str) -> None:
    digest.update(text.encode("utf-8", "surrogateescape"))
    digest.update(b"\0")


def walk(root: str) -> Walk:
    """One pass over the folder: Egeria's change fingerprint of it, and the entry lines check_layout reads.

    A directory that cannot be listed adds "unreadable" to its parent's hash, as Java's does when listFiles is null, and
    its relative path is kept in `unreadable` (an empty readable directory adds nothing and is not listed there).
    Raises OSError when the root itself is not a directory that can be listed: that is "Resource Explorer can't read the
    folder", not a fingerprint."""
    os.listdir(root)                                     # raises for the root, rather than hashing "unreadable"
    out = Walk("")
    out.fingerprint = _fingerprint(root, "", out)
    return out


def _fingerprint(directory: str, relative: str, out: Walk) -> str:
    digest = hashlib.sha256()
    try:
        nested = os.listdir(directory)
    except OSError:
        _entry(digest, "unreadable")
        out.unreadable.append(relative)
        return digest.hexdigest()
    for name in sorted(nested, key=_java_order):
        path = os.path.join(directory, name)
        child = f"{relative}/{name}" if relative else name
        try:
            st = os.lstat(path)
        except OSError:
            st = None
        if st is not None and stat.S_ISLNK(st.st_mode):
            _entry(digest, "L|" + name)
            out.entries.append(child + ("/" if os.path.isdir(path) else "") + "\tsymlink")
        elif st is not None and stat.S_ISDIR(st.st_mode):
            out.entries.append(child + "/")
            _entry(digest, "D|" + name + "|" + _fingerprint(path, child, out))
        else:
            # Java's File.length() and lastModified() give 0 for a file that cannot be read; so does this.
            size = st.st_size if st is not None else 0
            millis = st.st_mtime_ns // 1_000_000 if st is not None else 0
            out.entries.append(child)
            _entry(digest, f"F|{name}|{size}|{millis}")
    return digest.hexdigest()


# ── Egeria's side, from one stored report ─────────────────────────────────────────────────────────────────────────────
@dataclass
class EgeriaLayout:
    report_guid: str = ""
    report_at: str = ""
    layout_standard: str = ""
    rule: str = ""
    enforcement_mode: str = ""
    expression: str = ""
    checked_count: int | None = None
    violation_count: int | None = None
    #: How many violations the annotation lists (None: it holds no list). Egeria lists at most maxPathViolations.
    listed_count: int | None = None
    score: int | None = None
    score_from_counts: bool = False
    findings: list = field(default_factory=list)          # [{violationType, offendingPath, expectedPattern}]
    fingerprint: str = ""
    #: The report's root fingerprint annotation was stored by a reader that did not keep `change_fingerprint` (before
    #: RE layout L5): Egeria may have recorded one, so its absence is not "ran without change detection".
    fingerprint_not_kept: bool = False
    violation_annotations: list = field(default_factory=list)   # the enforced-rule cross-check, Egeria-form findings
    conformance_guid: str = ""
    #: The other rules of the same report on nested folders (Egeria #9507): [{rule, folder, findings}], each finding's
    #: offendingPath made relative to the surveyed folder, as Resource Explorer's own paths are.
    nested_rules: list = field(default_factory=list)
    #: "specification" when the survey checked a folder layout specification (Egeria's 0583 model: its jsonProperties
    #: name `layoutSpecification`), "template" when it checked a DirectorySchemaType layout (`layoutStandard`).
    layout_model: str = ""
    unchecked_count: int | None = None

    @property
    def list_complete(self) -> bool | None:
        """Whether `findings` is every violation Egeria counted; None when it recorded no count."""
        return None if self.violation_count is None else (self.listed_count or 0) >= self.violation_count


def _detail(row: dict) -> dict:
    d = row.get("detail")
    if isinstance(d, str):
        try:
            d = json.loads(d)
        except ValueError:
            d = {}
    return d if isinstance(d, dict) else {}


def _int(v) -> int | None:
    if isinstance(v, bool):
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def egeria_score(violations: int, checked: int) -> int:
    """Egeria's formula (FolderSurveyService; pyegeria.layout.egeria_check): 100 with no violations or no checks, else
    (checks - violations) * 100 // checks."""
    if not violations or not checked:
        return 100
    return max(0, checked - violations) * 100 // checked


class TwoLayoutChecks(ValueError):
    """A report checked the folder against more than one layout rule and not exactly one of them is this profile's.
    `rules` names each rule found (its qualified name, or the layout's when it has no rule)."""

    def __init__(self, n: int, named: int, report_guid: str, layout_qualified_name: str, rules: list[str] | None = None):
        self.n, self.named, self.rules = n, named, list(rules or [])
        super().__init__(f"report {report_guid[:8]} holds {n} layout conformance annotations, {named} of them for "
                         f"layout {layout_qualified_name or '(none given)'}")


def two_layout_checks(exc: TwoLayoutChecks) -> dict:
    """The not-compared result for a report with several layout rules: which rules, and whether none or more than one
    is this profile's. Never "run the survey again": since Egeria #9507 every survey checks each rule on the folder."""
    rules = ", ".join(exc.rules) or "not named"
    k = len(exc.rules) or exc.n                       # distinct rules: a rule on a nested folder too is one rule
    n = f"{k} layout rule{'' if k == 1 else 's'}"
    if exc.named > 1:
        out = {"state": TWO_LAYOUT_CHECKS, "compared": False,
               "words": TWO_OF_OURS_WORDS.format(n=n, rules=rules, ours=exc.named)}
    else:
        out = _absent(TWO_LAYOUT_CHECKS, n=n, rules=rules)
    return {**out, "rules": exc.rules}


def _rule_of(d: dict) -> str:
    """The rule a conformance annotation checked: `jsonProperties.rule`, else its subject (FolderSurveyService at Egeria
    c280b064ce, #9507: the subject is the rule's qualified name, or its GUID, or the layout's name when there is no
    rule), else its layout."""
    props = d.get("json_properties") or {}
    return str(props.get("rule") or d.get("annotation_subject") or props.get("layoutSpecification")
               or props.get("layoutStandard") or "")


def _profiles_rule(d: dict, layout_qualified_name: str) -> bool:
    """Whether the annotation's rule is one Resource Explorer published for this layout: a TrellisRE LayoutStandardRule
    whose profile, version and configuration name `layout_qualified_name` (layout_publish.rule_qualified_name)."""
    from resource_explorer import layout_publish as lp

    parts = lp.parse_rule_qualified_name(str((d.get("json_properties") or {}).get("rule") or "")) \
        or lp.parse_rule_qualified_name(str(d.get("annotation_subject") or ""))
    if not parts:
        return False
    if parts["cfg8"] == lp.SPECIFICATION_FORM:
        return _layout_key(layout_qualified_name) == (parts["profile_id"], parts["version"])
    return lp.layout_qualified_name(parts["profile_id"], parts["version"], parts["cfg8"]) == layout_qualified_name


def _layout_key(qualified_name: str) -> tuple[str, str] | None:
    """(profile id, version) of a layout Resource Explorer publishes, in either model: its DirectorySchemaType
    (`TrellisRE::DirectorySchemaType::<id>::<version>::<cfg8>`) or its folder layout specification
    (`DataFolderLayoutSpecification::<id>::<version>`). None for any other name."""
    parts = str(qualified_name or "").split("::")
    if len(parts) == 5 and parts[1] == "DirectorySchemaType":
        return parts[2], parts[3]
    if len(parts) == 3 and parts[0] == "DataFolderLayoutSpecification":
        return parts[1], parts[2]
    return None


def same_layout(checked: str, ours: str) -> bool:
    """Whether the layout a survey checked is this profile's: the same name, or (one model each) the same profile and
    version. Two DirectorySchemaType forms of one version stay different: the configuration differs."""
    if checked == ours:
        return True
    a, b = _layout_key(checked), _layout_key(ours)
    models = {len(str(checked).split("::")), len(str(ours).split("::"))}
    return a is not None and a == b and models == {3, 5}


def _checks_layout(d: dict, layout_qualified_name: str) -> bool:
    """Whether a conformance annotation's detail names this layout: its `layoutStandard`, or its annotation subject
    (in survey reports before Egeria #9507, a conformance annotation's subject was the qualified name of the layout
    it checked)."""
    props = d.get("json_properties") or {}
    return any(same_layout(str(name), layout_qualified_name) for name in (
        props.get("layoutSpecification") or "", props.get("layoutStandard") or "", d.get("annotation_subject") or "")
        if name)


def _of_the_root(d: dict) -> bool:
    """False only when the annotation's qualified name shows it is about a nested folder. Egeria names an annotation
    `<asset>::<type>::<subject>::<millis>` for the surveyed folder and puts the nested folder's relative path before the
    subject otherwise (SurveyActionServiceConnector.setUpAnnotation, FolderSurveyService.getAnnotationNameQualifier).
    A name that shows neither is kept."""
    qn, subject = str(d.get("qualified_name") or ""), str(d.get("annotation_subject") or "")
    if not qn or not subject:
        return True
    tail = "::" + re.escape(subject) + r"::\d+"
    return re.fullmatch(r"[^:]+::[^:]+" + tail, qn) is not None or re.fullmatch(r"[^:]+::[^:]+::.+" + tail, qn) is None


def _nested_folder(d: dict) -> str | None:
    """The nested folder a conformance annotation is about, relative to the surveyed folder, from its qualified name
    (`<asset>::<type>::<relativePath>::<subject>::<millis>`); None for the surveyed folder itself or a name that shows
    neither."""
    qn, subject = str(d.get("qualified_name") or ""), str(d.get("annotation_subject") or "")
    if not qn or not subject:
        return None
    m = re.fullmatch(r"[^:]+::[^:]+::(.+)::" + re.escape(subject) + r"::\d+", qn)
    return m.group(1) if m else None


def _from_root(folder: str, offending: str) -> str:
    """A nested rule's offending path (relative to the folder its rule checked, "" being that folder: DirectoryLayout
    :313, :366 at c280b064ce) made relative to the surveyed folder."""
    return f"{folder}/{offending}" if offending else folder


def _nested_rules(conformance: list, chosen_guid: str) -> list[dict]:
    out = []
    for row, d in conformance:
        folder = _nested_folder(d)
        if folder is None or (row.get("annotation_guid") or "") == chosen_guid:
            continue
        props = d.get("json_properties") or {}
        out.append({"rule": _rule_of(d), "folder": folder, "findings": [
            {names.VIOLATION_TYPE: str(v.get(names.VIOLATION_TYPE) or ""),
             names.OFFENDING_PATH: _from_root(folder, str(v.get(names.OFFENDING_PATH) or "")),
             names.EXPECTED_PATTERN: str(v.get(names.EXPECTED_PATTERN) or "")}
            for v in props.get("violations") or [] if isinstance(v, dict)]})
    return out


def _choose(conformance: list, layout_qualified_name: str, report_guid: str) -> list:
    """The one conformance annotation of this profile among several: the one whose rule Resource Explorer published
    for this layout; failing any such, the one naming this layout (reports before Egeria #9507). Of several such, the
    one about the surveyed folder itself. Raises TwoLayoutChecks when that is not exactly one."""
    named = []
    if layout_qualified_name:
        named = ([c for c in conformance if _profiles_rule(c[1], layout_qualified_name)]
                 or [c for c in conformance if _checks_layout(c[1], layout_qualified_name)])
        if len(named) > 1:
            named = [c for c in named if _of_the_root(c[1])] or named
    if len(named) != 1:
        rules = list(dict.fromkeys(_rule_of(c[1]) for c in conformance))
        raise TwoLayoutChecks(len(conformance), len(named), report_guid, layout_qualified_name, rules)
    return named


def read_egeria(rows: list[dict], *, report_guid: str = "", report_at: str = "",
                layout_qualified_name: str = "") -> EgeriaLayout | None:
    """Egeria's layout findings in one stored report (`registry.query_native_survey_annotations`), or None when the
    report holds no conformance annotation.

    One row per layout rule on the folder: since Egeria #9507 (c280b064ce) a folder governed by several
    LayoutStandardRules, and each catalogued nested folder, gets a conformance annotation per rule on every survey.
    When a report holds more than one, the one whose rule is this profile's (`_choose`) is read, with only its own
    path violation annotations. Raises TwoLayoutChecks (a ValueError) when none, or more than one, is (or no name was
    given). A single row is read whatever layout it names: `compare` says so as "a different layout"."""
    out = EgeriaLayout(report_guid=report_guid, report_at=report_at)
    conformance = []
    violation_subjects: list[tuple[str, bool]] = []
    for row in rows:
        d = _detail(row)
        type_name = d.get("type_name") or ""
        annotation_type = row.get("annotation_type") or d.get("annotation_type") or ""
        if type_name == names.DIRECTORY_STRUCTURE_ANNOTATION or annotation_type == CONFORMANCE_ANNOTATION_TYPE:
            conformance.append((row, d))
        elif type_name == FINGERPRINT_ANNOTATION or annotation_type == FINGERPRINT_ANNOTATION_TYPE:
            extra = d.get("additional_properties") or {}
            if "change_fingerprint" not in d and extra.get("relativePath") in ROOT_RELATIVE_PATHS:
                # Stored before the reader kept the field (`_annotation_dict` since RE layout L5): not known, not absent.
                out.fingerprint_not_kept = True
            elif (d.get("change_fingerprint_algorithm") == FINGERPRINT_ALGORITHM
                    and extra.get("relativePath") in ROOT_RELATIVE_PATHS and d.get("change_fingerprint")):
                out.fingerprint = str(d["change_fingerprint"])
        elif type_name == names.PATH_VIOLATION_ANNOTATION or annotation_type in VIOLATION_ANNOTATION_TYPES:
            action = d.get("action_properties") or {}
            violation_subjects.append((str(d.get("annotation_subject") or ""), _of_the_root(d)))
            out.violation_annotations.append({
                names.VIOLATION_TYPE: str(action.get("violationType") or ""),
                names.OFFENDING_PATH: str(action.get("relativePath") or ""),
                names.EXPECTED_PATTERN: str(d.get("expected_pattern") or ""),
                **({names.RULE_ID: str(action["ruleId"])} if action.get("ruleId") else {})})
    if not conformance:
        return None
    every = conformance
    if len(conformance) > 1:
        conformance = _choose(conformance, layout_qualified_name, report_guid)
        out.nested_rules = _nested_rules(every, conformance[0][0].get("annotation_guid") or "")
        # Egeria's path violation annotations of the other rules (and of nested folders) are not this one's.
        subject = str(conformance[0][1].get("annotation_subject") or "")
        if subject:
            out.violation_annotations = [v for v, keep in zip(out.violation_annotations, violation_subjects)
                                         if keep[0].startswith(subject + "::") and keep[1]]
    row, d = conformance[0]
    props = d.get("json_properties") or {}
    out.conformance_guid = row.get("annotation_guid") or ""
    out.layout_standard = str(props.get("layoutSpecification") or props.get("layoutStandard") or "")
    out.layout_model = ("specification" if props.get("layoutSpecification")
                        else "template" if props.get("layoutStandard") else "")
    out.unchecked_count = _int(props.get("uncheckedCount"))
    out.rule = str(props.get("rule") or "")
    out.enforcement_mode = str(props.get("enforcementMode") or "")
    out.expression = str(d.get("expression") or "")
    out.checked_count = _int(props.get(names.CHECKED_COUNT))
    out.violation_count = _int(props.get(names.VIOLATION_COUNT))
    out.findings = [{names.VIOLATION_TYPE: str(v.get(names.VIOLATION_TYPE) or ""),
                     names.OFFENDING_PATH: str(v.get(names.OFFENDING_PATH) or ""),
                     names.EXPECTED_PATTERN: str(v.get(names.EXPECTED_PATTERN) or ""),
                     **({names.RULE_ID: str(v[names.RULE_ID])} if v.get(names.RULE_ID) else {})}
                    for v in props.get("violations") or [] if isinstance(v, dict)]
    out.listed_count = len(props["violations"]) if isinstance(props.get("violations"), list) else None
    out.score = _int(d.get("conformance_score"))
    if out.score is None and out.checked_count is not None:
        # Read back before Resource Explorer kept the score: Egeria's own formula over Egeria's own counts.
        out.score = egeria_score(out.violation_count or 0, out.checked_count)
        out.score_from_counts = True
    return out


# ── pairing ───────────────────────────────────────────────────────────────────────────────────────────────────────────
def pair_key(finding: dict) -> tuple:
    kind = finding.get(names.VIOLATION_TYPE) or ""
    path = unicodedata.normalize("NFC", finding.get(names.OFFENDING_PATH) or "")
    if kind == names.VIOLATION_MISSING_REQUIRED:
        return (kind, path, unicodedata.normalize("NFC", finding.get(names.EXPECTED_PATTERN) or ""))
    return (kind, path)


def finding_id(key: tuple) -> str:
    """A stable id of a paired finding, from its NFC key (as RE's own finding ids hash NFC paths, #1170)."""
    return hashlib.sha256("\x1f".join(key).encode("utf-8")).hexdigest()[:16]


def _row(key: tuple, re_f: dict | None, eg_f: dict | None, hint: dict | None = None) -> dict:
    row = {"finding_id": finding_id(key), names.VIOLATION_TYPE: key[0], names.OFFENDING_PATH: key[1],
           "resource_explorer": re_f, "egeria": eg_f}
    if re_f and eg_f and re_f.get(names.EXPECTED_PATTERN) != eg_f.get(names.EXPECTED_PATTERN):
        row["note"] = "the two engines name different expected patterns"
    if hint:
        row["hint"] = hint
    return row


def pair(re_findings: list[dict], egeria_findings: list[dict], *, hints: dict | None = None) -> dict:
    """Agree and Disagreement rows of two Egeria-form finding lists (each finding listed once per key)."""
    hints = hints or {}
    mine = {pair_key(f): f for f in re_findings}
    theirs = {pair_key(f): f for f in egeria_findings}
    agree, disagree = [], []
    for key in sorted(set(mine) | set(theirs)):
        re_f, eg_f = mine.get(key), theirs.get(key)
        hint = hints.get((re_f or eg_f or {}).get(names.OFFENDING_PATH) or "")
        row = _row(key, re_f, eg_f, hint)
        if re_f and eg_f:
            agree.append(row)
        else:
            row["only"] = "resource_explorer" if re_f else "egeria"
            disagree.append(row)
    return {"agree": agree, "disagreement": disagree}


def _accepted_everywhere(path: str, not_carried: dict) -> bool:
    """Whether `path` is a file the gap 10 row names (`files`, globs) below a folder it names (`folders`)."""
    *above, name = path.split("/")
    return (any(fnmatch.fnmatchcase(name, glob) for glob in not_carried["files"])
            and not set(above).isdisjoint(not_carried["folders"]))


def known_gaps(re_kept_findings: list[dict], not_carried: list[dict]) -> list[dict]:
    """Resource Explorer's own findings (the kept layout check, `layout_drift`) that Egeria's layouts cannot make:
    gap 1 (a required item with a condition), gap 5 (content checks, name grammars, not-checked sets), gap 10 (a file
    name the profile hides in most folders and not in some, which the layout accepts in all), gap 13 (grid duplicate
    and off-grid). Each row names its gap, owner and direction (REV-1 §2)."""
    gap1_rules = {str(n.get("item") or "") for n in not_carried if n.get("gap") == 1}
    # "<pattern> contents" says Egeria does not look inside such a folder (`not_shown`); it still checks the folder's name.
    gap5_rules = {str(n.get("item") or "").split(" ")[0] for n in not_carried
                  if n.get("gap") == 5 and not str(n.get("item") or "").endswith(" contents")}
    shown_in_some = [n for n in not_carried if n.get("gap") == 10 and n.get("files") and n.get("folders")]
    out = []
    for f in re_kept_findings:
        status, kind, rule = str(f.get("status") or ""), str(f.get("kind") or ""), str(f.get("rule_id") or "")
        if status in _GRID_STATUSES:
            gap = 13
        elif kind == "content-type" or (rule and rule in gap5_rules):
            gap = 5
        elif status == "missing" and rule in gap1_rules:
            gap = 1
        elif status == "unexpected" and any(_accepted_everywhere(str(f.get("path") or ""), n) for n in shown_in_some):
            gap = 10
        else:
            continue
        out.append({"gap": gap, **GAP_ROWS[gap], "finding_id": str(f.get("finding_id") or ""),
                    "path": str(f.get("path") or ""), "kind": kind, "status": status, "rule_id": rule,
                    "reason": str(f.get("reason") or "")})
    return sorted(out, key=lambda r: (r["gap"], r["path"], r["finding_id"]))


def _name_matches(pattern: str, name: str) -> bool:
    """An Egeria segment name pattern (a directory's ends in "/"; `{n:[0-9]{3}}`-style variables) against one name, as
    pyegeria's own check_layout compiles it. A pattern that does not compile matches only itself."""
    from pyegeria.core.directory_layout import compile_name_pattern

    pattern, name = unicodedata.normalize("NFC", pattern.rstrip("/")), unicodedata.normalize("NFC", name)
    try:
        return compile_name_pattern(pattern, "layout_compare").fullmatch(name) is not None
    except Exception:  # noqa: BLE001 - a pattern Egeria wrote but pyegeria cannot read is compared as text
        return pattern == name


def _inside_unchecked(segments: list[dict], path: str) -> bool:
    """Whether `path` is below a folder the layout accepts and gives no entries for: Egeria never looks inside one."""
    *above, _ = path.split("/")
    for name in above:
        found = next((s for s in segments if s.get("segmentType") != "file"
                      and _name_matches(str(s.get("namePattern") or ""), name)), None)
        if found is None:
            return False
        segments = found.get("children") or []
        if not segments:
            return True
    return False


def not_shown(re_kept_findings: list[dict], gaps: list[dict], listed: list[dict], expression: str, full=None) -> list[dict]:
    """Known gap rows for Resource Explorer's own findings that are in no list yet: not in `gaps` (`known_gaps`), and
    not `listed` (every finding of either engine on the published layout) at their path or above it. Each says why in
    `note`: the published layout does not look inside the folder, or it has no rule for the finding.

    The own findings are a kept run's and can be older than this walk, so one that `full` (the full check of this walk, a
    `layout_full_check.FullCheck`) does not have is left out, and the second reason is given only when `full` has it."""
    from pyegeria.core.directory_layout import template_to_segments

    segments = template_to_segments(expression)
    have = {g["finding_id"] for g in gaps}
    reported = {unicodedata.normalize("NFC", str(f.get(names.OFFENDING_PATH) or "")) for f in listed
                if f.get(names.VIOLATION_TYPE) != names.VIOLATION_MISSING_REQUIRED}
    out = []
    for f in re_kept_findings:
        path, status = unicodedata.normalize("NFC", str(f.get("path") or "").rstrip("/")), str(f.get("status") or "")
        if not path or str(f.get("finding_id") or "") in have or (full is not None and not full.has_own(path, status)):
            continue
        above = path.split("/")
        paths = ["/".join(above[:n]) for n in range(1, len(above) + 1)]
        if not reported.isdisjoint(paths) or any(
                _caught_by({"path": p, "status": "missing"}, x) for p in paths for x in listed if status == "missing"):
            continue
        if _inside_unchecked(segments, path):
            note = NOT_INSIDE_NOTE
        elif full is not None:
            note = ACCEPTED_NOTE
        else:
            continue
        out.append({"gap": None, "owner": "", "direction": "", "note": note,
                    "finding_id": str(f.get("finding_id") or ""), "path": str(f.get("path") or ""),
                    "kind": str(f.get("kind") or ""), "status": status, "rule_id": str(f.get("rule_id") or ""),
                    "reason": str(f.get("reason") or "")})
    return sorted(out, key=lambda r: (r["path"], r["finding_id"]))


def _caught_by(gap: dict, finding: dict) -> bool:
    """Whether Egeria's finding is Resource Explorer's gap row: a missing item is Egeria's MISSING_REQUIRED in the same
    folder with a pattern that names it; any other is a finding of another kind on the same path."""
    path = unicodedata.normalize("NFC", str(gap.get("path") or "").rstrip("/"))
    kind = finding.get(names.VIOLATION_TYPE) or ""
    theirs = unicodedata.normalize("NFC", str(finding.get(names.OFFENDING_PATH) or "").rstrip("/"))
    if gap.get("status") == "missing":
        folder, _, name = path.rpartition("/")
        return (kind == names.VIOLATION_MISSING_REQUIRED and theirs == folder
                and _name_matches(str(finding.get(names.EXPECTED_PATTERN) or ""), name))
    return kind != names.VIOLATION_MISSING_REQUIRED and theirs == path


def caught_elsewhere(gaps: list[dict], nested_rules: list[dict]) -> tuple[list[dict], list[dict]]:
    """(gaps, caught): the Known gap rows that Egeria's own report caught under another rule on a nested folder move to
    `caught`, each naming that rule, its folder and Egeria's finding. Neither list is in either parity score."""
    left, caught = [], []
    for g in gaps:
        hit = next(({"rule": r["rule"], "folder": r["folder"], "egeria": f}
                    for r in nested_rules for f in r["findings"] if _caught_by(g, f)), None)
        (caught.append({**g, "caught_by": hit}) if hit else left.append(g))
    return left, caught


# ── Resource Explorer's own check: which kept run the Known gap rows come from ─────────────────────────────────────────
RE_CHECKED = "checked"
RE_NO_RUN = "no_run"
RE_NOT_THIS_PROFILE = "not_this_profile"
RE_NOT_KEPT = "not_kept"
RE_NOT_HERE = "not_here"
RE_NOT_HERE_WORDS = "Resource Explorer's own check didn't apply: this layout doesn't start at this folder"
FULL_CHECK_NOT_RUN_WORDS = ("Resource Explorer's full check could not run ({reason}), so Agree says only that both engines "
                            "agree on the published layout")
RE_NOT_RUN_WORDS = "Resource Explorer's own check hasn't run for this profile"


def re_check_of(runs: list[dict], profile_id: str) -> tuple[list[dict], dict]:
    """(findings, basis) from the newest kept run of Resource Explorer's own layout check (`registry.layout_findings_runs`,
    L3). The basis says which run and whether it checked this profile, so an empty list is never read as "no gaps":
    no kept run, or no row for this profile, is "hasn't run for this profile"; a row with no kept findings says why."""
    if not runs:
        return [], {"state": RE_NO_RUN, "run_id": "", "words": RE_NOT_RUN_WORDS}
    run = runs[0]
    run_id = str(run.get("run_id") or "")
    row = next((r for r in run.get("rows") or [] if r.get("profile_id") == profile_id), None)
    if row is None:
        return [], {"state": RE_NOT_THIS_PROFILE, "run_id": run_id, "words": RE_NOT_RUN_WORDS}
    if row.get("state") == RE_NOT_HERE:
        return [], {"state": RE_NOT_HERE, "run_id": run_id, "words": RE_NOT_HERE_WORDS}
    findings = (row.get("record") or {}).get("findings")
    if row.get("state") != "checked" or not isinstance(findings, list):
        why = row.get("reason") or row.get("state") or "no findings were kept"
        return [], {"state": RE_NOT_KEPT, "run_id": run_id,
                    "words": f"Resource Explorer's check kept no findings for this profile ({why})"}
    basis = {"state": RE_CHECKED, "run_id": run_id, "words": ""}
    check = (row.get("record") or {}).get("check")
    if isinstance(check, dict):
        score, total = check.get("score"), check.get("findings_total")
        if (isinstance(score, (int, float)) and not isinstance(score, bool) and isinstance(total, int)
                and not isinstance(total, bool)):
            # Kept with each run since the L5 fixes; an older run shows no score rather than a made-up one. The
            # percentage as the check card's headline gives it (pyegeria.layout.findings.headline: floored, and
            # 100 only with no finding), so the two screens show the same number.
            basis["check"] = {"percent": int(score * 100) if total else 100, "findings_total": total,
                              "checked": check.get("checked"), "conformant": check.get("conformant")}
    return [f for f in findings if isinstance(f, dict)], basis


# ── the comparison ────────────────────────────────────────────────────────────────────────────────────────────────────
FULL_CHECK_NEEDED_WORDS = "Not compared: Resource Explorer's full check of this layout could not run ({reason})"


def specification_score(egeria: EgeriaLayout) -> dict:
    return {"score": egeria.score, "checked": egeria.checked_count, "unchecked": egeria.unchecked_count,
            "violations": egeria.violation_count,
            "formula": "Egeria's own score" + (" (computed from Egeria's counts)" if egeria.score_from_counts else "")}


def cross_check_note(egeria: EgeriaLayout) -> str:
    """Said when Egeria's path violation annotations and its conformance list name different findings."""
    if not egeria.violation_annotations:
        return ""
    listed = {pair_key(f)[:2] for f in egeria.findings}
    annotated = {pair_key(f)[:2] for f in egeria.violation_annotations}
    return "" if listed == annotated else (f"Egeria's path violation annotations ({len(annotated)}) and its conformance "
                                           f"list ({len(listed)}) name different findings")


def egeria_alone(egeria: EgeriaLayout, reason: str = "", reason_state: str = "") -> dict:
    """A survey of Egeria's 0583 model that could not be compared: its findings on their own and the `reason` (with the
    state it is the words of, when it has one), counted by violation type (all eight are listed:
    a specification survey checks every one, so 0 means none found). When Egeria listed fewer than it counted, the
    kinds are counted over the listed ones only and a kind with none listed is left out, since it may have some. Never
    "agree" or "disagreement"."""
    from pyegeria.layout.survey_results import count_violations

    capped = egeria.list_complete is False
    by_type = count_violations(egeria.findings, None if capped else names.SPECIFICATION_VIOLATION_TYPES)
    total = egeria.violation_count if egeria.violation_count is not None else egeria.listed_count
    return {"state": SPECIFICATION, "compared": False,
            "words": STATE_WORDS[SPECIFICATION].format(reason=reason).rstrip(), "reason_state": reason_state,
            "report_guid": egeria.report_guid, "surveyed_at": egeria.report_at,
            "layout_specification": egeria.layout_standard, "rule": egeria.rule,
            "enforcement_mode": egeria.enforcement_mode, "findings": egeria.findings,
            "by_violation_type": {str(k) if k is not None else "unreadable": n for k, n in by_type.items()},
            "counts": {"egeria_violations": total, "egeria_listed": egeria.listed_count},
            "scores": {"egeria": specification_score(egeria)},
            "nested_rules": egeria.nested_rules}


def _compare_specification(egeria: EgeriaLayout, root: str, walker, full_check, *, not_carried: list[dict],
                           patterns: dict, profile_id: str, required_folders: dict | None) -> dict:
    """A survey of a folder layout specification: paired with Resource Explorer's full check when both saw the same
    folder, else Egeria's findings on their own with the reason."""
    from resource_explorer import layout_full_check, layout_spec_compare

    def alone(state: str, **fmt) -> dict:
        return egeria_alone(egeria, STATE_WORDS[state].format(**fmt), state)

    if not egeria.fingerprint:
        return alone(FINGERPRINT_NOT_KEPT if egeria.fingerprint_not_kept else NO_FINGERPRINT)
    try:
        here = walker(root)
    except OSError as exc:
        return alone(RE_UNREADABLE, reason=exc.strerror or type(exc).__name__)
    if here.fingerprint != egeria.fingerprint:
        return alone(CHANGED, at=egeria.report_at or "time not recorded")
    try:
        if full_check is None:
            raise layout_full_check.NotRun("it was not asked for")
        checked = full_check(here.entries)
    except layout_full_check.NotRun as exc:
        return egeria_alone(egeria, FULL_CHECK_NEEDED_WORDS.format(reason=exc))
    return layout_spec_compare.result(egeria, checked, here, not_carried=not_carried, patterns=patterns,
                                      profile_id=profile_id, required_folders=required_folders)


def _absent(state: str, **fmt) -> dict:
    return {"state": state, "words": STATE_WORDS[state].format(**fmt), "compared": False}


def compare(*, published: bool, reach: str, egeria: EgeriaLayout | None, has_survey: bool, root: str,
            layout_qualified_name: str = "", template_now: str = "", re_kept_findings: list[dict] | None = None,
            not_carried: list[dict] | None = None, hints_for=None, walker=walk, re_check: dict | None = None,
            full_check=None, specification_not_carried: list[dict] | None = None, patterns: dict | None = None,
            profile_id: str = "", required_folders: dict | None = None) -> dict:
    """The comparison for one bound profile of one folder, or the state that says why there is none.

    `egeria` is `read_egeria` of the newest completed survey report (None when that report holds no layout check),
    `has_survey` whether there is such a report at all. `template_now` is the profile's translation today: when it
    differs from what Egeria checked, the comparison still runs on Egeria's template and says so. `hints_for(findings)`
    gives misnamed hints by offending path (pyegeria.layout.egeria_check.misnamed_hints). `re_check` says which kept
    run of Resource Explorer's own check `re_kept_findings` came from ({state, run_id, words}): unless its state is
    "checked", the Known gap count is not known (None) and its words say why, never "0". `full_check(entries)` is
    Resource Explorer's full check of the profile over this walk (a `layout_full_check.FullCheck`; raises NotRun): what
    it does not have is in `egeria_only`, never in `agree`. When it could not run, that count is None and
    `full_check.words` says what "agree" then means.

    When Egeria listed fewer violations than it counted, a finding of Resource Explorer's that is not in the list is in
    `not_listed`, never in `disagreement`: Egeria may have found it too.

    `specification_not_carried`, `patterns` (by id), `required_folders` (`Prepared`'s) and `profile_id` are for a survey of a
    folder layout specification only (`layout_spec_compare`); `not_carried`, `template_now` and the kept findings are for
    the older layout model only."""
    from resource_explorer import layout_full_check
    from pyegeria.layout.egeria_check import check_layout

    if not published:
        return _absent(NOT_PUBLISHED)
    if reach in NO_REACH_STATES:
        return _absent(NO_REACH)
    if reach in MOUNTS_UNKNOWN_STATES:
        return _absent(MOUNTS_UNKNOWN)
    if not has_survey:
        return _absent(NO_SURVEY)
    if egeria is None or (not egeria.expression and egeria.layout_model != "specification"):
        return _absent(NO_LAYOUT_CHECK)
    if layout_qualified_name and egeria.layout_standard and not same_layout(egeria.layout_standard,
                                                                             layout_qualified_name):
        return _absent(OTHER_LAYOUT, checked=egeria.layout_standard, ours=layout_qualified_name)
    if egeria.layout_model == "specification":
        return _compare_specification(egeria, root, walker, full_check, not_carried=specification_not_carried or [],
                                      patterns=patterns or {}, profile_id=profile_id,
                                      required_folders=required_folders)
    if not egeria.fingerprint:
        return _absent(FINGERPRINT_NOT_KEPT if egeria.fingerprint_not_kept else NO_FINGERPRINT)
    try:
        here = walker(root)
    except OSError as exc:
        return _absent(RE_UNREADABLE, reason=exc.strerror or type(exc).__name__)
    if here.fingerprint != egeria.fingerprint:
        return _absent(CHANGED, at=egeria.report_at or "time not recorded")
    mine = check_layout(egeria.expression, here.entries)
    hints = hints_for(mine["findings"]) if hints_for else {}
    rows = pair(mine["findings"], egeria.findings, hints=hints)
    capped = egeria.list_complete is False
    if capped:
        rows["not_listed"] = [r for r in rows["disagreement"] if r["only"] == "resource_explorer"]
        rows["disagreement"] = [r for r in rows["disagreement"] if r["only"] != "resource_explorer"]
    listed = [f for row in rows["agree"] + rows["disagreement"] + rows.get("not_listed", []) for f in (row["resource_explorer"], row["egeria"]) if f]
    full, checked = {}, None
    if full_check is not None:
        try:
            checked = full_check(here.entries)
            rows["agree"], rows["egeria_only"] = layout_full_check.split(rows["agree"], checked)
            full = {"state": "ran", "words": ""}
        except layout_full_check.NotRun as exc:
            rows["egeria_only"] = []
            full = {"state": "not_run", "words": FULL_CHECK_NOT_RUN_WORDS.format(reason=exc)}
    gaps = known_gaps(re_kept_findings or [], not_carried or [])
    gaps += not_shown(re_kept_findings or [], gaps, listed, egeria.expression, checked)
    gaps, caught = caught_elsewhere(gaps, egeria.nested_rules)
    gap_known = re_check is None or re_check.get("state") == RE_CHECKED
    out = {"state": COMPARED, "compared": True, "report_guid": egeria.report_guid, "surveyed_at": egeria.report_at,
           "enforcement_mode": egeria.enforcement_mode,
           "counts": {"agree": len(rows["agree"]), "known_gap": len(gaps) if gap_known else None,
                      "disagreement": len(rows["disagreement"]),
                      **({"not_listed": len(rows["not_listed"]), "egeria_listed": egeria.listed_count or 0} if capped else {}),
                      "caught_elsewhere": len(caught) if gap_known else None,
                      **({"egeria_only": len(rows["egeria_only"]) if full["state"] == "ran" else None} if full else {})},
           **({"full_check": full} if full else {}),
           **rows, "known_gap": gaps if gap_known else [], "caught_elsewhere": caught if gap_known else [], **({"re_check": re_check} if re_check is not None else {}),
           "scores": {
               "egeria": {"score": egeria.score, "checked": egeria.checked_count,
                          "violations": egeria.violation_count,
                          "formula": "Egeria: (checks - violations) * 100 // checks, a check being each entry and "
                                     "each missing required segment" + (
                                         " (computed from Egeria's counts)" if egeria.score_from_counts else "")},
               "resource_explorer_parity": {"score": mine[names.CONFORMANCE_SCORE], "checked": mine[names.CHECKED_COUNT],
                                            "violations": mine[names.VIOLATION_COUNT],
                                            "formula": "the same formula, over Resource Explorer's own reading of the folder"}},
           "unreadable_directories": here.unreadable}
    if egeria.checked_count is not None and egeria.checked_count != mine[names.CHECKED_COUNT]:
        out["count_note"] = (f"Egeria checked {egeria.checked_count} entries and Resource Explorer "
                             f"{mine[names.CHECKED_COUNT]}, on folders with the same fingerprint")
    if template_now and template_now.strip() != egeria.expression.strip():
        out["layout_note"] = ("Egeria checked the layout as it was published then; the profile translates "
                              "differently now. Compared on the layout Egeria checked")
    if note := cross_check_note(egeria):
        out["cross_check_note"] = note
    return out
