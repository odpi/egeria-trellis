"""RE layout L5: Egeria's layout findings beside Resource Explorer's (resource_explorer/layout_compare.py).

Fixtures are synthetic: the public conformance suite's trees (packages/trellis-layout/conformance-suite/), written to a
temporary folder, and annotation rows in the shape Egeria's folder survey writes them. Two shapes:
  * OLD, captured: the field shape of a real survey read of 2026-12-07 (before Egeria b66fa79c67): path violations
    typed "Path Violation";
  * NEW, built from source, not captured: Egeria origin/main 4d9badd5aa, SurveyFolderAnnotationType :92-:127, one
    annotationType per violation kind, and annotationSubject set.
Names and qualified names here are made up; no survey output is copied in.
"""
from __future__ import annotations

import hashlib
import json
import os
import unicodedata
from pathlib import Path

import pytest

from resource_explorer import layout_compare as lc

SUITE = Path(__file__).resolve().parents[2] / "trellis-layout" / "conformance-suite"
CASES = sorted(d.name for d in SUITE.iterdir() if d.is_dir())
PENDING = {"cae-sweep-faulty-gap1": "gap 1"}
LAYOUT_QN = "Example::DirectorySchemaType::TrellisRE-layout::cae-sweep::0.1.0::abcd1234"
RULE_QN = "Example::LayoutStandardRule::TrellisRE-rule::cae-sweep::0.1.0::abcd1234::enforced::0"


