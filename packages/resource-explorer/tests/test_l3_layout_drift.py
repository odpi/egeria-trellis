"""RE layout L3: drift between two layout conformance checks of one file system.

The step hands each checked profile's slimmed findings to the host under a private value key; the host keeps them in
`layout_findings_runs` (the newest two runs per file system) and takes the key out of the stored result; the route compares
the two newest runs with pyegeria.layout's own drift.diff. Every case where they are not compared has its own words.

Synthetic trees only; the registry is a temp SQLite file; nothing contacts Egeria and no file of any tree is opened.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

_STEP_SRC = (Path(__file__).resolve().parents[2] / "trellis-analytics" / "examples" / "steps" / "fs_layout_conformance" / "src")
if str(_STEP_SRC) not in sys.path:
    sys.path.insert(0, str(_STEP_SRC))

from fs_layout_conformance import step as S

from resource_explorer import layout_drift as D
from resource_explorer import layout_profile_choice as lpc
from resource_explorer.registry import (
    LAYOUT_FINDINGS_KEEP_RUNS,
    FileSystemEntity,
    ProjectRegistry,
)

SLUG = "lab"
STEP = "fs_layout_conformance"
BIDS = ["dataset_description.json", "README", "participants.tsv"] + [f"sub-0{s}/anat/sub-0{s}_T1w.nii.gz" for s in (1, 2, 3)]


@pytest.fixture
def registry(tmp_path):
    r = ProjectRegistry(db_path=str(tmp_path / "l3.db"))
    r.register_filesystem(FileSystemEntity(slug=SLUG, display_name="Lab", local_mount_point=str(tmp_path / "mnt")))
    return r


@pytest.fixture(autouse=True)
def work_dir(tmp_path, monkeypatch):
    d = tmp_path / "work"
    d.mkdir()
    monkeypatch.setenv(S.WORK_DIR_ENV, str(d))
    return d


# ── the step: what it hands the host ─────────────────────────────────────────────────────────────────────────────

class FakeOds:
    #: A host that keeps the findings and strips them (SurveyStepHost.run's reader answers this read True).
    def keeps_layout_findings(self):
        return True

    def __init__(self, paths, chosen=("bids-dataset",), files=None):
        self.rows = [{"file_path": p, "size_bytes": 10} for p in paths]
        self.events = [{"id": i, "locator": p, "kind": S.CHOICE_KIND, "choice": "chosen", "action": "set"}
                       for i, p in enumerate(chosen, 1)]
        self.files = len(self.rows) if files is None else files

    def resource_scope_events(self, resource_type, slug):
        return list(self.events)

    def filesystem_walk_runs(self, slug, limit=2):
        return [{"run_id": "2026-12-01T10:00:00", "files": self.files, "capped": 0}]

    def filesystem_walk_files(self, slug, run_id):
        return list(self.rows)


def _run(paths, chosen=("bids-dataset",), files=None, ods=None):
    (r,) = S.run(SimpleNamespace(slug=SLUG, ods=ods or FakeOds(paths, chosen, files)))
    return r


class OlderHostOds(FakeOds):
    """A host from before L3: no `keeps_layout_findings` read at all."""
    keeps_layout_findings = None

    def __getattribute__(self, name):
        if name == "keeps_layout_findings":
            raise AttributeError(name)
        return object.__getattribute__(self, name)


@pytest.mark.parametrize("answer", ["older host", False, "yes", 1, "raises"])
def test_a_host_that_does_not_say_it_keeps_them_is_never_handed_the_findings(answer):
    """Version skew (review of #1218): a host whose store does not strip the key would store the paths in the result and
    pass them on. Only an answer of exactly True hands them over."""
    if answer == "older host":
        ods = OlderHostOds(BIDS + ["stray.txt"])
        assert not hasattr(ods, "keeps_layout_findings")
    else:
        ods = FakeOds(BIDS + ["stray.txt"])

        def read():
            if answer == "raises":
                raise RuntimeError("cannot say")
            return answer

        ods.keeps_layout_findings = read
    r = _run([], ods=ods)
    assert r["state"] == "measured" and S.KEPT_VALUE_KEY not in r["value"]
    assert "_kept" not in json.dumps(r), "nothing of them anywhere in the result"


def test_the_reader_says_it_keeps_them_only_where_it_was_opened_to(tmp_path):
    from resource_explorer.surveyors.survey_step_host import step_reader

    url = f"sqlite:///{tmp_path / 'r.db'}"
    ProjectRegistry(db_path=str(tmp_path / "r.db"))
    with step_reader(url) as ods:
        assert ods.keeps_layout_findings() is False, "the default, and the set-step and every other reader"
    with step_reader(url, keeps_layout_findings=True) as ods:
        assert ods.keeps_layout_findings() is True


def test_a_checked_profile_hands_over_its_slimmed_findings_and_configuration():
    r = _run(BIDS + ["stray.txt"])
    kept = json.loads(r["value"][S.KEPT_VALUE_KEY])
    rec = kept["bids-dataset"]
    assert rec["profile"]["profile_id"] == "bids-dataset" and rec["configuration"], "what drift.diff checks first"
    assert rec["findings"] and all(set(f) <= set(S.KEPT_KEYS) and f["finding_id"] for f in rec["findings"])
    assert any(f["path"] == "stray.txt" for f in rec["findings"])
    blocks = json.loads(r["value"]["Profiles"])
    assert "_kept" not in blocks[0], "never inside the stored per-profile block"


def test_more_findings_than_are_kept_keeps_none_and_says_how_many(monkeypatch):
    monkeypatch.setattr(S, "MAX_KEPT_FINDINGS", 1)
    rec = json.loads(_run(BIDS + ["a.txt", "b.txt"])["value"][S.KEPT_VALUE_KEY])["bids-dataset"]
    assert rec["findings"] is None and rec["too_many"] > 1


def test_a_profile_that_only_recognises_hands_over_its_units_and_no_findings():
    r = _run(BIDS, chosen=("code-repo",))
    assert set(json.loads(r["value"][S.KEPT_VALUE_KEY])["code-repo"]) == {"units"}


def test_the_value_key_the_host_takes_out_is_the_steps():
    assert D.KEPT_VALUE_KEY == S.KEPT_VALUE_KEY and D._kept_cap() == S.MAX_KEPT_FINDINGS


# ── keep: into the registry, out of the result ───────────────────────────────────────────────────────────────────

def _ann(result):
    from trellis_analytics.envelope import Envelope, ResultState
    from trellis_analytics.step import StepAnnotation

    props = {k: v if isinstance(v, str) else json.dumps(v) for k, v in (result.get("value") or {}).items()}
    return StepAnnotation(annotation_type="ResourceProfileAnnotation", analysis_step=STEP, scope=SLUG,
                          summary=result.get("summary", ""), resource_properties=props,
                          envelope=Envelope(result_state=ResultState(result["state"]), result_state_reason=result.get("reason", ""),
                                            producing_run="r", measured_at="t", producer_version="0", scope=SLUG))


def _keep(registry, run, result):
    a = _ann(result)
    D.keep(registry, SLUG, run, [a])
    assert D.KEPT_VALUE_KEY not in a.resource_properties, "taken out of the result"
    return a


def test_the_table_is_created_idempotently(tmp_path):
    ProjectRegistry(db_path=str(tmp_path / "x.db"))
    r = ProjectRegistry(db_path=str(tmp_path / "x.db"))
    assert r.layout_findings_runs(SLUG) == []


def test_only_the_newest_two_runs_are_kept_and_a_rerun_of_one_replaces_it(registry):
    assert LAYOUT_FINDINGS_KEEP_RUNS == 2
    for run in ("2026-12-01T10:00:00", "2026-12-02T10:00:00", "2026-12-03T10:00:00"):
        _keep(registry, run, _run(BIDS))
    assert [x["run_id"] for x in registry.layout_findings_runs(SLUG)] == ["2026-12-03T10:00:00", "2026-12-02T10:00:00"]
    _keep(registry, "2026-12-03T10:00:00", _run(BIDS + ["x.txt"]))
    runs = registry.layout_findings_runs(SLUG)
    assert len(runs) == 2 and len(runs[0]["rows"]) == 1


def test_every_chosen_profile_gets_a_row_with_its_state(registry):
    _keep(registry, "2026-12-01T10:00:00", _run(BIDS, chosen=("bids-dataset", "code-repo", "no-such-profile")))
    rows = {r["profile_id"]: r for r in registry.layout_findings_runs(SLUG)[0]["rows"]}
    assert rows["bids-dataset"]["state"] == "checked" and rows["bids-dataset"]["findings_count"] is not None
    assert rows["code-repo"]["state"] == "recognised_only"
    assert rows["no-such-profile"]["state"] == "unreadable" and rows["no-such-profile"]["reason"]


def test_a_run_that_measured_nothing_gets_one_row_with_its_reason(registry):
    _keep(registry, "2026-12-01T10:00:00", _run(BIDS, files=S.MAX_ROWS + 1))
    (row,) = registry.layout_findings_runs(SLUG)[0]["rows"]
    assert row["profile_id"] == "" and "files, more than the" in row["reason"]


# ── compare: every absence in its own words ──────────────────────────────────────────────────────────────────────

def _one(registry):
    out = D.compare(registry, SLUG)
    assert out["retention"] == D.WORDS["retention"]
    return out


def test_no_kept_check_says_so(registry):
    out = _one(registry)
    assert out["state"] == "no_runs" and out["words"] == D.WORDS["no_runs"] and out["profiles"] == []


def test_the_first_check_has_nothing_to_compare_yet(registry):
    _keep(registry, "2026-12-01T10:00:00", _run(BIDS))
    (p,) = _one(registry)["profiles"]
    assert p["state"] == "first" and p["words"] == "first check, nothing to compare yet"


def test_the_same_tree_twice_is_no_change(registry):
    _keep(registry, "2026-12-01T10:00:00", _run(BIDS + ["stray.txt"]))
    _keep(registry, "2026-12-02T10:00:00", _run(BIDS + ["stray.txt"]))
    (p,) = _one(registry)["profiles"]
    assert p["state"] == "compared" and p["words"] == "no change since the earlier check"
    assert p["counts"]["new"] == p["counts"]["resolved"] == 0 and p["counts"]["unchanged"] >= 1


def test_a_new_and_a_resolved_finding_are_counted_and_listed(registry):
    _keep(registry, "2026-12-01T10:00:00", _run(BIDS + ["old.txt"]))
    _keep(registry, "2026-12-02T10:00:00", _run(BIDS + ["new.txt"]))
    (p,) = _one(registry)["profiles"]
    assert p["state"] == "compared" and p["counts"]["new"] >= 1 and p["counts"]["resolved"] >= 1
    assert any(f["path"] == "new.txt" for f in p["new"]) and any(f["path"] == "old.txt" for f in p["resolved"])
    assert p["words"].startswith(f"{p['counts']['new']} new · {p['counts']['resolved']} resolved")


def test_the_lists_are_capped_and_the_rest_counted_and_secret_names_withheld(registry, monkeypatch):
    monkeypatch.setattr(D, "LIST_CAP", 2)
    _keep(registry, "2026-12-01T10:00:00", _run(BIDS))
    _keep(registry, "2026-12-02T10:00:00", _run(BIDS + [".env", "a.txt", "b.txt", "c.txt"]))
    (p,) = _one(registry)["profiles"]
    assert len(p["new"]) == 2 and p["new_more"] == p["counts"]["new"] - 2
    _keep(registry, "2026-12-03T10:00:00", _run(BIDS + [".env"]))
    (p,) = _one(registry)["profiles"]
    paths = [f["path"] for f in p["new"] + p["resolved"]]
    assert ".env" not in paths


def test_the_latest_check_measured_nothing(registry):
    _keep(registry, "2026-12-01T10:00:00", _run(BIDS))
    _keep(registry, "2026-12-02T10:00:00", _run(BIDS, files=S.MAX_ROWS + 1))
    out = _one(registry)
    assert out["state"] == "latest_measured_nothing" and out["words"].startswith("not compared: the latest check measured nothing (")
    assert "no change" not in out["words"]


def test_the_earlier_check_measured_nothing(registry):
    _keep(registry, "2026-12-01T10:00:00", _run(BIDS, files=S.MAX_ROWS + 1))
    _keep(registry, "2026-12-02T10:00:00", _run(BIDS))
    (p,) = _one(registry)["profiles"]
    assert p["state"] == "earlier_measured_nothing" and "files, more than the" in p["words"]


def test_a_profile_the_earlier_check_did_not_check(registry):
    _keep(registry, "2026-12-01T10:00:00", _run(BIDS, chosen=("code-repo",)))
    _keep(registry, "2026-12-02T10:00:00", _run(BIDS, chosen=("code-repo", "bids-dataset")))
    by = {p["profile_id"]: p for p in _one(registry)["profiles"]}
    assert by["bids-dataset"]["words"] == "not compared: the earlier check didn't check this profile"
    assert by["code-repo"]["words"] == "recognised only, no findings to compare"


def test_unreadable_now_and_unreadable_before(registry):
    _keep(registry, "2026-12-01T10:00:00", _run(BIDS, chosen=("bids-dataset", "gone")))
    _keep(registry, "2026-12-02T10:00:00", _run(BIDS, chosen=("bids-dataset", "gone")))
    by = {p["profile_id"]: p for p in _one(registry)["profiles"]}
    assert by["gone"]["state"] == "unreadable" and by["gone"]["words"].startswith("not compared: this check could not read this profile (")
    rows = registry.layout_findings_runs(SLUG)[1]["rows"]
    for r in rows:
        if r["profile_id"] == "bids-dataset":
            r.update(state="unreadable", reason="the rows could not be read")
    (p,) = [D.compare_row(r, rows) for r in registry.layout_findings_runs(SLUG)[0]["rows"] if r["profile_id"] == "bids-dataset"]
    assert p["state"] == "earlier_unreadable" and "the rows could not be read" in p["words"]


def test_too_many_findings_now_or_before(registry, monkeypatch):
    _keep(registry, "2026-12-01T10:00:00", _run(BIDS + ["a.txt"]))
    monkeypatch.setattr(S, "MAX_KEPT_FINDINGS", 0)
    _keep(registry, "2026-12-02T10:00:00", _run(BIDS + ["a.txt"]))
    (p,) = _one(registry)["profiles"]
    assert p["state"] == "too_many" and p["words"].startswith("not compared: this check found ")
    monkeypatch.setattr(S, "MAX_KEPT_FINDINGS", 100_000)
    _keep(registry, "2026-12-03T10:00:00", _run(BIDS + ["a.txt"]))
    (p,) = _one(registry)["profiles"]
    assert p["state"] == "earlier_too_many" and p["words"].startswith("not compared: the earlier check found ")


def test_findings_that_were_not_kept(registry):
    _keep(registry, "2026-12-01T10:00:00", _run(BIDS))
    _keep(registry, "2026-12-02T10:00:00", _run(BIDS))
    runs = registry.layout_findings_runs(SLUG)
    runs[1]["rows"][0]["record"]["findings"] = None
    p = D.compare_row(runs[0]["rows"][0], runs[1]["rows"])
    assert p["state"] == "not_kept" and p["words"] == "not compared: the earlier findings are no longer kept"


def test_a_changed_configuration_is_not_compared_and_says_what_changed(registry):
    _keep(registry, "2026-12-01T10:00:00", _run(BIDS))
    _keep(registry, "2026-12-02T10:00:00", _run(BIDS))
    runs = registry.layout_findings_runs(SLUG)
    old = runs[1]["rows"][0]
    old["record"]["configuration"] = dict(old["record"]["configuration"], config_sha256="0" * 64)
    p = D.compare_row(runs[0]["rows"][0], runs[1]["rows"])
    assert p["state"] == "configuration_changed" and p["words"].startswith("configuration changed, not compared: ")
    assert "no change" not in p["words"]


def test_a_new_major_version_is_not_compared(registry):
    _keep(registry, "2026-12-01T10:00:00", _run(BIDS))
    _keep(registry, "2026-12-02T10:00:00", _run(BIDS))
    runs = registry.layout_findings_runs(SLUG)
    new = runs[0]["rows"][0]
    new["record"]["profile"] = dict(new["record"]["profile"], version="9.0.0")
    p = D.compare_row(new, runs[1]["rows"])
    assert p["state"] == "major_version"
    assert p["words"] == f"not compared: the profile's major version changed ({runs[1]['rows'][0]['record']['profile']['version']} to 9.0.0)"


def test_no_absence_word_reads_as_no_change():
    for key, words in D.WORDS.items():
        assert words.strip(), key
        if key not in ("no_change", "changed", "retention", "first", "recognised_only"):
            assert words.startswith(("not compared", "configuration changed")), key


# ── the host and the route ───────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def attached(tmp_path, monkeypatch):
    from resource_explorer.surveyors import survey_step_host
    from tests.library_step_install import _entries

    for entry in reversed(_entries(tmp_path, (STEP,))):
        monkeypatch.syspath_prepend(entry)
    survey_step_host.refresh("filesystem")
    yield
    monkeypatch.undo()
    survey_step_host.refresh("filesystem")


def _walk(registry, paths, run):
    rows = [{"file_path": p, "folder_path": p.rpartition("/")[0], "folder_depth": p.count("/"), "size_bytes": 5,
             "modified_at": "2026-11-01T00:00:00", "accessed_at": "", "owner_name": "o", "group_name": "g",
             "mode_octal": "0644", "world_readable": 1, "content_hash": "", "hash_state": ""} for p in paths]
    registry.add_filesystem_walk_files(SLUG, run, rows)


def _no_egeria(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("an Egeria client was built")

    import pyegeria

    monkeypatch.setattr("resource_explorer.egeria_clients.egeria_client", boom)
    monkeypatch.setattr(pyegeria, "MetadataExpert", boom, raising=False)


def test_through_the_host_the_findings_are_kept_never_stored_and_the_route_compares(registry, attached, monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from resource_explorer.web.app import app
    from resource_explorer.workflows.analysis import run_filesystem_analysis
    from tests.zone_fakes import open_access

    monkeypatch.setenv("RE_LAYOUT_WORK_DIR", str(tmp_path / "work"))
    _no_egeria(monkeypatch)
    lpc.save(registry, SLUG, ["bids-dataset"], author="d")
    _walk(registry, BIDS + ["old.txt"], "2026-12-01T10:00:00")
    assert run_filesystem_analysis(SLUG, STEP, registry=registry).status == "ok"
    _walk(registry, BIDS + ["new.txt"], "2026-12-02T10:00:00")
    assert run_filesystem_analysis(SLUG, STEP, registry=registry).status == "ok"
    _, rows = registry.query_step_annotations("filesystem", SLUG, STEP)
    assert rows and all(D.KEPT_VALUE_KEY not in r["detail"]["resourceProperties"] for r in rows), "never stored with the result"
    assert len(registry.layout_findings_runs(SLUG)) == 2

    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **k: setattr(self, "__dict__", registry.__dict__) or None)
    open_access(monkeypatch, caller_if_none="l3-tester")
    client = TestClient(app)
    out = client.get(f"/api/filesystems/{SLUG}/layout-drift").json()
    (p,) = out["profiles"]
    assert p["state"] == "compared" and any(f["path"] == "new.txt" for f in p["new"]) and any(f["path"] == "old.txt" for f in p["resolved"])
    assert client.get("/api/filesystems/no-such-fs/layout-drift").status_code == 404


def test_a_store_that_fails_still_stores_the_result_without_the_findings(registry, attached, monkeypatch, tmp_path):
    from resource_explorer.workflows.analysis import run_filesystem_analysis

    monkeypatch.setenv("RE_LAYOUT_WORK_DIR", str(tmp_path / "work"))
    _no_egeria(monkeypatch)

    def broken(*a, **k):
        raise RuntimeError("disk full")

    monkeypatch.setattr(ProjectRegistry, "record_layout_findings_run", broken)
    lpc.save(registry, SLUG, ["bids-dataset"], author="d")
    _walk(registry, BIDS, "2026-12-01T10:00:00")
    assert run_filesystem_analysis(SLUG, STEP, registry=registry).status == "ok"
    _, rows = registry.query_step_annotations("filesystem", SLUG, STEP)
    assert rows and all(D.KEPT_VALUE_KEY not in r["detail"]["resourceProperties"] for r in rows)
    assert all(r["detail"]["resourceProperties"][D.NOT_KEPT_KEY] == "RuntimeError: disk full" for r in rows), "said, not only logged"
    assert D.compare(registry, SLUG)["state"] == "no_runs"
