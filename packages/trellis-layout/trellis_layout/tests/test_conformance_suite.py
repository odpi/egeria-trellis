"""The layout conformance suite (packages/trellis-layout/conformance-suite/) through RE's parity path (recognizer/egeria_layout.py), and the
parity path's own rules: Egeria's directory-layout check (DirectoryLayout, PathSegment, LayoutValidation in file-survey-connectors) in
Python. Names only: no file of a surveyed tree is opened."""
import json
import os
from pathlib import Path

import pytest

from recognizer import egeria_layout as el
from recognizer import listpaths
from recognizer.layout_profile import load_profile
from recognizer.recognize import Recognizer

ROOT = Path(__file__).resolve().parent.parent
SUITE = ROOT.parent / "conformance-suite"
CASES = sorted(d.name for d in SUITE.iterdir() if d.is_dir())
PENDING = {"cae-sweep-faulty-gap1": "gap 1"}          # skipped by name, never passed; see each case's README.md


def _expected(name):
    return json.loads((SUITE / name / "expected.json").read_text(encoding="utf-8"))


def _run(name):
    d = SUITE / name
    return el.check((d / "layout.template.txt").read_text(encoding="utf-8"), el.read_entries_file(d / "tree.paths.tsv"))


# ---- the suite --------------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("name", CASES)
def test_case(name):
    if name in PENDING:
        pytest.skip(f"pending {PENDING[name]}")
    assert _run(name).expected() == _expected(name)


@pytest.mark.parametrize("name", CASES)
def test_case_files(name):
    d = SUITE / name
    want = {"tree.paths.tsv", "expected.json", "README.md"} | (set() if name in PENDING else {"layout.template.txt"})
    assert want <= {p.name for p in d.iterdir()}
    exp = _expected(name)
    assert set(exp) == {"violations", "checkedCount", "conformanceScore"}
    assert exp["violations"] == sorted(exp["violations"], key=lambda v: (v["relativePath"], v["violationType"], v["expectedPattern"]))
    assert all(v["violationType"] in el.VIOLATION_TYPES for v in exp["violations"])
    for f in d.iterdir():
        f.read_text(encoding="ascii")                 # the suite is ASCII only


def test_pending_cases_exist_and_say_so():
    for name, gap in PENDING.items():
        assert name in CASES
        assert f"Pending {gap}" in (SUITE / name / "README.md").read_text(encoding="utf-8")


def test_the_cae_cases_carry_the_egeria_survey_numbers():
    """Egeria 6.4-SNAPSHOT surveyed folders holding these trees on 2026-12-07: clean 42 checked, 100; faulty 42 checked, 3 violations, 92."""
    assert (_expected("cae-sweep-clean")["checkedCount"], _expected("cae-sweep-clean")["conformanceScore"]) == (42, 100)
    f = _expected("cae-sweep-faulty")
    assert (f["checkedCount"], len(f["violations"]), f["conformanceScore"]) == (42, 3, 92)


def test_the_cae_trees_are_the_fixtures_campaigns():
    rows = [line.split("\t")[0] for line in (ROOT / "samples" / "cae_sweep_fixture.paths.tsv").read_text(encoding="utf-8").splitlines() if line]
    for which in ("clean", "faulty"):
        tree = (SUITE / f"cae-sweep-{which}" / "tree.paths.tsv").read_text(encoding="utf-8").splitlines()
        assert tree == [r for r in rows if r.startswith(f"campaign=2026-11-{which}/")]


