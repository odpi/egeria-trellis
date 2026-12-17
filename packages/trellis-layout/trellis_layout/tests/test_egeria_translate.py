"""Layout parity step 2: the translator from a layout profile's conformance part to Egeria's directory-layout template.

The golden test: cae-sweep's translation gives the findings and scores of the shared conformance suite's cae-sweep cases
(recorded from the hand translation an Egeria survey checked, three findings on the faulty campaign), and every shipped
profile translates byte for byte as pyegeria's own translator writes it.
"""

import json
from pathlib import Path

import pytest
import yaml
from pyegeria.layout.translate import profile_to_template

from recognizer.egeria_layout import check, parse_template, read_entries
from recognizer.egeria_translate import TranslationError, main, translate
from recognizer.layout_profile import SHIPPED_DIR

SUITE = Path(__file__).resolve().parents[2] / "conformance-suite"


@pytest.mark.parametrize("profile", sorted(p.stem for p in SHIPPED_DIR.glob("*.yaml")))
def test_every_shipped_profile_translates_as_pyegeria_translates_it(profile):
    """The translator is pyegeria's; `translate` only finds the profile and what it extends."""
    docs = {p.stem: yaml.safe_load(p.read_text(encoding="utf-8")) for p in SHIPPED_DIR.glob("*.yaml")}
    try:
        theirs = profile_to_template(docs[profile], docs).template
    except ValueError:
        with pytest.raises(TranslationError):
            translate(profile)
        return
    assert translate(profile).template == theirs


def test_a_file_glob_is_a_variable_file_segment_never_a_literal_name():
    """Written as `*.msh`, Egeria would look for a file of that name and call every real mesh unexpected."""
    template = translate("cae-sweep").template
    assert r"baseline/{file:[^/]*\.msh} [optional] [multiple]" in template.splitlines()
    assert "/*." not in template
    found = check(template, read_entries(["baseline/one.msh", "baseline/two.msh", "baseline/notes.doc"])).expected()
    assert [v["relativePath"] for v in found["violations"]] == ["baseline/notes.doc"]


def test_cae_sweep_lists_what_it_does_not_carry_with_its_gap():
    t = translate("cae-sweep")
    assert (t.profile_id, t.version, t.publishable) == ("cae-sweep", "0.3.0", True)
    assert t.gaps == [1, 2, 6, 10]
    assert [n["item"] for n in t.not_carried if n["gap"] == 1][:3] == ["RQ-dp-deck", "RQ-dp-log", "RQ-dp-kpis"]
    assert [n["item"] for n in t.not_carried if n["gap"] == 2] == ["PG-dp-any"]
    assert "{cid}" in [n["item"] for n in t.not_carried if n["gap"] == 6]
    assert t.description().startswith("Translated from layout profile cae-sweep 0.3.0. Not carried: PG-dp-any (gap 2")
    props = t.additional_properties()
    assert props["sourceProfile"] == "cae-sweep" and props["sourceVersion"] == "0.3.0"
    assert "gap 1: RQ-dp-deck" in props["notCarried"] and all(isinstance(v, str) for v in props.values())


def test_the_translated_template_gives_the_suite_findings():
    template = translate("cae-sweep").template
    for case in ("cae-sweep-clean", "cae-sweep-faulty"):
        tree = read_entries((SUITE / case / "tree.paths.tsv").read_text().splitlines())
        expected = json.loads((SUITE / case / "expected.json").read_text())
        got = check(template, tree).expected()
        for v in got["violations"] + expected["violations"]:
            del v["expectedPattern"]          # the suite's own, shorter template lists fewer allowed names
        assert got == expected, case


@pytest.mark.parametrize("profile", sorted(p.stem for p in SHIPPED_DIR.glob("*.yaml")))
def test_every_shipped_profile_translates_reads_back_or_is_refused(profile):
    try:
        t = translate(profile)
    except TranslationError as exc:
        assert profile in str(exc)
        return
    if t.publishable:
        assert parse_template(t.template)
        assert t.template.endswith("\n") and not t.template.endswith("\n\n")
    else:
        assert t.template == "" and t.not_carried == []


