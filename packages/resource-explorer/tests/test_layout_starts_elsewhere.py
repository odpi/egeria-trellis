"""A layout checked from a folder where it does not start: said, with the folders below where it does, and never scored.

Public trees only (trellis-layout's conformance suite: names only) and made-up ones; the registry is a temp SQLite file;
nothing contacts Egeria and no file of any tree is opened.
"""
from __future__ import annotations

import json

import pytest

from resource_explorer import layout_compare as C
from resource_explorer import layout_conformance_host as host
from resource_explorer import layout_drift as D
from resource_explorer import layout_units as U
from tests.test_l3_layout_drift import (  # noqa: F401 -- registry and work_dir are fixtures
    BIDS,
    SLUG,
    S,
    _ann,
    _run,
    registry,
    work_dir,
)
from tests.test_layout_units import CLEAN, FAULTY

CAE = ("cae-sweep",)
CRATE = ["ro-crate-metadata.json", "baseline/part.step"] + [
    f"speed={n}_flow=1.5/{f}" for n in (1, 2) for f in ("kpis.json", "input_deck.inp", "solve.log")]


def _under(folder, paths):
    return [f"{folder}/{p}" for p in paths]


STORE = _under("store/press", CLEAN) + _under("store/mixer", FAULTY)


def _block(paths, chosen=CAE):
    r = _run(paths, chosen=chosen)
    (b,) = json.loads(r["value"]["Profiles"])
    return r, b


def _keep(reg, run, paths, chosen=CAE):
    D.keep(reg, SLUG, run, [_ann(_run(paths, chosen=chosen))])


def _scored(paths, chosen=CAE):
    r, b = _block(paths, chosen)
    assert r["state"] == "measured" and b["state"] == "checked" and "score" in b
    return b


# ── the step ─────────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_store_of_sweeps_names_where_they_start_and_has_no_score(work_dir):  # noqa: F811
    r, b = _block(STORE)
    assert b["state"] == "not_here" and b["starts_at"] == ["store/mixer", "store/press"] and b["starts_more"] == 0
    assert r["state"] == "not_established" and r["reason"] == S.NOT_HERE_WORDS
    assert r["summary"].startswith("not measured · cae-sweep") and S.NOT_HERE_WORDS in r["summary"]
    assert not {"score", "headline", "checked", "conformant", "findings_total", "rules"} & set(b)
    assert "Findings" not in r["value"] and r["value"]["Profiles Checked"] == 0
    assert "conformant" not in json.dumps(r) and "%" not in json.dumps(r)
    assert "store" not in r["summary"], "folder names are in the block, where the host withholds secret-looking ones"
    assert list(work_dir.iterdir()) == []


def test_the_same_sweep_from_its_own_folder_is_scored_with_the_recognizers_findings(tmp_path):
    from trellis_layout.recognizer import conformance
    from trellis_layout.recognizer.layout_profile import SHIPPED_DIR, load_profile
    from trellis_layout.recognizer.recognize import Recognizer

    listing, out = tmp_path / "own.tsv", tmp_path / "own"
    listing.write_text("".join(f"{p}\t10\n" for p in sorted(FAULTY)), encoding="utf-8")
    Recognizer(load_profile("cae-sweep", SHIPPED_DIR)).run(listing, out)
    own = conformance.summarize(out)
    b = _scored(FAULTY)
    kept = json.loads(_run(FAULTY, chosen=CAE)["value"][S.KEPT_VALUE_KEY])["cae-sweep"]["findings"]
    assert b["score"] == own["score"] and b["headline"] == conformance.headline(own)
    assert {f["finding_id"] for f in kept if f["grain"] == "conformance"} == {f["finding_id"] for f in own["findings"]}


def test_a_right_campaign_beside_a_stray_folder_is_scored():
    assert 0 < _scored([*CLEAN, "stray/notes.bin"])["score"] < 1


def test_a_folder_whose_only_campaign_is_misnamed_is_scored():
    name = CLEAN[0].split("/")[0]
    b = _scored([p.replace(name, "campaign=WRONG", 1) for p in CLEAN])
    assert b["conformant"] == 0 and b["by_kind_status"]["naming"]["misnamed"] == 1


def test_a_unit_with_nothing_right_in_it_is_not_named_as_a_start():
    tree = ["x/y/foo/_campaign_manifest.json", "x/y/foo/notes.txt"]
    assert _scored([p.removeprefix("x/y/foo/") for p in tree])["conformant"] == 0
    _, b = _block(tree)
    assert b["state"] == "not_here" and b["starts_at"] == [] and b["starts_more"] == 0
    assert b["units_below"] == 1 and b["unit_directly_below"] is False


def test_the_folder_that_holds_a_misnamed_campaign_is_still_a_start():
    name = CLEAN[0].split("/")[0]
    _, b = _block(_under("store/press", [p.replace(name, "campaign=WRONG", 1) for p in CLEAN]))
    assert b["starts_at"] == ["store/press"] and b["unit_directly_below"] is False


