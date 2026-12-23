"""Egeria's folder layout specification results beside Resource Explorer's full check (`layout_spec_compare`).

What Egeria finds is never worked out here: it is read from `fixtures/layout_specification/`, saved from Egeria's own
checker. The other tests use small made-up findings for the rules those results do not reach."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from resource_explorer import layout_compare as lc
from resource_explorer import layout_compare_run as lcr
from resource_explorer import layout_full_check as fc
from resource_explorer import layout_spec_compare as sc

DATA = Path(__file__).parent / "fixtures" / "layout_specification"
FP = "f" * 64


def saved(case: str) -> dict:
    return json.loads((DATA / f"{case}.json").read_text(encoding="utf-8"))


def entries_of(files: list[str]) -> list[str]:
    """The walk's entry lines for a list of files; a name ending in "/" is an empty folder."""
    out = set(files)
    for f in files:
        parts = f.rstrip("/").split("/")
        out.update("/".join(parts[:n]) + "/" for n in range(1, len(parts)))
    return sorted(out)


def egeria_of(case: dict, *, listed: int | None = None, fingerprint: str = FP) -> lc.EgeriaLayout:
    e = case["egeria"]
    qn = f"DataFolderLayoutSpecification::{case['profile']}::{case['version']}"
    row = {"annotation_guid": "conf", "annotation_type": lc.CONFORMANCE_ANNOTATION_TYPE, "detail": {
        "type_name": "DirectoryStructureAnnotation", "conformance_score": e["score"], "json_properties": {
            "layoutSpecification": qn, "enforcementMode": "advisory", "checkedCount": e["checked"],
            "uncheckedCount": e["unchecked"], "violationCount": len(e["violations"]),
            "violations": e["violations"][:listed]}}}
    out = lc.read_egeria([row], report_guid="r1", report_at="2026-12-22T10:00:00Z")
    out.fingerprint = fingerprint
    return out


def compare(case: dict, *, entries=None, egeria=None, full_check=None, **kw) -> dict:
    profile = case["profile"]
    entries = entries if entries is not None else entries_of(case["files"])
    return lc.compare(published=True, reach="egeria", egeria=egeria or egeria_of(case), has_survey=True, root="/made-up",
                      layout_qualified_name=f"DataFolderLayoutSpecification::{profile}::{case['version']}",
                      walker=lambda root: lc.Walk(FP, entries), full_check=full_check or lcr.full_check_for_profile(profile),
                      specification_not_carried=case["not_carried"], patterns=lcr.patterns_of_profile(profile),
                      profile_id=profile, **kw)


def numbers(out: dict) -> tuple:
    c = out["counts"]
    return c["agree"], c["disagreement"], c["egeria_only"], c["known_gap"]


# ── Egeria's own results ──────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("case, expected", [
    ("cae-sample", (5, 0, 0, 0)),
    ("fea-clean", (0, 0, 0, 0)),
    ("lakehouse-shared-fields", (0, 22, 0, 0)),              # a translation fault: seen as differences, never explained away
    ("lakehouse-separate-fields", (0, 0, 0, 0)),
    ("lakehouse-separate-fields-two-faults", (2, 0, 0, 0)),
    ("bids-top-folder-only", (0, 0, 0, 5)),
])
def test_against_what_egerias_own_checker_found(case, expected):
    data = saved(case)
    assert len(entries_of(data["files"])) == data["entries"]
    out = compare(data)
    assert out["state"] == lc.COMPARED and out["compared"] is True and numbers(out) == expected
    egeria = out["scores"]["egeria"]
    assert (egeria["checked"], egeria["unchecked"]) == (data["egeria"]["checked"], data["egeria"]["unchecked"])


def test_the_lakehouse_differences_are_egerias_alone():
    out = compare(saved("lakehouse-shared-fields"))
    assert {r["only"] for r in out["disagreement"]} == {"egeria"} and not out["egeria_only"]


def test_a_high_score_over_few_entries_is_said():
    out = compare(saved("bids-top-folder-only"))
    assert out["scores"]["egeria"]["score"] == 100
    assert out["looked_note"].startswith("Egeria looked at 4 of 2,770 entries."), "names starting with a dot are left out"
    assert "looked_note" not in compare(saved("cae-sample"))


def test_not_checked_entries_count_as_looked_at():
    data = saved("fea-clean")                                 # 27 checked and 28 not checked, of 64
    assert "looked_note" not in compare(data)
    data["egeria"]["unchecked"] = 0
    assert compare(data)["looked_note"].startswith("Egeria looked at 27 of 64 entries.")


# ── a list cut short, and what cannot be compared ─────────────────────────────────────────────────────────────────────
def test_what_a_cut_list_leaves_out_is_not_a_difference():
    data = saved("cae-sample")
    out = compare(data, egeria=egeria_of(data, listed=2))
    assert numbers(out) == (2, 0, 0, 0) and out["counts"]["not_listed"] == 3 and out["counts"]["egeria_listed"] == 2


