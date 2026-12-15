"""S8g C1 and C3: the cost said before a stage survey starts, and how much a capped hash pass covers (SYNTHETIC data only).

The owner's gate walk (2026-12-14):
  * Assessment's line said "before it starts: not measured yet" and pressing it asked nothing, though its hash step
    carries caps ("reading at most 2.1 GB or 300 s"), shown only in the expanded step list;
  * on a 40 GB SMB share those caps covered about 5% of the bytes, and nothing said so.
Pinned here:
  * C1: with no measured history the stage line states its caps; a stage that opens files over a network mount, not
    measured there, asks once before it starts; a local one below the threshold does not;
  * C3: a hash pass says "full", or "capped: covers N% of bytes · hashed K of M files"; a capped zero is never a plain 0.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from resource_explorer import filesystem_stage_surveys as stage
from resource_explorer.surveyors.filesystem import walk_extensions as we


@pytest.fixture(autouse=True)
def _no_operator_overrides(monkeypatch):
    for name in (we.HASH_ENV, we.HEADS_ENV, we.HASH_BUDGET_BYTES_ENV, we.HASH_BUDGET_SECONDS_ENV, stage.ASK_ENV,
                 f"{stage.ASK_ENV}_FILESYSTEM"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def registry(tmp_path):
    from resource_explorer.registry import FileSystemEntity, ProjectRegistry

    reg = ProjectRegistry(db_path=str(tmp_path / "c1.db"))
    root = tmp_path / "tree"
    root.mkdir()
    (root / "a.csv").write_text("a,b\n1,2\n")
    reg.register_filesystem(FileSystemEntity(slug="disk", display_name="Disk", local_mount_point=str(root),
                                             canonical_mount_point="/x/tree", registered_at="2026-12-01T09:00:00",
                                             mount_fstype="apfs"))
    reg.register_filesystem(FileSystemEntity(slug="share", display_name="Share", local_mount_point=str(root),
                                             canonical_mount_point="/x/share", registered_at="2026-12-01T09:00:00",
                                             mount_fstype="smbfs", mount_server="fileserver", mount_share="/team"))
    reg.register_filesystem(FileSystemEntity(slug="told", display_name="Told", local_mount_point=str(root),
                                             canonical_mount_point="/x/told", registered_at="2026-12-01T09:00:00",
                                             mount_kind="nfs4"))
    return reg


def _re_leads():
    from resource_explorer import file_reach

    return SimpleNamespace(surveyor=file_reach.SURVEYOR_RE)


def _stage(plan, which):
    return next(s for s in plan["stages"] if s["stage"] == which)


# ── C1: the cost line ─────────────────────────────────────────────────────────────────────────────────────────────────

def test_with_no_history_assessment_says_its_caps_not_only_not_measured_yet(registry):
    a = _stage(stage.plan(registry, "disk", _re_leads(), files=10), "assessment")
    words = a["estimate"]["words"]
    assert words.startswith("reads at most 2.1 GB or 300 s of hashing"), words
    assert words.endswith(" · not measured yet")


def test_the_caps_follow_the_operators_budget(registry, monkeypatch):
    monkeypatch.setenv(we.HASH_BUDGET_BYTES_ENV, str(5 * 10 ** 9))
    monkeypatch.setenv(we.HASH_BUDGET_SECONDS_ENV, "900")
    a = _stage(stage.plan(registry, "disk", _re_leads(), files=10), "assessment")
    assert a["estimate"]["words"].startswith("reads at most 5.0 GB or 900 s of hashing"), a["estimate"]["words"]


def test_a_stage_that_opens_no_file_says_no_caps(registry):
    s = _stage(stage.plan(registry, "disk", _re_leads(), files=10), "scouting")
    assert s["estimate"]["words"] == "not measured yet"
    assert s["ask"] is False


def test_on_a_local_disk_below_the_threshold_it_does_not_ask(registry):
    a = _stage(stage.plan(registry, "disk", _re_leads(), files=10), "assessment")
    assert a["ask"] is False and "ask_why" not in a


def test_over_smb_a_stage_that_opens_files_asks_once_before_it_starts(registry):
    plan = stage.plan(registry, "share", _re_leads(), files=10)
    a = _stage(plan, "assessment")
    assert a["ask"] is True
    assert a["ask_why"] == "reads file contents over SMB; how long that takes here is not measured yet"
    assert _stage(plan, "scouting")["ask"] is False, "names, sizes and times only: no file is opened"


def test_a_mount_kind_the_owner_recorded_counts_as_network(registry):
    assert stage.on_network_mount(registry, "told") == "NFS"
    assert stage.on_network_mount(registry, "disk") == ""
    assert stage.on_network_mount(registry, "share") == "SMB"
    assert stage.on_network_mount(registry, "missing") == ""


def test_measured_over_smb_below_the_threshold_it_no_longer_asks(registry):
    for step in stage.steps_for("assessment", stage.RE_LEADS):
        if step.kind == "press":
            stage.record_press_cost(registry, "share", step.press, 30.0, {"total_files": 10}, content=step.content)
    a = _stage(stage.plan(registry, "share", _re_leads(), files=10), "assessment")
    assert a["estimate"]["words"].startswith("under a minute"), a["estimate"]["words"]
    assert "reads at most" not in a["estimate"]["words"], "measured: no caps in place of its time"
    assert a["ask"] is False and "ask_why" not in a, "the derived steps read stored rows, never the mount"


# ── C3: coverage words ────────────────────────────────────────────────────────────────────────────────────────────────

def _row(size: int, state: str) -> dict:
    return {"size_bytes": size, "hash_state": state}


def test_a_hash_pass_the_budget_stopped_says_capped_and_its_share_of_bytes():
    rows = [_row(1_000, we.HASHED)] + [_row(9_000, we.OVER_BUDGET)] * 2
    c = we.hash_coverage(rows, hash_limit=10_000)
    assert c["state"] == "capped" and c["percent_bytes"] == "5%"
    assert c["words"] == "capped: covers 5% of bytes · hashed 1 of 3 files"


def test_a_capped_zero_says_what_stopped_it_never_a_plain_zero():
    rows = [_row(5_000, we.OVER_BUDGET)] * 4
    c = we.hash_coverage(rows, hash_limit=10_000)
    assert c["words"] == "capped: covers 0% of bytes · hashed 0 of 4 files"


def test_a_small_share_is_under_1_percent_not_0():
    rows = [_row(10, we.HASHED), _row(100_000, we.OVER_BUDGET)]
    assert we.hash_coverage(rows, hash_limit=10)["percent_bytes"] == "under 1%"


def test_a_pass_the_budget_never_stopped_says_full():
    rows = [_row(100, we.HASHED), _row(50_000, we.OVER_LIMIT), _row(10, we.SECRET_NAME)]
    c = we.hash_coverage(rows, hash_limit=1_000)
    assert c["state"] == "full"
    assert c["words"] == "full: every file under the limit was hashed · covers under 1% of bytes"


def test_a_full_pass_says_how_many_files_could_not_be_read():
    rows = [_row(100, we.HASHED)] + [_row(100, we.UNREADABLE)] * 2
    c = we.hash_coverage(rows, hash_limit=1_000)
    assert c["state"] == "full"
    assert c["words"] == ("full: every file under the limit that could be read was hashed, 2 unreadable · covers 33% of bytes")


def test_every_place_that_shows_the_time_cap_says_it_is_hashing_time():
    from resource_explorer import filesystem_stage_surveys as fss
    from resource_explorer import hash_override as ho

    step = next(s for steps in fss.STEPS.values() for s in steps if s.kind == "press" and s.content == "hashes")
    assert fss._caps_words(step).endswith(f"{we.HASH_BUDGET_SECONDS_DEFAULT} s of hashing")
    work = we.ContentWork(hash=True, heads=False)
    assert "seconds of hashing)" in we.content_work_record(work, limit=1_000, budget=None)["words"]
    assert ho.ceiling()["words"].endswith("hours of hashing")


def test_hashing_off_has_no_coverage_line():
    assert we.hash_coverage([_row(5, we.HASHING_OFF)], hash_limit=0) is None


def test_a_real_capped_walk_carries_its_coverage_to_the_card(tmp_path, monkeypatch):
    from resource_explorer.registry import FileSystemEntity, ProjectRegistry
    from resource_explorer.surveyors.filesystem.local_filesystem_surveyor import (
        LocalFileSystemSurveyor,
    )

    monkeypatch.setenv(we.HASH_BUDGET_BYTES_ENV, "12")
    root = tmp_path / "tree"
    root.mkdir()
    for i in range(4):
        (root / f"f{i}.txt").write_text("0123456789")       # 10 bytes each: the first fits, the rest do not
    reg = ProjectRegistry(db_path=str(tmp_path / "walk.db"))
    reg.register_filesystem(FileSystemEntity(slug="walkme", display_name="Walk me", local_mount_point=str(root),
                                             canonical_mount_point="/x/tree", registered_at="2026-12-01T09:00:00"))
    sd = LocalFileSystemSurveyor(reg.get_filesystem("walkme"), reg).run(
        profile_contents=False, walk_extensions=True, content_work=we.ContentWork(hash=True))
    rows = sd["walk_files"]
    h = we.summaries(rows, hash_limit=we.HASH_MAX_BYTES_DEFAULT, budget=sd["walk_hash_budget"])["hashing"]
    assert h["coverage"]["words"] == "capped: covers 25% of bytes · hashed 1 of 4 files"
    assert sd["walk_hash_budget"]["words"] == "hashing stopped at 12 B: hashed 1 file, 3 not hashed"
    assert isinstance(sd["walk_limits"]["listing_seconds"], float)
    assert "listing_seconds" in json.dumps(sd["walk_limits"])