# ---- relevance never reaches the parity path (row 12) -----------------------------------------------------------------------------------------
def test_a_hidden_role_file_is_a_parity_finding_that_re_conformance_does_not_see(tmp_path):
    name = "hidden-role-unexpected"
    stray = "campaign=2026-12-x/dp=001_pressure=1_cup=1_fric=1/stray.log"
    assert stray in {v["relativePath"] for v in _run(name).violations}
    files = [p for p in (SUITE / name / "tree.paths.tsv").read_text(encoding="utf-8").splitlines() if not p.endswith("/")]
    (tmp_path / "paths.tsv").write_text("".join(f"{p}\t1\n" for p in sorted(files)), encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()
    Recognizer(load_profile("cae-sweep", __import__("recognizer.layout_profile", fromlist=["SHIPPED_DIR"]).SHIPPED_DIR)).run(tmp_path / "paths.tsv", out)
    found = [json.loads(x) for x in (out / "findings.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    assert stray not in {f["path"] for f in found if f.get("grain") == "conformance"}     # RE's own measure is unchanged


def test_re_conformance_on_the_faulty_campaign_is_unchanged(tmp_path):
    """RE's existing conformance() keeps its own count (38 entries: relevance hides each solve.log) and its own statuses."""
    rows = [r for r in (ROOT / "samples" / "cae_sweep_fixture.paths.tsv").read_text(encoding="utf-8").splitlines()
            if r.startswith("campaign=2026-11-faulty/")]
    (tmp_path / "paths.tsv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()
    Recognizer(load_profile("cae-sweep", __import__("recognizer.layout_profile", fromlist=["SHIPPED_DIR"]).SHIPPED_DIR)).run(tmp_path / "paths.tsv", out)
    c = json.loads((out / "classes.json").read_text(encoding="utf-8"))["conformance"]
    assert c["checked"]["entries"] == 38 and c["findings_total"] == 5
    assert c["findings"]["naming"] == {"misnamed": 1}


# ---- the misnamed hint (row 2) ----------------------------------------------------------------------------------------------------------------
def test_a_misnamed_design_point_is_unexpected_with_a_hint():
    prof = load_profile("cae-sweep", __import__("recognizer.layout_profile", fromlist=["SHIPPED_DIR"]).SHIPPED_DIR)
    v = _run("cae-sweep-faulty")
    files = [f for a in prof.allowed_only for f in a.files]
    hints = el.misnamed_hints(v.violations, prof.path_grammar, prof.name_grammar, files)
    p = "campaign=2026-11-faulty/dp_006_pressure180"
    assert next(x for x in v.violations if x["relativePath"] == p)["violationType"] == "UNEXPECTED_DIRECTORY"
    assert hints == {p: {"hint": "misnamed", "looks_like": "PG-dp-any", "rule_id": "PG-dp-any"}}
    assert v.score == 92                              # the hint changes nothing in the finding or the score


def test_a_file_differing_only_in_case_gets_a_hint_and_the_required_one_is_missing():
    v = el.check("data/\ndata/kpis.json\n", el.read_entries(["data/Kpis.json"]))
    assert v.expected()["violations"] == [
        {"violationType": "MISSING_REQUIRED", "relativePath": "data", "expectedPattern": "kpis.json"},
        {"violationType": "UNEXPECTED_FILE", "relativePath": "data/Kpis.json", "expectedPattern": "kpis.json"}]
    assert el.misnamed_hints(v.violations, allowed_files=["kpis.json"]) == {
        "data/Kpis.json": {"hint": "misnamed", "looks_like": "kpis.json", "reason": "case"}}


# ---- the template -----------------------------------------------------------------------------------------------------------------------------
def test_the_cae_template_parses_as_egeria_builds_it():
    top = el.parse_template((SUITE / "cae-sweep-faulty" / "layout.template.txt").read_text(encoding="utf-8"))
    [campaign] = top
    # only what the profile's `required` names is required; variable directories are [optional] [multiple] (parity rule, 2026-12-07)
    assert campaign.type == el.DIRECTORY and campaign.multiple and not campaign.required
    names = [s.shown for s in campaign.children]
    assert names[:3] == ["_campaign_manifest.json", "_directory_schema.json", "baseline/"] and len(names) == 4
    dp = campaign.children[3]
    assert dp.multiple and not dp.required and len(dp.children) == 8
    attempt = dp.children[-1]
    assert attempt.shown == "attempt={a:[0-9]{2}}/" and not attempt.required and attempt.multiple


def test_an_intermediate_directory_is_required_unless_declared():
    """As fromTemplate: a directory that only appears inside a longer line is created required and not multiple."""
    [a] = el.parse_template("a/b.txt [optional]\n")
    assert a.required and not a.multiple and not a.children[0].required
    v = el.check("a/b.txt [optional]\n", el.read_entries([]))
    assert v.expected()["violations"] == [{"violationType": "MISSING_REQUIRED", "relativePath": "", "expectedPattern": "a/"}]


def test_flags_comments_and_a_variable_without_a_regex():
    top = el.parse_template("# a comment\n\n{any}/ [role=data] [multiple]\n")
    assert top[0].role == "data" and top[0].multiple and top[0].matches("x y") and not top[0].matches("a/b")


@pytest.mark.parametrize("rx, ok", [
    ("[0-9]{4}-[0-9]{2}-[a-z0-9-]+", True), ("[0-9]+(\\.[0-9]+)?", True), ("\\d{3}", True), ("a|b", True), ("(?=x)x", True),
    ("(?!)", True), ("a*?", True), ("[^/]", True), ("(?:ab)+", True),
    ("(?P<n>a)", False), ("(?<n>a)", False), ("(?i)a", False), ("a++", False), ("(?>a)", False), ("(?<=a)b", False),
    ("\\w+", False), ("\\s", False), ("^a$", False), ("a\\b", False), ("[a-z&&[^b]]", False), ("[[a]]", False), ("a{", False),
    ("x}", False), ("(a)\\1", False), ("(", False),
    # the Java 21 / Python probe's gaps: Java refuses, or reads them differently
    ("a(?#note)b", False), ("a\\vb", False), ("[\\b]", False), ("\\0", False), ("[\\1]", False), ("\\101", False),
    ("\\U00000041", False), ("\\\\v", True), ("[(?#)]", True), ("a\\.b", True),
])
def test_the_shared_regex_subset(rx, ok):
    assert (el.shared_regex_problem(rx) is None) is ok


def test_a_template_with_a_regex_outside_the_subset_is_refused():
    with pytest.raises(el.LayoutTemplateError, match="outside the shared Java/Python subset"):
        el.parse_template("{name:\\w+}.txt\n")


def test_the_score_rounds_down_and_never_goes_below_zero():
    v = el.Validation(violations=[{}] * 3, checked=42)
    assert v.score == 92
    assert el.Validation(violations=[{}] * 2, checked=2).score == 0
    assert el.Validation(violations=[], checked=0).score == 100


# ---- the entries, from a real folder (row 8) ----------------------------------------------------------------------------------------------------
@pytest.mark.skipif(not hasattr(os, "symlink"), reason="no symbolic links here")
def test_listpaths_entries_from_a_real_folder_give_the_symbolic_links_case(tmp_path):
    root = tmp_path / "root"
    (root / "target_dir").mkdir(parents=True)
    (root / "target_dir" / "run.json").write_text("{}", encoding="utf-8")
    (root / "real.csv").write_text("x", encoding="utf-8")
    links = tmp_path / "links"
    links.mkdir()
    os.symlink(root / "target_dir", links / "current")
    os.symlink(root / "real.csv", links / "data.csv")
    os.symlink(root / "target_dir", links / "stray")
    (links / ".DS_Store").write_text("", encoding="utf-8")
    (links / "empty").mkdir()
    lines = listpaths.walk_entries(links)
    assert lines == [".DS_Store", "current/\tsymlink", "data.csv\tsymlink", "empty/", "stray/\tsymlink"]
    v = el.check((SUITE / "symbolic-links" / "layout.template.txt").read_text(encoding="utf-8"), el.read_entries(lines))
    got = v.expected()
    assert {"violationType": "UNEXPECTED_DIRECTORY", "relativePath": "empty", "expectedPattern": "current/"} in got["violations"]
    got["violations"] = [x for x in got["violations"] if x["relativePath"] != "empty"]
    want = _expected("symbolic-links")
    assert got["violations"] == want["violations"] and got["checkedCount"] == want["checkedCount"] + 1


def test_an_re_path_list_reads_as_entries():
    t = el.read_entries(["a/b.txt\t12", "c.txt\t0"])
    assert t.dirs[""] == {"a": (True, False), "c.txt": (False, False)} and t.dirs["a"] == {"b.txt": (False, False)}


def test_a_token_reads_digit_classes_as_java_does():
    """\\d and \\D match ASCII digits only (re.ASCII), as Java's do: a non-ASCII digit is not a \\d."""
    [seg] = el.parse_template("run-{n:\\d+}.txt\n")
    assert seg.matches("run-42.txt") and not seg.matches("run-\u0664\u0662.txt")      # Arabic-Indic 42
    [other] = el.parse_template("v{x:\\D}.txt\n")
    assert other.matches("v\u0664.txt") and not other.matches("v4.txt")
