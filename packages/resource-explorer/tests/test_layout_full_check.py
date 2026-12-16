"""What both engines find on the published layout is looked up in Resource Explorer's full check of the same walk: what the
full check does not have is "only Egeria", never "agree".

Public suite trees and made-up ones, as real empty files; nothing contacts Egeria.
"""
from __future__ import annotations

import pytest

from resource_explorer import layout_compare as lc
from resource_explorer import layout_compare_run as run
from resource_explorer import layout_full_check as full
from resource_explorer import layout_publish as lp
from tests.test_layout_compare import LAYOUT_QN, build_tree, compare_case

PROFILE = "cae-sweep"
SWEEP = "proj-2026-11"
RUN = ("kpis.json", "input_deck.inp", "solve.log")
KEY_VALUE = [f"{SWEEP}/_campaign_manifest.json", f"{SWEEP}/_directory_schema.json", f"{SWEEP}/baseline/part.step"] + [
    f"{SWEEP}/speed={i}_flow=1.5/{f}" for i in (1, 2) for f in RUN]


def _write(root, paths):
    for p in paths:
        (root / p).parent.mkdir(parents=True, exist_ok=True)
        (root / p).write_text("")
    return root


def _compare(root, template, **kw):
    """The comparison when Egeria found exactly what its own rules find on the published layout."""
    from pyegeria.layout.egeria_check import check_layout

    here = lc.walk(str(root))
    theirs = check_layout(template, here.entries)
    eg = lc.EgeriaLayout(report_guid="r", report_at="t")
    eg.expression, eg.fingerprint, eg.layout_standard = template, here.fingerprint, LAYOUT_QN
    eg.findings, eg.checked_count = theirs["findings"], theirs["checkedCount"]
    args = {"full_check": run.full_check_for_profile(PROFILE), **kw}
    return lc.compare(published=True, reach="egeria", egeria=eg, has_survey=True, root=str(root),
                      layout_qualified_name=LAYOUT_QN, **args)


def _paths(rows):
    return sorted(r["offendingPath"] for r in rows)


#: The layout a key=value sweep is published as when its design points' pattern is left out.
CUT_DOWN = f"""{SWEEP}/
{SWEEP}/_campaign_manifest.json
{SWEEP}/_directory_schema.json
{SWEEP}/baseline/
"""


def test_what_the_published_layout_leaves_out_is_only_egerias_and_a_real_one_still_agrees(tmp_path):
    got = _compare(_write(tmp_path, [*KEY_VALUE, f"{SWEEP}/stray/x.bin"]), CUT_DOWN)
    assert _paths(got["agree"]) == [f"{SWEEP}/stray"]
    assert _paths(got["egeria_only"]) == [f"{SWEEP}/speed=1_flow=1.5", f"{SWEEP}/speed=2_flow=1.5"]
    assert {(r["only"], r["why"]) for r in got["egeria_only"]} == {("egeria", full.INCOMPLETE)}
    assert got["counts"]["agree"] == 1 and got["counts"]["egeria_only"] == 2 and got["counts"]["disagreement"] == 0
    assert got["full_check"] == {"state": "ran", "words": ""}


def test_a_requirement_the_profile_does_not_make_is_only_egerias(tmp_path):
    got = _compare(_write(tmp_path, KEY_VALUE), CUT_DOWN + f"{SWEEP}/system/\n")
    (row,) = [r for r in got["egeria_only"] if r["violationType"] == "MISSING_REQUIRED"]
    assert row["offendingPath"] == SWEEP and row["why"] == full.INCOMPLETE and got["agree"] == []


def test_a_missing_item_both_find_agrees(tmp_path):
    got = _compare(_write(tmp_path, [p for p in KEY_VALUE if "baseline" not in p and "_manifest" not in p]
                          + [f"{SWEEP}/baseline/part.step"]), CUT_DOWN)
    assert "MISSING_REQUIRED" in {r["violationType"] for r in got["agree"]}


def test_the_faulty_case_still_agrees_in_full_its_misnamed_folder_too(tmp_path):
    got, _ = compare_case(tmp_path, full_check=run.full_check_for_profile(PROFILE))
    assert got["counts"] == {"agree": 3, "known_gap": 0, "disagreement": 0, "caught_elsewhere": 0, "egeria_only": 0}
    assert any(p.endswith("dp_006_pressure180") for p in _paths(got["agree"])), "misnamed here, unexpected there: one problem"


def test_an_entry_the_profile_hides_says_so_not_that_the_layout_is_incomplete(tmp_path):
    got, _ = compare_case(tmp_path, "hidden-role-unexpected", full_check=run.full_check_for_profile(PROFILE))
    (row,) = got["egeria_only"]
    assert row["why"] == full.HIDDEN and got["agree"] == []


