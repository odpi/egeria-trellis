"""Start counts a survey Egeria ran (W3 re-walk, 2026-12-10).

On a file system Egeria can read, the one press attached the root and Egeria's Folder Survey finished: the workbench said
"<n> files ... surveyed by Egeria's Folder Survey", while Start said "not surveyed yet" and offered the same press again.
Start read only the file system's own row, which only Resource Explorer's walk moves; the Egeria read-back
(native_survey_run.refresh_run) stores the report and never touches that row. Start now reads the same report the
workbench reads (folder_survey_view.newest_egeria_report and the Files line's counts), so the two agree, says who
surveyed, and shows Egeria's survey as running while it runs.

The Egeria half is a scripted port through the real submit and refresh_run (as test_files2_reach_fork_folder_survey);
the registry, the fork, the read-back and the card run for real. Names are SYNTHETIC.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from resource_explorer import native_survey_run as nsr
from resource_explorer import start_summary as ss
from resource_explorer.registry import FileSystemEntity, ProjectRegistry

ASSET = "bbbbbbbb-0000-0000-0000-000000000001"
SLUG = "trial_counts"
REPORT_AT = "2026-10-20T11:00:00+00:00"
#: Java Date.toString(), as an Egeria report's times can come back (a live read, 2026-12-10).
JAVA_AT = "Tue Oct 20 11:00:00 GMT 2026"


@pytest.fixture
def registry(tmp_path):
    reg = ProjectRegistry(db_path=str(tmp_path / "start-counts.db"))
    root = tmp_path / SLUG
    root.mkdir()
    reg.register_filesystem(FileSystemEntity(slug=SLUG, display_name="Trial counts", local_mount_point=str(root),
                                             canonical_mount_point="/deployments/trial", egeria_asset_guid=ASSET))
    # Egeria leads: the stored probe says it can read the path.
    reg.record_reachability_check(SLUG, probed_at="2026-10-20T10:00:00+00:00", outcome="egeria_verified",
                                  error_detail=json.dumps({"path": "/deployments/trial"}))
    return reg


class _Port:
    """A scriptable Egeria for the native-survey port."""

    def __init__(self, at=REPORT_AT):
        self.at = at
        self.status = ("REQUESTED", "")
        self.reports, self.originators, self.annotations = {}, {}, {}

    def asset_exists(self, guid):
        return True

    def initiate(self, qn, target_name, target_guid, request_parameters=None):
        return "ea-folder-1"

    def read_action(self, guid):
        return nsr.ActionRead(status=self.status[0], message=self.status[1])

    def report_guid_for_action(self, guid):
        return self.reports.get(guid)

    def read_report(self, report_guid):
        return nsr.ReportRead(guid=report_guid, at=self.at, originator_guid=self.originators.get(report_guid, ""),
                              annotations=list(self.annotations.get(report_guid, [])))


def _ann(n, name, **detail):
    return {"guid": f"ann-{n}", "annotation_type": name, "analysis_step": "Profiling Associated Resources",
            "summary": name, "explanation": "", "confidence": 0, "detail": detail}


def _submit(registry, port):
    nsr.submit_native_survey(registry, port, "filesystem", SLUG, nsr.FOLDER_SURVEY_QN,
                             technology_type="File System Directory", submitted_by="trial-user")


def _refresh(registry, port):
    run = registry.list_native_survey_runs("filesystem", SLUG, nsr.FOLDER_SURVEY_QN)[0]
    return nsr.refresh_run(registry, port, run, entity_type="filesystem", slug=SLUG)


def _complete(registry, port, files="42"):
    port.status = ("COMPLETED", "done")
    port.reports["ea-folder-1"] = "report-1"
    port.originators["report-1"] = "ea-folder-1"
    port.annotations["report-1"] = [
        _ann(1, "Capture File Counts", resource_properties={
            "Number of files": files, "Total file size": "6.02E7", "Number of subdirectories (folders)": "9",
            "Number of inaccessible files": "0", "Last file modification time": "2026-10-19"}),
        _ann(2, "Profile File Types", value_count={"CSV Data File": 7, "Markdown": 3}),
    ]
    assert _refresh(registry, port)["state"] == nsr.COMPLETE


def _numbers(card):
    return {n["label"]: n for n in card["numbers"]}


def test_a_finished_egeria_survey_is_counted_with_its_time_and_says_who_surveyed(registry):
    port = _Port()
    _submit(registry, port)
    _complete(registry, port)
    assert registry.get_filesystem(SLUG).last_surveyed_at in (None, ""), "the row is untouched: Start reads the report"
    card = ss.card(registry, "filesystem", SLUG)
    assert card["surveyed_at"] == REPORT_AT and card["surveyed_by"] == "egeria"
    assert card["status"][0] == {"words": "surveyed by Egeria's Folder Survey", "at": REPORT_AT}
    n = _numbers(card)
    assert n["files"]["state"] == ss.COUNTED and n["files"]["value"] == 42
    assert n["data files"]["state"] == ss.NOT_COUNTED_YET and n["data files"]["value"] is None
    assert n["data files"]["words"] == "not counted by Egeria's survey", "absence is not 0"
    assert card["button"]["state"] != ss.OVERVIEW, "the first press is not offered again"
    assert not card["in_flight"]
    # The workbench's Files line reads the same report: one source for the count.
    from resource_explorer.surveyors.filesystem.survey_definition_adapter import (
        _egeria_led_inventory,
    )
    assert _egeria_led_inventory(registry, SLUG)["file_count"] == 42
    # The list row has the same time.
    row = next(c for c in ss.cards(registry)["cards"] if c["slug"] == SLUG)
    assert row["surveyed_at"] == REPORT_AT


def test_a_running_egeria_survey_is_in_progress_on_start_and_the_press_is_not_offered_twice(registry):
    port = _Port()
    _submit(registry, port)
    port.status = ("IN_PROGRESS", "")
    assert _refresh(registry, port)["state"] in nsr.IN_FLIGHT_STATES
    card = ss.card(registry, "filesystem", SLUG)
    assert card["in_flight"] is True and card["in_flight_words"] == "Egeria is surveying this folder"
    assert card["button"]["enabled"] is False
    assert card["surveyed_at"] is None and _numbers(card)["files"]["state"] == ss.NOT_SURVEYED


def test_a_failed_egeria_survey_is_not_counted_and_not_running(registry):
    port = _Port()
    _submit(registry, port)
    port.status = ("FAILED", "the folder could not be opened")
    _refresh(registry, port)
    card = ss.card(registry, "filesystem", SLUG)
    assert card["in_flight"] is False
    assert card["surveyed_at"] is None and card["status"][0]["words"] == "not surveyed yet"
    assert _numbers(card)["files"]["state"] == ss.NOT_SURVEYED


def test_a_newer_walk_of_resource_explorers_own_wins_and_keeps_its_words(registry):
    port = _Port()
    _submit(registry, port)
    _complete(registry, port)
    registry.add_filesystem_survey(SLUG, "2026-10-21T09:00:00+00:00", {"total_files": 1, "total_data_files": 1})
    card = ss.card(registry, "filesystem", SLUG)
    assert card["surveyed_by"] == "re" and card["status"][0]["words"] == "surveyed"
    n = _numbers(card)
    assert n["files"]["value"] == 1 and n["data files"]["value"] == 1


def test_one_file_is_one_file(registry):
    registry.add_filesystem_survey(SLUG, "2026-10-21T09:00:00+00:00", {"total_files": 1, "total_data_files": 1})
    n = _numbers(ss.card(registry, "filesystem", SLUG))
    assert (n["files"]["label_one"], n["data files"]["label_one"]) == ("file", "data file")


def test_an_egeria_survey_that_cannot_be_read_is_said_and_the_card_still_draws(registry, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("store down")

    monkeypatch.setattr(ss, "egeria_folder_survey", boom)
    card = ss.card(registry, "filesystem", SLUG)
    assert any(x["words"] == "Egeria's Folder Survey could not be read" for x in card["needs_you"])
    assert card["needs_attention"] is True


def test_the_refusal_names_no_place_and_old_stored_words_are_brought_up_to_date():
    assert "(the press above)" not in nsr.FS_NEEDS_ROOT_ASSET
    assert ss._failure_words({"detail": {"error": nsr.FS_NEEDS_ROOT_ASSET_BEFORE}}) == nsr.FS_NEEDS_ROOT_ASSET
    assert ss._failure_words({"summary": "something else"}) == "something else"


def test_a_report_time_in_javas_date_form_is_read_and_counted(registry):
    port = _Port(at=JAVA_AT)
    _submit(registry, port)
    _complete(registry, port)
    card = ss.card(registry, "filesystem", SLUG)
    assert card["surveyed_by"] == "egeria" and _numbers(card)["files"]["value"] == 42
    assert ss.parse_time(JAVA_AT) == ss.parse_time(REPORT_AT)
    # A later RE walk still wins over it: the Java form compares as a time, not as text.
    registry.add_filesystem_survey(SLUG, "2026-10-21T09:00:00+00:00", {"total_files": 1, "total_data_files": 1})
    assert ss.card(registry, "filesystem", SLUG)["surveyed_by"] == "re"


@pytest.mark.parametrize("text", ["Tue Oct 20 11:00:00 PST 2026", "Tue Oct 20 2026", "not_reported", ""])
def test_a_java_date_in_another_zone_or_junk_is_not_a_date(text):
    assert ss.parse_time(text) is None


def test_the_list_reads_only_the_surveys_time_never_its_annotations(registry, monkeypatch):
    """Start's list runs on every load for every file system: it takes the time from the light read and leaves the
    report's annotations to the card (review of #1221)."""
    from resource_explorer.surveyors.filesystem import survey_definition_adapter as fs_adapter

    port = _Port()
    _submit(registry, port)
    _complete(registry, port)

    def loaded(*a, **k):
        raise AssertionError("the list loaded a report")

    monkeypatch.setattr(registry, "query_native_survey_annotations", loaded)
    monkeypatch.setattr(fs_adapter, "_egeria_led_inventory", loaded)
    row = next(c for c in ss.cards(registry)["cards"] if c["slug"] == SLUG)
    assert row["surveyed_at"] == REPORT_AT


