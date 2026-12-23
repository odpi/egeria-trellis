"""Results go to Egeria unless held back (project owner, 2026-12-23): what the next Publish sends for a row nobody chose for."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from resource_explorer import publish_table as pt
from resource_explorer.registry import ProjectRegistry
from resource_explorer.surveyors.analysis_catalog_reader import _load
from tests.test_files_survey_report_publish import _register, _tree, _walk


@pytest.fixture
def registry(tmp_path):
    return ProjectRegistry(db_path=str(tmp_path / "default.db"))


@pytest.fixture
def walked(registry, tmp_path):
    """A walked folder whose reach was checked, so the reach sentence names its path."""
    fs = _register(registry, _tree(tmp_path))
    _walk(registry, fs)
    registry.record_reachability_check(filesystem_slug=fs.slug, resource_type="filesystem", probed_at="2026-12-23T10:00:00",
                                       probed_from="here", outcome="reachable")
    return registry, str(tmp_path / "tree")


def _by(registry):
    return {(r["analysis_id"], r["measure"]): r for r in pt.build_rows(registry, "filesystem", "tree", ask=False)["rows"]}


def test_a_row_nobody_chose_for_goes_and_a_kept_one_does_not(walked):
    registry, _ = walked
    before = _by(registry)
    row = before["filesystem_inventory", "files"]
    assert row["choice"] is None and row["default"] == {"choice": pt.PUBLISH, "why": ""} and row["goes"] is True
    pt.save_choice(registry, "filesystem", "tree", analysis_id="filesystem_inventory", measure="files", choice=pt.KEEP, author="erin")
    after = _by(registry)
    assert after["filesystem_inventory", "files"]["goes"] is False
    assert sum(r["goes"] for r in after.values()) == sum(r["goes"] for r in before.values()) - 1


def test_the_rows_sent_are_the_rows_that_say_so(walked):
    registry, _ = walked
    going = {k for k, r in _by(registry).items() if r["goes"]}
    sent = pt.annotations_for(registry, "tree", "filesystem")
    assert going and {(r["analysis_id"], r["measure"]) for r in sent["rows"]} == going and not sent["not_built"]


def test_no_folder_path_is_in_anything_sent(walked):
    registry, root = walked
    reach = _by(registry)["resource_reachability", "reach"]
    assert root in reach["value_words"], "the page still names the folder"
    sent = pt.annotations_for(registry, "tree", "filesystem")
    assert "resource_reachability" in {r["analysis_id"] for r in sent["rows"]}
    for a in sent["annotations"]:
        assert root not in repr(a), a.summary


def test_only_the_dates_from_the_data_and_installed_packages_start_as_kept():
    kept = {(e.id, m.name) for kind in ("database", "filesystem") for e in _load()[kind] if e.declaration
            for m in e.declaration.measures if pt.default_choice(e, m.name)[0] == pt.KEEP and not e.provided_by}
    assert kept == {("coverage_signals", "coverage_start"), ("coverage_signals", "coverage_end")} == set(pt.HELD_BACK)
    package = SimpleNamespace(id="x", provided_by={"step": "x", "package": "trellis-step-x"})
    assert pt.default_choice(package, "m") == (pt.KEEP, pt.HELD_PACKAGE_WORDS)


def test_a_held_back_row_goes_once_someone_chooses_it(walked, monkeypatch):
    registry, _ = walked
    monkeypatch.setattr(pt, "HELD_BACK", {("filesystem_inventory", "files"): "why"})
    row = _by(registry)["filesystem_inventory", "files"]
    assert row["goes"] is False and row["default"] == {"choice": pt.KEEP, "why": "why"}
    assert pt.save_choice(registry, "filesystem", "tree", analysis_id="filesystem_inventory", measure="files",
                          choice=pt.PUBLISH, author="erin")["goes"] is True


def test_a_published_report_waits_only_for_the_rows_it_does_not_hold(walked):
    registry, _ = walked
    going = {r["locator"] for r in pt.chosen_rows(registry, "filesystem", "tree", ask=False)}
    assert set(pt.pending_for_report(registry, "tree", "report-1")) == going
    assert pt.pending_for_report(registry, "tree", "") == []
    pt.record_proofs(registry, "tree", [{"analysis_id": "filesystem_inventory", "measure": "files", "guid": "a-1"}],
                     report_guid="report-1", entity_type="filesystem")
    assert set(pt.pending_for_report(registry, "tree", "report-1")) == going - {pt.locator("filesystem_inventory", "files")}