def test_an_item_missing_from_a_folder_that_holds_only_hidden_files_is_hidden(tmp_path):
    """The layout is right there: the profile hides all that is in the folder, so the full check never judges it."""
    required = f"{SWEEP}/\n{SWEEP}/_campaign_manifest.json\n{SWEEP}/baseline/\n"
    got = _compare(_write(tmp_path / "hidden", [f"{SWEEP}/__pycache__/x.pyc"]), required)
    missing = [r["why"] for r in got["egeria_only"] if r["violationType"] == "MISSING_REQUIRED"]
    assert missing == [full.HIDDEN] * 2 and got["agree"] == []

    (tmp_path / "empty" / SWEEP).mkdir(parents=True)
    got = _compare(tmp_path / "empty", required)
    assert [r["violationType"] for r in got["agree"]] == ["MISSING_REQUIRED"] * 2 and got["egeria_only"] == []


def test_an_empty_stray_folder_and_a_link_to_a_folder_are_judged_by_name(tmp_path):
    root, outside = _write(tmp_path / "tree", KEY_VALUE), tmp_path / "outside"
    outside.mkdir()
    (root / SWEEP / "empty").mkdir()
    (root / SWEEP / "linked").symlink_to(outside, target_is_directory=True)
    (root / SWEEP / "speed=3_flow=1.5").symlink_to(outside, target_is_directory=True)
    got = _compare(root, CUT_DOWN)
    assert _paths(got["agree"]) == [f"{SWEEP}/empty", f"{SWEEP}/linked"]
    assert f"{SWEEP}/speed=3_flow=1.5" in _paths(got["egeria_only"])


def test_a_full_check_that_cannot_run_says_what_agree_then_means(tmp_path):
    def cannot(entries):
        raise full.NotRun("made-up reason")

    got = _compare(_write(tmp_path, KEY_VALUE), CUT_DOWN, full_check=cannot)
    assert got["counts"]["egeria_only"] is None and got["counts"]["agree"] == 2 and got["egeria_only"] == []
    assert "could not run (made-up reason)" in got["full_check"]["words"]


@pytest.mark.parametrize("profile_id,reason", [("no-such-profile", "does not load"), ("code-repo", "no conformance checks")])
def test_why_a_full_check_cannot_run(profile_id, reason):
    with pytest.raises(full.NotRun, match=reason):
        run.full_check_for_profile(profile_id)(["a.txt"])


def test_a_name_the_recognizer_cannot_read_is_said():
    with pytest.raises(full.NotRun, match="tab or a line break"):
        full.file_list(["a\tb.txt"])


def test_a_wrong_case_name_is_one_problem():
    check = full.FullCheck(at={"x/readme"}, misnamed={"x": {"readme"}}, seen={"x/readme", "x"})
    missing = {"violationType": "MISSING_REQUIRED", "offendingPath": "x", "expectedPattern": "README"}
    assert check.has(missing) and not check.has({**missing, "expectedPattern": "LICENSE"})
    assert check.has({"violationType": "UNEXPECTED_FILE", "offendingPath": "x/readme"})


def test_the_profiles_layout_as_it_is_published_today_gives_no_false_agreement(tmp_path):
    """Whatever today's translation leaves out: on a tree the full check passes, nothing is ever "agree"."""
    root = _write(tmp_path, KEY_VALUE)
    assert run.full_check_for_profile(PROFILE)(lc.walk(str(root)).entries).at == set()
    assert _compare(root, lp.prepare(PROFILE).template)["agree"] == []


def test_the_activity_line_counts_them():
    counts = {"agree": 1, "known_gap": 0, "disagreement": 0, "egeria_only": 2}
    words = run.outcome_words({"profile_id": "p", "result": {"compared": True, "counts": counts}})[1]
    assert words.endswith("0 disagreement · 2 only Egeria reports")
    assert "not run" not in words
    not_run = run.outcome_words({"profile_id": "p", "result": {"compared": True, "counts": {**counts, "egeria_only": None}}})[1]
    assert not_run.endswith("0 disagreement · full check not run")
    assert "only Egeria" not in run.outcome_words({"profile_id": "p", "result": {"compared": True, "counts": {**counts, "egeria_only": 0}}})[1]


def test_the_full_check_leaves_nothing_behind(tmp_path, monkeypatch):
    import tempfile

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    root = build_tree("cae-sweep-clean", tmp_path / "tree", tmp_path / "outside")
    run.full_check_for_profile(PROFILE)(lc.walk(str(root)).entries)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["outside", "tree"]