# ── building trees on disk ────────────────────────────────────────────────────────────────────────────────────────────
def build_tree(case: str, root: Path, outside: Path) -> Path:
    """The case's tree.paths.tsv as real files: empty files, directories, and symbolic links pointing outside."""
    root.mkdir(parents=True, exist_ok=True)
    outside.mkdir(parents=True, exist_ok=True)
    for line in (SUITE / case / "tree.paths.tsv").read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        path, _, rest = line.partition("\t")
        target = root / path.rstrip("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        if rest.strip() == "symlink":
            real = outside / path.rstrip("/").replace("/", "_")
            if path.endswith("/"):
                real.mkdir(exist_ok=True)
                (real / "inside.txt").write_text("")
            else:
                real.write_text("")
            target.symlink_to(real, target_is_directory=path.endswith("/"))
        elif path.endswith("/"):
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.write_text("")
    return root


def expected(case: str) -> dict:
    return json.loads((SUITE / case / "expected.json").read_text(encoding="utf-8"))


def egeria_form(violations: list[dict]) -> list[dict]:
    return [{"violationType": v["violationType"], "offendingPath": v["relativePath"],
             "expectedPattern": v["expectedPattern"]} for v in violations]


# ── annotation rows, as `registry.query_native_survey_annotations` returns them ───────────────────────────────────────
def conformance_row(case: str, *, guid="conf-1", score=True, layout_qn=LAYOUT_QN, mode="enforced") -> dict:
    exp = expected(case)
    detail = {"type_name": "DirectoryStructureAnnotation",
              "expression": (SUITE / case / "layout.template.txt").read_text(encoding="utf-8"),
              "json_properties": {"layoutStandard": layout_qn, "rule": RULE_QN, "enforcementMode": mode,
                                  "checkedCount": exp["checkedCount"], "violationCount": len(exp["violations"]),
                                  "violations": egeria_form(exp["violations"])},
              "conformance_score": exp["conformanceScore"] if score else None}
    return {"annotation_guid": guid, "annotation_type": "Directory Layout Conformance", "detail": detail}


def fingerprint_row(fp: str, *, relative=".", algorithm=lc.FINGERPRINT_ALGORITHM, new_shape=True) -> dict:
    detail = {"type_name": "FingerprintAnnotation", "change_fingerprint": fp, "change_fingerprint_algorithm": algorithm,
              "additional_properties": {"relativePath": relative}}
    if new_shape:
        detail["annotation_subject"] = f"/example/root::{lc.FINGERPRINT_ALGORITHM}"
    return {"annotation_guid": f"fp-{relative}", "annotation_type": "Change Fingerprint" if new_shape else "",
            "detail": detail}


def violation_rows(case: str, *, new_shape: bool) -> list[dict]:
    rows = []
    for i, v in enumerate(expected(case)["violations"]):
        annotation_type = (lc.names.ANNOTATION_TYPE_BY_VIOLATION_TYPE[v["violationType"]] if new_shape
                           else "Path Violation")
        detail = {"type_name": "PathViolationAnnotation", "offending_path": "/example/root/" + v["relativePath"],
                  "expected_pattern": v["expectedPattern"], "rule_violated": RULE_QN,
                  "action_properties": {"violationType": v["violationType"], "relativePath": v["relativePath"],
                                        "layoutStandard": LAYOUT_QN}}
        if new_shape:
            detail["annotation_subject"] = v["relativePath"]
        rows.append({"annotation_guid": f"pv-{i}", "annotation_type": annotation_type, "detail": detail})
    return rows


def report(case: str, fp: str, *, new_shape=True, with_fingerprint=True) -> list[dict]:
    rows = violation_rows(case, new_shape=new_shape) + [conformance_row(case)]
    if with_fingerprint:
        rows = [fingerprint_row("0" * 64, relative="campaign=x")] + rows + [fingerprint_row(fp, new_shape=new_shape)]
    return rows


def compare_case(tmp_path, case="cae-sweep-faulty", *, new_shape=True, **kw):
    root = build_tree(case, tmp_path / "tree", tmp_path / "outside")
    fp = lc.walk(str(root)).fingerprint
    eg = lc.read_egeria(report(case, fp, new_shape=new_shape), report_guid="rep-1", report_at="2026-12-11T01:00:00")
    args = {"published": True, "reach": "egeria", "egeria": eg, "has_survey": True, "root": str(root),
                "layout_qualified_name": LAYOUT_QN}
    args.update(kw)
    return lc.compare(**args), root


# ── the fingerprint: Egeria's DirectoryFingerprinter, recomputed ──────────────────────────────────────────────────────
def java_hash(entries: list[str]) -> str:
    """The Java method written out by hand: each entry UTF-8, then a NUL; SHA-256 hex."""
    d = hashlib.sha256()
    for e in entries:
        d.update(e.encode("utf-8"))
        d.update(b"\0")
    return d.hexdigest()


def _set_time(path: Path, millis: int) -> None:
    os.utime(path, ns=(millis * 1_000_000, millis * 1_000_000), follow_symlinks=False)


def test_fingerprint_matches_the_java_method_by_hand(tmp_path):
    root = tmp_path / "f"
    (root / "sub").mkdir(parents=True)
    (root / "b.txt").write_bytes(b"12345")
    (root / "sub" / "a.csv").write_bytes(b"")
    (root / ".hidden").write_bytes(b"xy")
    _set_time(root / "b.txt", 1_700_000_000_123)
    _set_time(root / "sub" / "a.csv", 1_700_000_000_456)
    _set_time(root / ".hidden", 1_700_000_000_789)
    sub = java_hash(["F|a.csv|0|1700000000456"])
    want = java_hash(["F|.hidden|2|1700000000789", "F|b.txt|5|1700000000123", "D|sub|" + sub])
    assert lc.walk(str(root)).fingerprint == want


def test_dot_entries_are_hashed_though_check_layout_skips_them(tmp_path):
    root = tmp_path / "f"
    root.mkdir()
    (root / "a.csv").write_text("")
    before = lc.walk(str(root))
    (root / ".DS_Store").write_text("")
    after = lc.walk(str(root))
    assert before.fingerprint != after.fingerprint
    assert ".DS_Store" in after.entries          # listed; check_layout itself skips it (gap 7)


def test_names_are_hashed_as_on_disk_never_nfc(tmp_path):
    root = tmp_path / "f"
    root.mkdir()
    nfd = unicodedata.normalize("NFD", "café.txt")
    (root / nfd).write_text("")
    _set_time(root / nfd, 1_000)
    on_disk = os.listdir(root)[0]
    got = lc.walk(str(root)).fingerprint
    assert got == java_hash([f"F|{on_disk}|0|1000"])
    if on_disk != unicodedata.normalize("NFC", on_disk):     # the file system kept the decomposed form
        assert got != java_hash([f"F|{unicodedata.normalize('NFC', on_disk)}|0|1000"])


def test_names_sort_as_java_utf16_code_units():
    names = ["～", "\U0001f600", "a"]
    # Code points put U+FF5E before U+1F600; UTF-16 puts the surrogate pair (D83D...) before FF5E.
    assert sorted(names) == ["a", "～", "\U0001f600"]
    assert sorted(names, key=lc._java_order) == ["a", "\U0001f600", "～"]


def test_a_symbolic_link_is_hashed_by_name_and_never_followed(tmp_path):
    root = tmp_path / "f"
    root.mkdir()
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere" / "big.bin").write_text("x")
    (root / "link").symlink_to(tmp_path / "elsewhere", target_is_directory=True)
    w = lc.walk(str(root))
    assert w.fingerprint == java_hash(["L|link"])
    assert w.entries == ["link/\tsymlink"]


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root reads every directory")
def test_an_unreadable_directory_is_not_an_empty_one(tmp_path):
    root = tmp_path / "f"
    (root / "locked").mkdir(parents=True)
    (root / "empty").mkdir()
    os.chmod(root / "locked", 0)
    try:
        w = lc.walk(str(root))
    finally:
        os.chmod(root / "locked", 0o700)
    assert w.unreadable == ["locked"]
    assert w.fingerprint == java_hash(["D|empty|" + java_hash([]), "D|locked|" + java_hash(["unreadable"])])


def test_an_unreadable_root_raises(tmp_path):
    with pytest.raises(OSError):
        lc.walk(str(tmp_path / "absent"))


# ── the suite through RE's own walk (gaps 7, 8 and 12 against real files) ────────────────────────────────────────────
@pytest.mark.parametrize("case", CASES)
def test_every_suite_case_through_the_walk(tmp_path, case):
    if case in PENDING:
        pytest.skip(f"pending {PENDING[case]}")
    from pyegeria.layout.egeria_check import check_layout

    root = build_tree(case, tmp_path / "tree", tmp_path / "outside")
    got = check_layout((SUITE / case / "layout.template.txt").read_text(encoding="utf-8"), lc.walk(str(root)).entries)
    exp = expected(case)
    key = lambda f: (f["offendingPath"], f["violationType"], f["expectedPattern"])
    assert sorted(({k: f[k] for k in ("violationType", "offendingPath", "expectedPattern")} for f in got["findings"]),
                  key=key) == sorted(egeria_form(exp["violations"]), key=key)
    assert (got["checkedCount"], got["conformanceScore"]) == (exp["checkedCount"], exp["conformanceScore"])


# ── reading Egeria's side ─────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("new_shape", [False, True], ids=["old-captured-shape", "new-built-from-source"])
def test_read_egeria_in_both_shapes(new_shape):
    eg = lc.read_egeria(report("cae-sweep-faulty", "f" * 64, new_shape=new_shape), report_guid="rep-1")
    assert (eg.checked_count, eg.violation_count, eg.score, eg.score_from_counts) == (42, 3, 92, False)
    assert eg.fingerprint == "f" * 64                       # the root one, not the first one in the list
    assert eg.layout_standard == LAYOUT_QN and eg.enforcement_mode == "enforced"
    assert len(eg.violation_annotations) == 3
    assert {lc.pair_key(f) for f in eg.violation_annotations} == {lc.pair_key(f) for f in eg.findings}


def test_read_egeria_takes_the_fingerprint_by_type_and_root_path_only():
    rows = [fingerprint_row("a" * 64, relative="sub"), fingerprint_row("b" * 64, algorithm="other"),
            conformance_row("cae-sweep-clean")]
    assert lc.read_egeria(rows).fingerprint == ""
    assert lc.read_egeria(rows + [fingerprint_row("c" * 64, relative="")]).fingerprint == "c" * 64


def test_read_egeria_without_a_conformance_annotation_is_none():
    assert lc.read_egeria([fingerprint_row("a" * 64)]) is None


def test_read_egeria_refuses_two_conformance_annotations():
    with pytest.raises(ValueError):
        lc.read_egeria([conformance_row("cae-sweep-clean"), conformance_row("cae-sweep-clean", guid="conf-2")])


OLD_LAYOUT_QN = "Example::DirectorySchemaType::hand-layout::0.0.1"


def test_two_conformance_rows_in_one_report_keep_the_bound_layouts():
    """A folder that carries an older layout's conformance annotation beside the new one: the bound layout's is read."""
    rows = [conformance_row("cae-sweep-clean", guid="conf-old", layout_qn=OLD_LAYOUT_QN),
            *report("cae-sweep-faulty", "f" * 64)]
    eg = lc.read_egeria(rows, report_guid="rep-1", layout_qualified_name=LAYOUT_QN)
    assert eg.conformance_guid == "conf-1"
    assert eg.layout_standard == LAYOUT_QN
    assert eg.violation_count == len(expected("cae-sweep-faulty")["violations"])


def test_two_conformance_rows_match_on_the_subject_too():
    old = conformance_row("cae-sweep-clean", guid="conf-old", layout_qn=OLD_LAYOUT_QN)
    new = conformance_row("cae-sweep-faulty", layout_qn="")
    new["detail"]["annotation_subject"] = LAYOUT_QN
    assert lc.read_egeria([old, new], layout_qualified_name=LAYOUT_QN).conformance_guid == "conf-1"


@pytest.mark.parametrize("qn", ["", "Example::DirectorySchemaType::neither::0.0.1"])
def test_two_conformance_rows_with_none_for_the_bound_layout_still_raise(qn):
    rows = [conformance_row("cae-sweep-clean", guid="conf-old", layout_qn=OLD_LAYOUT_QN),
            conformance_row("cae-sweep-faulty")]
    with pytest.raises(ValueError):
        lc.read_egeria(rows, layout_qualified_name=qn)


def test_one_conformance_row_is_read_whatever_layout_it_names():
    """The single-row case is unchanged: compare() reports another layout as OTHER_LAYOUT."""
    eg = lc.read_egeria([conformance_row("cae-sweep-clean", layout_qn=OLD_LAYOUT_QN)], layout_qualified_name=LAYOUT_QN)
    assert eg.layout_standard == OLD_LAYOUT_QN


def test_a_score_read_back_before_re_kept_it_is_computed_from_egerias_counts():
    eg = lc.read_egeria([conformance_row("cae-sweep-faulty", score=False)])
    assert (eg.score, eg.score_from_counts) == (92, True)


# ── the comparison ────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("new_shape", [False, True], ids=["old-captured-shape", "new-built-from-source"])
def test_faulty_case_agrees_in_full(tmp_path, new_shape):
    got, _ = compare_case(tmp_path, new_shape=new_shape)
    assert got["state"] == lc.COMPARED
    assert got["counts"] == {"agree": 3, "known_gap": 0, "disagreement": 0}
    assert got["scores"]["egeria"]["score"] == got["scores"]["resource_explorer_parity"]["score"] == 92
    assert got["scores"]["egeria"]["checked"] == got["scores"]["resource_explorer_parity"]["checked"] == 42
    assert "count_note" not in got and "cross_check_note" not in got


def test_clean_case_compares_with_no_findings(tmp_path):
    got, _ = compare_case(tmp_path, "cae-sweep-clean")
    assert got["state"] == lc.COMPARED and got["counts"] == {"agree": 0, "known_gap": 0, "disagreement": 0}
    assert got["scores"]["egeria"]["score"] == 100


def test_a_finding_only_egeria_made_is_a_disagreement(tmp_path):
    root = build_tree("cae-sweep-clean", tmp_path / "tree", tmp_path / "outside")
    eg = lc.read_egeria(report("cae-sweep-faulty", lc.walk(str(root)).fingerprint))   # Egeria's findings of another tree
    got = lc.compare(published=True, reach="egeria", egeria=eg, has_survey=True, root=str(root))
    assert got["counts"]["disagreement"] == 3 and got["counts"]["agree"] == 0
    assert {r["only"] for r in got["disagreement"]} == {"egeria"}


def test_a_misnamed_hint_rides_inside_agree(tmp_path):
    def hints(findings):
        return {f["offendingPath"]: {"hint": "misnamed", "looks_like": "PG-dp"} for f in findings
                if f["offendingPath"].endswith("dp_006_pressure180")}
    got, _ = compare_case(tmp_path, hints_for=hints)
    hinted = [r for r in got["agree"] if "hint" in r]
    assert len(hinted) == 1 and hinted[0]["offendingPath"].endswith("dp_006_pressure180")
    assert got["counts"]["disagreement"] == 0


def test_pairing_key_uses_the_pattern_for_missing_required_only():
    a = {"violationType": "UNEXPECTED_FILE", "offendingPath": "x/y", "expectedPattern": "a | b"}
    b = dict(a, expectedPattern="b | a")
    assert lc.pair_key(a) == lc.pair_key(b)
    m1 = {"violationType": "MISSING_REQUIRED", "offendingPath": "run_2", "expectedPattern": "report.pdf"}
    m2 = dict(m1, expectedPattern="notes.txt")
    assert lc.pair_key(m1) != lc.pair_key(m2)
    rows = lc.pair([a], [b])
    assert len(rows["agree"]) == 1 and "note" in rows["agree"][0]


def test_pairing_key_is_nfc():
    nfc = {"violationType": "UNEXPECTED_FILE", "offendingPath": unicodedata.normalize("NFC", "café")}
    nfd = dict(nfc, offendingPath=unicodedata.normalize("NFD", "café"))
    assert lc.pair_key(nfc) == lc.pair_key(nfd)


def test_known_gaps_name_their_row():
    not_carried = [{"gap": 1, "item": "RQ-deck"}, {"gap": 5, "item": "AO-sub name grammar"}, {"gap": 2, "item": "PG-x"}]
    kept = [{"finding_id": "f1", "path": "dp=004/input_deck.inp", "kind": "structure", "status": "missing",
             "rule_id": "RQ-deck"},
            {"finding_id": "f2", "path": "sub/bad_name.nii", "kind": "naming", "status": "misnamed",
             "rule_id": "AO-sub"},
            {"finding_id": "f3", "path": "E0210", "kind": "structure", "status": "duplicate", "rule_id": "GRID"},
            {"finding_id": "f4", "path": "meta.json", "kind": "content-type", "status": "missing-field"},
            {"finding_id": "f5", "path": "stray.tmp", "kind": "structure", "status": "unexpected", "rule_id": "AO"},
            {"finding_id": "f6", "path": "dp_006", "kind": "naming", "status": "misnamed", "rule_id": "PG-x"}]
    gaps = lc.known_gaps(kept, not_carried)
    assert [(g["gap"], g["finding_id"]) for g in gaps] == [(1, "f1"), (5, "f4"), (5, "f2"), (13, "f3")]
    assert gaps[0]["direction"] == "Egeria to add a conditional requirement"


def test_known_gaps_are_counted_beside_a_full_agreement(tmp_path):
    kept = [{"finding_id": "g1", "path": "campaign=2026-11-faulty/dp=004", "kind": "structure", "status": "missing",
             "rule_id": "RQ-kpis"}]
    got, _ = compare_case(tmp_path, re_kept_findings=kept, not_carried=[{"gap": 1, "item": "RQ-kpis"}])
    assert got["counts"] == {"agree": 3, "known_gap": 1, "disagreement": 0}


# ── absence is never agreement ────────────────────────────────────────────────────────────────────────────────────────
def test_each_absence_state_has_its_own_words(tmp_path):
    root = build_tree("cae-sweep-faulty", tmp_path / "tree", tmp_path / "outside")
    fp = lc.walk(str(root)).fingerprint
    eg = lc.read_egeria(report("cae-sweep-faulty", fp), report_at="2026-12-11T01:00:00")
    no_fp = lc.read_egeria(report("cae-sweep-faulty", fp, with_fingerprint=False))
    base = {"published": True, "reach": "egeria", "egeria": eg, "has_survey": True, "root": str(root),
                "layout_qualified_name": LAYOUT_QN}
    cases = {
        lc.NOT_PUBLISHED: {"published": False},
        lc.NO_REACH: {"reach": "re_only"},
        lc.MOUNTS_UNKNOWN: {"reach": "mounts_unknown"},
        lc.NO_SURVEY: {"has_survey": False, "egeria": None},
        lc.NO_LAYOUT_CHECK: {"egeria": None},
        lc.OTHER_LAYOUT: {"layout_qualified_name": "Example::DirectorySchemaType::another"},
        lc.NO_FINGERPRINT: {"egeria": no_fp},
        lc.RE_UNREADABLE: {"root": str(tmp_path / "absent")},
    }
    seen = set()
    for state, change in cases.items():
        got = lc.compare(**{**base, **change})
        assert (got["state"], got["compared"]) == (state, False), state
        assert "disagreement" not in got["words"].lower() and "agree" not in got["words"].lower()
        assert "counts" not in got
        seen.add(got["words"])
    assert len(seen) == len(cases)


def test_a_changed_folder_is_not_comparable(tmp_path):
    got, root = compare_case(tmp_path)
    assert got["state"] == lc.COMPARED
    (root / "campaign=2026-11-faulty" / "late_arrival.txt").write_text("")
    root_fp = lc.walk(str(root)).fingerprint
    assert root_fp
    again = lc.compare(published=True, reach="egeria", has_survey=True, root=str(root),
                       egeria=lc.read_egeria(report("cae-sweep-faulty", "e" * 64), report_at="2026-12-11T01:00:00"))
    assert again["state"] == lc.CHANGED and "2026-12-11T01:00:00" in again["words"]


def test_a_newer_profile_translation_is_said_not_hidden(tmp_path):
    got, _ = compare_case(tmp_path, template_now="campaign={cid:.+}/ [multiple]\n")
    assert got["state"] == lc.COMPARED and "layout_note" in got


def test_a_cross_check_mismatch_is_said(tmp_path):
    root = build_tree("cae-sweep-faulty", tmp_path / "tree", tmp_path / "outside")
    rows = report("cae-sweep-faulty", lc.walk(str(root)).fingerprint)
    rows = [r for r in rows if r["annotation_guid"] != "pv-0"]
    got = lc.compare(published=True, reach="egeria", has_survey=True, root=str(root), egeria=lc.read_egeria(rows))
    assert "cross_check_note" in got


def test_nothing_in_the_module_can_write_to_egeria():
    src = Path(lc.__file__).read_text(encoding="utf-8")
    for client in ("pyegeria.omvs", "SchemaMaker", "GovernanceOfficer", "MetadataExpert", "AssetMaker", "EgeriaTech"):
        assert client not in src


def test_the_reader_keeps_the_layout_fields():
    from resource_explorer.surveyors.egeria_survey_reader import _annotation_dict

    d = _annotation_dict("g", "FingerprintAnnotation", {
        "annotationType": "Change Fingerprint", "changeFingerprint": "ab", "changeFingerprintAlgorithm": "alg",
        "conformanceScore": 92, "offendingPath": "/r/x", "expectedPattern": "p", "ruleViolated": "R",
        "actionProperties": {"violationType": "UNEXPECTED_FILE", "relativePath": "x"},
        "additionalProperties": {"relativePath": "."}})
    assert (d["change_fingerprint"], d["change_fingerprint_algorithm"], d["conformance_score"]) == ("ab", "alg", 92)
    assert (d["offending_path"], d["expected_pattern"], d["rule_violated"]) == ("/r/x", "p", "R")
    assert d["action_properties"]["relativePath"] == "x" and d["additional_properties"]["relativePath"] == "."


# ── the Reviewer's round 1 (PR #1226): an unrun RE check is not "0 known gaps"; an old read-back is not "no fingerprint" ──
def test_re_check_of_says_which_run_and_never_reads_empty_as_none():
    assert lc.re_check_of([], "p")[1]["state"] == lc.RE_NO_RUN
    runs = [{"run_id": "2026-12-11T01:00:00+00:00", "rows": [
        {"profile_id": "p", "state": "checked", "record": {"findings": [{"path": "a", "status": "duplicate"}]}},
        {"profile_id": "q", "state": "checked", "reason": "too many findings to keep: 200001", "record": {"too_many": 200001}}]}]
    found, basis = lc.re_check_of(runs, "p")
    assert basis == {"state": lc.RE_CHECKED, "run_id": "2026-12-11T01:00:00+00:00", "words": ""} and len(found) == 1
    _, basis = lc.re_check_of(runs, "other")
    assert basis["state"] == lc.RE_NOT_THIS_PROFILE and basis["words"] == lc.RE_NOT_RUN_WORDS
    assert basis["run_id"] == "2026-12-11T01:00:00+00:00"
    _, basis = lc.re_check_of(runs, "q")
    assert basis["state"] == lc.RE_NOT_KEPT and "too many findings to keep" in basis["words"]


def test_an_unrun_re_check_gives_no_known_gap_count(tmp_path):
    basis = {"state": lc.RE_NO_RUN, "run_id": "", "words": lc.RE_NOT_RUN_WORDS}
    got, _ = compare_case(tmp_path, re_check=basis)
    assert got["state"] == lc.COMPARED and got["counts"]["known_gap"] is None and got["known_gap"] == []
    assert got["re_check"] == basis
    checked = {"state": lc.RE_CHECKED, "run_id": "2026-12-11T01:00:00+00:00", "words": ""}
    got, _ = compare_case(tmp_path / "again", re_check=checked)
    assert got["counts"]["known_gap"] == 0 and got["re_check"] == checked


def test_a_fingerprint_row_stored_before_re_kept_the_field_is_not_no_change_detection(tmp_path):
    root = build_tree("cae-sweep-faulty", tmp_path / "tree", tmp_path / "outside")
    old = {"annotation_guid": "fp-old", "annotation_type": "",
           "detail": {"type_name": "FingerprintAnnotation", "additional_properties": {"relativePath": "."}}}
    rows = [r for r in report("cae-sweep-faulty", "0" * 64, with_fingerprint=False)] + [old]
    eg = lc.read_egeria(rows)
    assert eg.fingerprint == "" and eg.fingerprint_not_kept is True
    got = lc.compare(published=True, reach="egeria", has_survey=True, root=str(root), egeria=eg)
    assert got["state"] == lc.FINGERPRINT_NOT_KEPT and "read Egeria's survey back again" in got["words"]
    no_fp = lc.read_egeria(report("cae-sweep-faulty", "0" * 64, with_fingerprint=False))
    assert no_fp.fingerprint_not_kept is False
    got = lc.compare(published=True, reach="egeria", has_survey=True, root=str(root), egeria=no_fp)
    assert got["state"] == lc.NO_FINGERPRINT