def _refuses(entries):
    raise fc.NotRun("the profile does not load")


@pytest.mark.parametrize("change, state, words", [
    ({"fingerprint": ""}, lc.NO_FINGERPRINT, "without change detection"),
    ({"fingerprint": "0" * 64}, lc.CHANGED, "the folder has changed since"),
    ({"full_check": _refuses}, "", "could not run (the profile does not load)"),
])
def test_when_nothing_can_be_compared_egerias_findings_stand_alone_with_the_reason(change, state, words):
    data = saved("cae-sample")
    egeria = egeria_of(data, fingerprint=change.get("fingerprint", FP))
    out = compare(data, egeria=egeria, full_check=change.get("full_check"))
    assert out["state"] == lc.SPECIFICATION and out["compared"] is False and out["reason_state"] == state
    assert words in out["words"] and "older layout model" not in out["words"]
    assert len(out["findings"]) == 5 and "agree" not in out and "disagreement" not in out


# ── the pairing rules, on made-up findings ────────────────────────────────────────────────────────────────────────────
def own(path, status="missing", rule="RQ-a") -> dict:
    return {"path": path, "status": status, "rule_id": rule, "finding_id": f"id-{path}", "reason": ""}


def check_of(findings=(), seen=()) -> fc.FullCheck:
    out = fc.FullCheck(findings=list(findings), seen=set(seen))
    for f in findings:
        folder, _, name = f["path"].rpartition("/")
        if f["status"] == "missing":
            out.missing.setdefault(folder, set()).add(name)
        else:
            out.at.add(f["path"])
    return out


def violation(kind, path, pattern="", rule="made-up:R") -> dict:
    return {"violationType": kind, "offendingPath": path, "expectedPattern": pattern, "ruleId": rule}


def group(violations=(), findings=(), entries=(), *, not_carried=(), patterns=None, seen=(), capped=False,
          required_folders=None) -> dict:
    return sc.group(list(violations), check_of(findings, seen), list(entries), not_carried=list(not_carried),
                    patterns=patterns or {}, profile_id="made-up", capped=capped, required_folders=required_folders)


@pytest.mark.parametrize("kind", ["UNEXPECTED_DIRECTORY", "UNEXPECTED_FILE", "MISNAMED", "TOO_MANY"])
@pytest.mark.parametrize("status", ["misnamed", "unexpected"])
def test_an_entry_pairs_by_path_whatever_each_side_calls_it(kind, status):
    out = group([violation(kind, "a/b")], [own("a/b", status, "AO-a")])
    assert len(out["agree"]) == 1 and not out["disagreement"]


def test_a_missing_item_pairs_on_the_folder_and_the_expected_name():
    out = group([violation("MISSING_REQUIRED", "a", "ses-{s:[0-9]+}/")], [own("a/ses-02")])
    assert len(out["agree"]) == 1 and not out["disagreement"]
    out = group([violation("MISSING_REQUIRED", "a", "other.txt")], [own("a/ses-02")], seen=["a"])
    assert sorted(r["only"] for r in out["disagreement"]) == ["egeria", "resource_explorer"]


def test_a_missing_item_and_an_unexpected_one_on_one_path_are_two_faults():
    out = group([violation("UNEXPECTED_FILE", "a/x")], [own("a/x")], seen=["a", "a/x"])
    assert not out["agree"] and len(out["disagreement"]) == 2


@pytest.mark.parametrize("kind", sc.CONTENT_KINDS)
def test_findings_about_what_is_inside_a_file_are_only_egerias(kind):
    out = group([violation(kind, "a/x.json", "Name")], seen=["a", "a/x.json"])
    assert [r["why"] for r in out["egeria_only"]] == ["content"] and not out["disagreement"]


def test_a_finding_on_the_same_file_as_a_content_one_is_still_shown():
    out = group([violation(sc.CONTENT_KINDS[0], "a/x.json", "Name")], [own("a/x.json", "misnamed", "NG-a")],
                seen=["a", "a/x.json"])
    assert [r["why"] for r in out["egeria_only"]] == ["content"]
    assert [(r["offendingPath"], r["only"]) for r in out["disagreement"]] == [("a/x.json", "resource_explorer")]


def test_hidden_is_only_egerias_and_allowed_is_a_difference():
    out = group([violation("UNEXPECTED_FILE", "a/x"), violation("UNEXPECTED_FILE", "build/y")], seen=["a", "a/x"])
    assert [(r["offendingPath"], r["why"]) for r in out["egeria_only"]] == [("build/y", "hidden")]
    assert [r["offendingPath"] for r in out["disagreement"]] == ["a/x"]


def test_the_layout_a_rule_came_from_is_named_only_when_it_is_another():
    out = group([violation("UNEXPECTED_FILE", "a/x", rule="base-study:AO-top"), violation("UNEXPECTED_FILE", "a/y")],
                seen=["a", "a/x", "a/y"])
    assert [r.get("note", "") for r in out["disagreement"]] == ["a rule of base-study", ""]


