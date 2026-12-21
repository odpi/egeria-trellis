"""The units a layout check recognised (campaigns, design points) are kept beside the findings kept for drift, and listed.

Public cae-sweep trees (trellis-layout's conformance suite: names only) and synthetic ones; the registry is a temp SQLite
file; nothing contacts Egeria and no file of any tree is opened.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from resource_explorer import layout_drift as D
from resource_explorer import layout_profile_choice as lpc
from resource_explorer import layout_units as U
from tests.test_l3_layout_drift import (  # noqa: F401 -- three are fixtures
    BIDS,
    SLUG,
    STEP,
    OlderHostOds,
    S,
    _ann,
    _no_egeria,
    _run,
    _walk,
    attached,
    registry,
    work_dir,
)

SUITE = Path(__file__).resolve().parents[2] / "trellis-layout" / "conformance-suite"
WALK = "2026-12-01T10:00:00"


def _tree(name):
    return [line.split("\t")[0] for line in (SUITE / name / "tree.paths.tsv").read_text(encoding="utf-8").splitlines() if line]


CLEAN, FAULTY = _tree("cae-sweep-clean"), _tree("cae-sweep-faulty")


def _recognised(paths, profile_id, tmp_path):
    """The recognizer's own component findings, run without the step."""
    from trellis_layout.recognizer.layout_profile import SHIPPED_DIR, load_profile
    from trellis_layout.recognizer.recognize import Recognizer

    listing, out = tmp_path / "own.tsv", tmp_path / "own-out"
    listing.write_text("".join(f"{p}\t10\n" for p in sorted(paths)), encoding="utf-8")
    Recognizer(load_profile(profile_id, SHIPPED_DIR)).run(listing, out)
    found = [json.loads(x) for x in (out / "findings.jsonl").read_text(encoding="utf-8").splitlines()]
    return [f for f in found if f["grain"] == "component"]


def _kept(paths, chosen=("cae-sweep",)):
    return json.loads(_run(paths, chosen=chosen)["value"][S.KEPT_VALUE_KEY])


def _choose(reg, *ids):
    lpc.save(reg, SLUG, list(ids), author="d")


def _keep(reg, run, result):
    D.keep(reg, SLUG, run, [_ann(result)])


# ── the step ─────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("paths", [CLEAN, FAULTY], ids=["clean", "faulty"])
def test_the_kept_units_are_the_recognizers_own_component_findings(paths, tmp_path):
    own = _recognised(paths, "cae-sweep", tmp_path)
    units = _kept(paths)["cae-sweep"]["units"]
    assert units == [{k: f[k] for k in S.KEPT_UNIT_KEYS if k in f} for f in own]
    (campaign,) = [u for u in units if not u.get("part_of")]
    assert campaign["kind"] == "simulation-campaign" and campaign["tokens"], "the top-level unit, with its values"
    points = [u for u in units if u["kind"] == "design-point"]
    assert points and all(u["part_of"] == campaign["path"] and {"p", "c", "f"} <= set(u["tokens"]) for u in points)


def test_a_profile_that_only_recognises_keeps_its_units(tmp_path):
    paths = ["pkg/pyproject.toml", "pkg/src/pkg/__init__.py", "pkg/src/pkg/a.py"]
    own = _recognised(paths, "code-repo", tmp_path)
    assert own and _kept(paths, ("code-repo",))["code-repo"]["units"] == [
        {k: f[k] for k in S.KEPT_UNIT_KEYS if k in f} for f in own]


def test_the_same_walk_twice_gives_the_same_units():
    assert json.dumps(_kept(FAULTY), sort_keys=True) == json.dumps(_kept(list(reversed(FAULTY))), sort_keys=True)