def test_only_what_required_names_is_required():
    """The parity rule: a segment is required only when `required` names it unconditionally. RE never reports a missing
    variable directory, so every variable directory is [optional] (and [multiple])."""
    lines = translate("cae-sweep").template.splitlines()
    required = [ln.split(" ")[0] for ln in lines if "[optional]" not in ln]
    assert [r.rsplit("}", 1)[-1] or r.split("/")[-2] for r in required] == [
        "/_campaign_manifest.json", "/_directory_schema.json", "/baseline/", "/_dp_manifest.json",
        "/input_deck.inp", "/solve.log", "/attempt_status.json", "/_campaign_manifest.json", "/baseline/",
        "/attempt_status.json", "/attempt_status.json"]
    assert all("[optional] [multiple]" in ln for ln in lines if ln.split(" ")[0].endswith("}/"))


def test_a_profile_with_no_conformance_part_is_not_published():
    t = translate("generic-relevance")
    assert not t.publishable and t.template == ""


HEAD = """profile_id: tiny
version: 1.0.0
status: proposed
applies_to: any
roles: [component]
relevance: {primary: [component]}
rules: []
"""
CLAIM = "basis: convention\n    confidence: high\n    evidence: test"


def _profile(tmp_path, body: str) -> Path:
    p = tmp_path / "tiny.yaml"
    p.write_text(HEAD + body.replace("CLAIM", CLAIM))
    return p


def test_values_tokens_conditional_alternatives_and_regexes_outside_the_subset(tmp_path):
    body = """path_grammar:
  - id: PG-run
    pattern: "run-{r}"
    tokens: {r: {regex: "[0-9]+"}}
    CLAIM
  - id: PG-part
    pattern: "run-{r}/part={k}"
    tokens: {r: {regex: "[0-9]+"}, k: {values: [b, aa]}}
    CLAIM
allowed_only:
  - id: AO-root
    under: "."
    dirs: [PG-run]
    CLAIM
  - id: AO-run
    under: [PG-run]
    dirs: [PG-part]
    files: [notes.txt, done.flag]
    CLAIM
required:
  - id: RQ-done
    of: PG-run
    path: done.flag
    when_absent: "part=*"
    CLAIM
"""
    t = translate(str(_profile(tmp_path, body)))
    assert t.template.splitlines() == [
        "run-{r:[0-9]+}/ [optional] [multiple]",
        "run-{r:[0-9]+}/done.flag [optional]",
        "run-{r:[0-9]+}/notes.txt [optional]",
        "run-{r:[0-9]+}/part={k:aa|b}/ [optional] [multiple]",
    ]
    assert [(n["gap"], n["item"]) for n in t.not_carried] == [(1, "RQ-done"), (6, "{r}")]

    # A name that cannot be written: Egeria accepts the folder that allows it and does not look inside.
    odd = """  - id: PG-odd
    pattern: "run-{r}/odd{x}"
    tokens: {r: {regex: "[0-9]+"}, x: {regex: "[0-9]++"}}
    CLAIM
allowed_only:
"""
    t = translate(str(_profile(tmp_path, body.replace("allowed_only:\n", odd).replace("[PG-part]", "[PG-part, PG-odd]"))))
    assert t.template.splitlines() == ["run-{r:[0-9]+}/ [optional] [multiple]"] and t.not_judged == ["run-{r}"]
    assert (9, "PG-odd (x)") in [(n["gap"], n["item"]) for n in t.not_carried]


def test_the_command_line_writes_the_template(capsys):
    assert main(["cae-sweep"]) == 0
    out, err = capsys.readouterr()
    assert out == translate("cae-sweep").template and "Not carried" in err