#: The day after the match, so the survey is not stale and the button is decided by the match.
NEXT_DAY = datetime(2026, 10, 22, tzinfo=UTC)


def _matched(registry, at):
    registry.record_step_run(SLUG, "file_data_class_match", at, entity_type="filesystem",
                             metrics={"ran_at": at, "matches": []})


def test_a_match_after_a_java_form_egeria_report_is_not_older_and_offers_no_match(registry):
    # W2b H-6: Egeria's report time can come back in Java's date form; compared as text, "2026-..." sorted before
    # "Tue ...", so the card said "not matched since the last survey" and kept offering Match after a newer match.
    port = _Port(at=JAVA_AT)                          # the report: 2026-10-20 11:00 GMT
    _submit(registry, port)
    _complete(registry, port)
    _matched(registry, "2026-10-21T09:00:00")         # matched after it
    card = ss.card(registry, "filesystem", SLUG, now=NEXT_DAY)
    assert card["surveyed_by"] == "egeria"
    assert _numbers(card)["kinds of data found"]["state"] != ss.MATCH_OLDER
    assert card["button"]["state"] != ss.MATCH


def test_a_match_before_a_java_form_egeria_report_is_older(registry):
    port = _Port(at=JAVA_AT)
    _submit(registry, port)
    _complete(registry, port)
    _matched(registry, "2026-10-19T09:00:00")         # matched before the report
    card = ss.card(registry, "filesystem", SLUG, now=NEXT_DAY)
    assert _numbers(card)["kinds of data found"]["state"] == ss.MATCH_OLDER
    assert card["button"]["state"] == ss.MATCH