def test_past_the_cap_none_are_kept_and_the_findings_still_are(registry, monkeypatch):
    monkeypatch.setattr(S, "MAX_KEPT_UNITS", 2)
    r = _run(FAULTY, chosen=("cae-sweep",))
    rec = json.loads(r["value"][S.KEPT_VALUE_KEY])["cae-sweep"]
    assert rec["units"] is None and rec["units_too_many"] > 2 and rec["findings"]
    _choose(registry, "cae-sweep")
    _keep(registry, "r1", r)
    (p,) = U.units_of(registry, SLUG)["profiles"]
    assert p["state"] == "too_many" and p["count"] == rec["units_too_many"] and f"{p['count']:,} were recognised" in p["words"]


def test_an_older_host_is_handed_no_units():
    r = _run([], ods=OlderHostOds(CLEAN, chosen=("cae-sweep", "code-repo")))
    assert r["state"] == "measured" and S.KEPT_VALUE_KEY not in r["value"]
    assert "design-point" not in json.dumps(r) and "_kept" not in json.dumps(r)


# ── drift is not changed by them ─────────────────────────────────────────────────────────────────────────────────

def test_drift_reads_the_same_with_and_without_the_units(registry, monkeypatch):
    both = ("cae-sweep", "code-repo")

    def drift():
        for run, paths in (("r1", CLEAN), ("r2", CLEAN + FAULTY)):
            _keep(registry, run, _run(paths, chosen=both))
        return json.dumps(D.compare(registry, SLUG), sort_keys=True)

    with_units = drift()
    rows = {r["profile_id"]: r for r in registry.layout_findings_runs(SLUG)[0]["rows"]}
    assert rows["cae-sweep"]["record"]["units"] and "units" in rows["code-repo"]["record"]
    findings = rows["cae-sweep"]["record"]["findings"]
    monkeypatch.setattr(S, "kept_units", lambda out: {})
    assert drift() == with_units
    assert registry.layout_findings_runs(SLUG)[0]["rows"][0]["record"]["findings"] == findings
    assert json.loads(with_units)["profiles"][0]["counts"]["new"], "there is something to compare"


# ── the list, and each absence in its own words ──────────────────────────────────────────────────────────────────

def test_each_absence_has_its_own_words(registry):
    said = {}

    def look(state, words):
        got = U.units_of(registry, SLUG)
        assert got["state"] == state and words in got["words"] and got["profiles"] == []
        said[state] = got["words"]

    look("no_profile", "no layout profile is chosen")
    _choose(registry, "cae-sweep")
    look("no_walk", "detail every file first")
    _walk(registry, CLEAN, WALK)
    look("not_run", "has not been run yet")
    _keep(registry, "r1", _run(CLEAN, chosen=("cae-sweep",), files=S.MAX_ROWS + 1))
    look("measured_nothing", "more than the")

    def profile(run, result):
        _keep(registry, run, result)
        got = U.units_of(registry, SLUG)
        (p,) = got["profiles"]
        assert got["state"] == "kept" and p["units"] == []
        said[p["state"]] = p["words"]
        return p

    assert profile("r2", _run(["notes.txt"], chosen=("cae-sweep",)))["state"] == "none"
    old = _run(CLEAN, chosen=("cae-sweep",))
    kept = json.loads(old["value"][S.KEPT_VALUE_KEY])
    kept["cae-sweep"].pop("units")                                      # what a step from before this kept
    old["value"][S.KEPT_VALUE_KEY] = json.dumps(kept)
    p = profile("r3", old)
    assert p["state"] == "before_units" and p["count"] is None, "never a zero"
    assert len(set(said.values())) == len(said) == 6


def test_a_recognise_only_run_from_before_units_were_kept_says_so(registry):
    _choose(registry, "code-repo")
    old = _run(BIDS, chosen=("code-repo",))
    old["value"].pop(S.KEPT_VALUE_KEY)
    _keep(registry, "r1", old)
    assert U.units_of(registry, SLUG)["profiles"][0]["state"] == "before_units"


