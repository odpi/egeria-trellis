"""Start: a new file system's first overview (the project owner's word, 2026-12-10: one labelled combined press).

A file system whose Scouting survey Egeria would lead and that has no root folder in Egeria yet cannot be surveyed
(native_survey_run.FS_NEEDS_ROOT_ASSET). Its Start card says so in the button itself: "Attach to Egeria, then get a quick
overview", and carries `attach_first` so the one press attaches the root folder, then runs the overview. Where Resource
Explorer leads, where the root folder is already in Egeria, or for a Lab file system, the card is as before.

Registry only: nothing contacts Egeria.
"""
from __future__ import annotations

import pytest

from resource_explorer import start_summary as ss
from resource_explorer.registry import FileSystemEntity, ProjectRegistry

COMBINED = "Attach to Egeria, then get a quick overview"


@pytest.fixture
def reg(tmp_path):
    r = ProjectRegistry(db_path=str(tmp_path / "start-fs.db"))
    r.register_filesystem(FileSystemEntity(slug="fresh", display_name="Fresh", local_mount_point="/tmp/fresh"))
    return r


def _reach(reg, outcome, slug="fresh"):
    reg.record_reachability_check(slug, probed_at="2026-12-10T10:00:00+00:00", outcome=outcome)


def _button(reg, slug="fresh"):
    return ss.card(reg, "filesystem", slug)["button"]


def test_never_checked_and_no_root_folder_is_the_combined_press(reg):
    b = _button(reg)
    assert b["state"] == ss.OVERVIEW and b["words"] == COMBINED and b["attach_first"] is True
    assert b["run"] == "filesystem_scouting_survey" and b["enabled"] is True


@pytest.mark.parametrize("outcome", ["expected_reachable", "egeria_verified", "reachable", "egeria_connection_broken", "unknown"])
def test_where_egeria_would_lead_the_press_attaches_first(reg, outcome):
    _reach(reg, outcome)
    assert _button(reg)["attach_first"] is True


@pytest.mark.parametrize("outcome", ["re_only", "mounts_unknown", "egeria_cannot_read", "nobody_can_read"])
def test_where_resource_explorer_leads_or_nobody_can_read_the_overview_is_as_before(reg, outcome):
    _reach(reg, outcome)
    b = _button(reg)
    assert b["words"] == "Get a quick overview" and "attach_first" not in b


def test_a_root_folder_already_in_egeria_is_the_overview_alone(reg):
    reg.set_filesystem_egeria_guid("fresh", "guid-root")
    _reach(reg, "expected_reachable")
    b = _button(reg)
    assert b["words"] == "Get a quick overview" and "attach_first" not in b


def test_a_lab_file_system_is_never_attached_and_its_card_says_so(reg):
    reg.register_filesystem(FileSystemEntity(slug="lab", display_name="Lab", local_mount_point="/tmp/lab", lab_no_egeria=True))
    b = _button(reg, "lab")
    assert b["words"] == "Get a quick overview" and "attach_first" not in b and b["lab"] is True


def test_a_surveyed_file_system_is_unchanged(reg):
    with reg._conn() as conn:
        conn.execute("UPDATE file_systems SET file_count = 3, data_file_count = 0, last_surveyed_at = ? WHERE slug = ?",
                     ("2026-12-05T10:00:00", "fresh"))
    b = _button(reg)
    assert b["state"] != ss.OVERVIEW and "attach_first" not in b


def test_a_reach_that_cannot_be_read_falls_back_to_the_overview_alone(reg, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("registry down")

    monkeypatch.setattr(ss, "needs_root_attach", boom)
    b = _button(reg)
    assert b["words"] == "Get a quick overview" and "attach_first" not in b


def test_the_rule_matches_the_survey_refusal(reg):
    """Where the card offers the overview alone, the Folder Survey's own check does not refuse for want of a root
    asset; where it offers the combined press, it would."""
    from resource_explorer import file_reach
    from resource_explorer import native_survey_run as nsr

    fs = reg.get_filesystem("fresh")
    for outcome in ("expected_reachable", "re_only", "mounts_unknown"):
        _reach(reg, outcome)
        refused = nsr._no_asset_words(fs) == nsr.FS_NEEDS_ROOT_ASSET and not nsr.folder_survey_re_led_words(
            file_reach.fork_for(reg, fs))
        assert ss.needs_root_attach(reg, fs) is refused, outcome