# ── which item explains a finding ─────────────────────────────────────────────────────────────────────────────────────
class Pattern:
    def __init__(self, *paths, pattern=""):
        self.paths, self.pattern = paths, pattern

    def match(self, path):
        return {} if path in self.paths else None


def test_having_a_list_is_not_enough():
    out = group(findings=[own("a/x", rule="RQ-b")], not_carried=[{"item": "RQ-a", "what": "w"}])
    assert not out["known_gap"] and [r["only"] for r in out["disagreement"]] == ["resource_explorer"]


def test_an_item_that_names_the_rule_explains_it():
    out = group(findings=[own("a/x")], not_carried=[{"item": "RQ-a", "what": "a check Egeria's layouts do not have"}])
    assert not out["disagreement"] and "Egeria will not check RQ-a" in out["known_gap"][0]["note"]


def test_a_rule_left_out_in_some_folders_is_a_gap_only_in_those_folders():
    item = {"item": "RQ-session in some folders",
            "what": "Egeria does not ask it of a folder that holds one of: anat, func"}
    findings = [own("sub-01/ses-02", rule="RQ-session"), own("sub-02/ses-02", rule="RQ-session")]
    out = group(findings=findings, entries=["sub-01/", "sub-01/anat/", "sub-02/", "sub-02/ses-01/", "sub-02/ses-01/anat/"],
                not_carried=[item])
    assert [g["path"] for g in out["known_gap"]] == ["sub-01/ses-02"]
    assert [r["offendingPath"] for r in out["disagreement"]] == ["sub-02/ses-02"], "anat is deeper there, not in the folder"


def test_a_folder_whose_contents_are_not_judged_explains_what_is_in_it_but_not_what_it_requires():
    item, patterns = {"item": "PG-t contents", "what": "w"}, {"PG-t": Pattern("t")}
    findings = [own("t/stray", "unexpected"), own("t/needed"), own("t/deep/needed"), own("u/stray", "unexpected")]
    out = group(findings=findings, not_carried=[item], patterns=patterns)
    assert [g["path"] for g in out["known_gap"]] == ["t/deep/needed", "t/stray"]
    assert [r["offendingPath"] for r in out["disagreement"]] == ["t/needed", "u/stray"]


@pytest.mark.parametrize("item, pattern, folder_key, top", [("PG-t contents", Pattern("t", pattern="t"), "t/", "t/"),
                                                             (". contents", None, ".", "")])
def test_what_is_in_a_required_folder_is_checked_so_it_is_not_explained(item, pattern, folder_key, top):
    findings = [own(f"{top}data/needed"), own(f"{top}other/needed")]
    out = group(findings=findings, not_carried=[{"item": item, "what": "w"}], patterns={"PG-t": pattern} if pattern else {},
                required_folders={folder_key: ["data"]})
    assert [r["offendingPath"] for r in out["disagreement"]] == [f"{top}data/needed"]
    assert [g["path"] for g in out["known_gap"]] == [f"{top}other/needed"]


def test_the_required_folders_are_read_from_the_specification():
    from types import SimpleNamespace as Made

    from resource_explorer import layout_publish as lp

    made = Made(segments=[{"key": "t/data/", "segmentType": "directory", "namePattern": "data"},
                          {"key": "t/a.txt", "segmentType": "file", "namePattern": "a.txt"},
                          {"key": "t/other/", "segmentType": "directory", "namePattern": "other"}],
                rules=[{"kind": "required", "folder": "t/", "segment": "t/data/"},
                       {"kind": "required", "folder": "t/", "segment": "t/a.txt"},
                       {"kind": "allowed", "folder": "t/", "segment": "t/other/"}])
    prep = lp.Prepared.__new__(lp.Prepared)
    prep.specification, prep.bases = made, []
    assert prep.required_folders() == {"t/": ["data"]}
    assert lp.prepare("cae-sweep").required_folders(), "a shipped specification's own rules have the form read here"


def test_a_pattern_left_out_explains_everything_below_it():
    item, patterns = {"item": "PG-t (n)", "what": "w"}, {"PG-t": Pattern("t")}
    out = group(findings=[own("t/x"), own("u/x")], not_carried=[item], patterns=patterns)
    assert [g["path"] for g in out["known_gap"]] == ["t/x"] and len(out["disagreement"]) == 1


# ── the stand-in for an empty folder ──────────────────────────────────────────────────────────────────────────────────
def test_the_file_put_in_an_empty_folder_is_never_a_finding():
    data = saved("cae-sample")
    point = next(f for f in data["files"] if "/dp=" in f).rsplit("/", 1)[0]
    entries = entries_of([*data["files"], f"{point}/attempt=01/"])
    check = lcr.full_check_for_profile("cae-sweep")(entries)
    assert any(e.endswith("attempt=01/") for e in entries)
    assert not any(fc.PLACEHOLDER in f["path"] for f in check.findings) and not any(fc.PLACEHOLDER in p for p in check.at)