def test_the_list_says_the_walk_the_version_and_what_was_found(registry):
    _choose(registry, "cae-sweep")
    _keep(registry, "r1", _run(CLEAN + FAULTY, chosen=("cae-sweep",)))
    got = U.units_of(registry, SLUG)
    (p,) = got["profiles"]
    assert got["run"] == "r1" and p["walk_run"] == WALK and p["version"] and p["chosen"] is True
    assert p["words"] == f"2 campaigns, {p['count'] - 2} design points recognised" and p["count"] == len(p["units"])
    capped = U.units_of(registry, SLUG, limit=3)["profiles"][0]
    assert len(capped["units"]) == 3 and capped["more"] == p["count"] - 3 and capped["words"] == p["words"]
    # A profile chosen since, and one no longer chosen.
    _choose(registry, "bids-dataset")
    old, new = U.units_of(registry, SLUG)["profiles"]
    assert old["chosen"] is False and old["count"] and new["state"] == "profile_not_run" and new["count"] is None


def test_one_unit_is_singular():
    assert U.count_words([{"kind": "a", "yields": "campaign"}, {"kind": "entry"}, {"kind": "entry"}])[1] == \
        "1 campaign, 2 entries recognised"


def test_a_unit_with_a_secret_looking_name_is_counted_and_not_shown(registry):
    _choose(registry, "cae-sweep")
    result = _run(CLEAN, chosen=("cae-sweep",))
    kept = json.loads(result["value"][S.KEPT_VALUE_KEY])
    kept["cae-sweep"]["units"] = [
        {"path": "my-password-1", "kind": "simulation-campaign", "yields": "campaign", "tokens": {"cid": "my-password-1"}},
        {"path": "my-password-1/dp=1", "kind": "design-point", "part_of": "my-password-1", "tokens": {"n": "1"}}]
    result["value"][S.KEPT_VALUE_KEY] = json.dumps(kept)
    _keep(registry, "r1", result)
    (p,) = U.units_of(registry, SLUG)["profiles"]
    assert p["count"] == 2 and "my-password" not in json.dumps(p)
    assert all(u["path"] == "(a unit with a secret-looking name)" and "tokens" not in u for u in p["units"])


def test_through_the_host_the_units_are_kept_never_stored_and_the_route_lists_them(registry, attached, monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from resource_explorer.web.app import app
    from resource_explorer.workflows.analysis import run_filesystem_analysis
    from tests.zone_fakes import open_access

    monkeypatch.setenv("RE_LAYOUT_WORK_DIR", str(tmp_path / "work"))
    _no_egeria(monkeypatch)
    _choose(registry, "cae-sweep", "code-repo")
    _walk(registry, CLEAN, WALK)
    assert run_filesystem_analysis(SLUG, STEP, registry=registry).status == "ok"
    _, rows = registry.query_step_annotations("filesystem", SLUG, STEP)
    assert rows and "design-point" not in json.dumps(rows, default=str), "not in the stored result, which is what can be published"

    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **k: setattr(self, "__dict__", registry.__dict__) or None)
    open_access(monkeypatch, caller_if_none="units-tester")
    client = TestClient(app)
    out = client.get(f"/api/filesystems/{SLUG}/layout-units").json()
    cae, code = out["profiles"]
    assert (cae["profile_id"], cae["state"], cae["walk_run"]) == ("cae-sweep", "recognised", WALK)
    assert cae["words"].startswith("1 campaign, ") and code["profile_id"] == "code-repo" and code["state"] in ("none", "recognised")
    assert client.get(f"/api/filesystems/{SLUG}/layout-units?limit=1").json()["profiles"][0]["more"] == cae["count"] - 1
    assert client.get(f"/api/filesystems/{SLUG}/layout-units?limit=-1").status_code == 422
    assert client.get("/api/filesystems/no-such-fs/layout-units").status_code == 404


def test_units_that_could_not_be_read_do_not_lose_the_result(tmp_path):
    assert S.kept_units(tmp_path)["units"] is None and S.kept_units(tmp_path)["units_unreadable"]