def test_a_unit_directly_below_says_the_folder_may_be_the_right_one():
    name = CLEAN[0].split("/")[0]
    _, b = _block([p.replace(name, "tablet_run1", 1) for p in CLEAN])
    assert b["state"] == "not_here" and b["units_below"] == 1 and b["unit_directly_below"] is True


def test_a_store_with_nothing_the_layout_describes_says_nothing_was_found():
    _, b = _block(["photos/a.bin", "music/b.bin"])
    assert b["state"] == "not_here" and b["starts_at"] == [] and b["units_below"] == 0 and b["names_units"] is True


def test_files_only_at_the_top_are_scored():
    assert _scored(["a.bin", "b.bin"])["conformant"] == 0, "no folder was left unjudged, so nothing says it starts below"


def test_a_crate_sweep_is_named_itself_not_the_folder_that_holds_it():
    assert _block(_under("crate", CRATE))[1]["starts_at"] == ["crate"]
    assert _block(_under("store/crate", CRATE))[1]["starts_at"] == ["store/crate"]


def test_a_layout_with_a_required_top_file_checked_one_level_too_high():
    _, b = _block(_under("study", BIDS), ("bids-dataset",))
    assert b["state"] == "not_here" and "score" not in b
    assert b["names_units"] is False and b["starts_at"] == [], "this profile recognises no units, so no folder is claimed"
    _scored(BIDS, ("bids-dataset",))


def test_at_most_the_cap_is_named_and_the_rest_counted(monkeypatch):
    monkeypatch.setattr(S, "START_CAP", 2)
    paths = [p for n in range(5) for p in _under(f"store/area{n}", CLEAN)]
    _, b = _block(paths)
    assert b["starts_at"] == ["store/area0", "store/area1"] and b["starts_more"] == 3 and b["starts_not_tried"] == 0
    monkeypatch.setattr(S, "START_TRIES", 3)
    _, b = _block(paths)
    assert len(b["starts_at"]) + b["starts_more"] == 3 and b["starts_not_tried"] == 2


def test_beside_a_profile_that_could_be_judged_the_result_is_measured():
    r = _run(STORE + ["dataset_description.json"], chosen=("bids-dataset", "cae-sweep"))
    by = {b["profile_id"]: b for b in json.loads(r["value"]["Profiles"])}
    assert by["bids-dataset"]["state"] == "checked" and by["cae-sweep"]["state"] == "not_here"
    assert r["state"] == "measured" and r["value"]["Profiles Checked"] == 1
    assert r["value"]["Findings"] == by["bids-dataset"]["findings_total"]


def test_beside_a_profile_that_only_recognises_the_result_is_not_measured():
    r = _run(STORE, chosen=("cae-sweep", "code-repo"))
    assert r["state"] == "not_established" and "not measured · cae-sweep" in r["summary"] and "recognised only" in r["summary"]


def test_a_secret_looking_folder_is_withheld():
    blocks = [{"profile_id": "p", "starts_at": ["store/press", "store/id_rsa/x"]}]
    assert host.withhold_secret_names(blocks)[0]["starts_at"] == ["store/press", host.WITHHELD_FOLDER]


# ── what reads the result ────────────────────────────────────────────────────────────────────────────────────────

def test_the_states_name_is_one_name():
    assert S.NOT_HERE == D.NOT_HERE == C.RE_NOT_HERE


def test_drift_claims_nothing_new_or_resolved_either_way(registry):  # noqa: F811
    _keep(registry, "r1", STORE)
    _keep(registry, "r2", FAULTY)
    (p,) = D.compare(registry, SLUG)["profiles"]
    assert p["state"] == "earlier_not_here" and p["words"] == D.WORDS["earlier_not_here"] and "counts" not in p
    _keep(registry, "r3", STORE)
    (p,) = D.compare(registry, SLUG)["profiles"]
    assert p["state"] == "not_here" and p["words"] == D.WORDS["not_here"] and "counts" not in p and "resolved" not in p


def test_its_units_are_still_listed(registry):  # noqa: F811
    _keep(registry, "r1", STORE)
    (p,) = U.units_of(registry, SLUG)["profiles"]
    assert p["state"] == "recognised" and p["counts"][0]["count"] == 2


def test_the_comparison_says_the_own_check_did_not_apply(registry):  # noqa: F811
    _keep(registry, "r1", STORE)
    findings, basis = C.re_check_of(registry.layout_findings_runs(SLUG), "cae-sweep")
    assert findings == [] and basis == {"state": "not_here", "run_id": "r1", "words": C.RE_NOT_HERE_WORDS}


@pytest.mark.parametrize("last,warned", [(STORE, True), (FAULTY, False)])
def test_only_the_newest_check_warns_before_publishing(registry, last, warned):  # noqa: F811
    _keep(registry, "r1", FAULTY if warned else STORE)
    _keep(registry, "r2", last)
    assert D.not_here(registry, SLUG) == ({"cae-sweep"} if warned else set())


def test_with_no_check_kept_nothing_warns(registry):  # noqa: F811
    assert D.not_here(registry, SLUG) == set()
