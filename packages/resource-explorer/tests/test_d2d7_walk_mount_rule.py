"""D2/D7: what a network mount can fake is not shown or published as measured, by whichever way it would get there.

The steps say "not measured on an SMB mount" for what they derive. Here: the walk's own owner and mode counts follow the
same rule, on the card and in the survey report; and a result an older step stored says to run the step again. SYNTHETIC
mounts and registries only."""
from __future__ import annotations

import copy
import json

import pytest

from resource_explorer import walk_mount as wm
from resource_explorer.registry import FileSystemEntity, ProjectRegistry
from resource_explorer.surveyors.filesystem import walk_derived
from resource_explorer.surveyors.filesystem.walk_extensions import (
    CAPTURE_FILE_OWNERSHIP,
    PROFILE_FILE_MODES,
    extension_specs,
)
from tests.library_step_install import install_steps  # noqa: F401 - the fixture

RUN = "2026-12-01T10:00:00"
SMB = {"fstype": "smbfs", "family": "SMB", "kind": "network"}
NFS = {"fstype": "nfs", "family": "NFS", "kind": "network"}
AFP = {"fstype": "afpfs", "family": "AFP", "kind": "network"}
LOCAL = {"fstype": "apfs", "family": "", "kind": "local"}
RCLONE = {"fstype": "fuse.rclone", "family": "", "kind": "unknown"}
BOTH = {CAPTURE_FILE_OWNERSHIP, PROFILE_FILE_MODES}


@pytest.fixture
def reg(tmp_path):
    reg = ProjectRegistry(db_path=str(tmp_path / "rule.db"))
    reg.register_filesystem(FileSystemEntity(slug="share", display_name="Share", local_mount_point=str(tmp_path)))
    return reg


def _sd(mount=None) -> dict:
    return {"surveyed_at": RUN, "walk_limits": {"capped": False, **({"mount": mount} if mount else {})},
            "walk_extensions": {"run_id": RUN, "led_by": "re", "modes": {"0755": 40}, "owners": {
                "distinct_owners": 1, "distinct_groups": 1, "world_readable_files": 40}}}


def _specs(sd, mount=None) -> dict:
    return {s["annotation_type_name"]: s for s in extension_specs(sd, mount)}


def _card(reg, sd) -> dict:
    from resource_explorer.folder_survey_view import extensions_view

    reg.add_filesystem_survey("share", RUN, copy.deepcopy(sd))
    return extensions_view(reg, "share")


# ── the walk's own counts ──

@pytest.mark.parametrize("mount,family", [(SMB, "SMB"), (NFS, "NFS")])
def test_on_smb_or_nfs_the_walks_owners_and_modes_are_neither_published_nor_shown(reg, mount, family):
    sd = _sd(mount)
    assert not BOTH & set(_specs(sd))
    v = _card(reg, sd)
    assert v["owners"] is None and v["modes"] is None and v["ownership"]["measured"] is False
    assert v["ownership"]["words"].startswith(f"not measured on an {family} mount: owners and modes on an {family} mount are ")


@pytest.mark.parametrize("mount,words", [
    (None, "mount type not recorded; on a network mount these may be faked"),
    (RCLONE, "mount type not known (fuse.rclone); on a network mount these may be faked"),
    (AFP, "read on an AFP mount: these may not be the files' own")])
def test_where_the_mount_is_not_recorded_or_not_known_the_counts_stay_with_the_caveat(reg, mount, words):
    sd = _sd(mount)
    specs = _specs(sd)
    assert BOTH <= set(specs) and all(words in specs[name]["explanation"] for name in BOTH)
    v = _card(reg, sd)
    assert v["owners"]["world_readable_files"] == 40 and v["modes"] == {"0755": 40}
    assert v["ownership"] == {"measured": True, "words": words}


def test_on_a_local_disk_they_are_as_they_were(reg):
    sd = _sd(LOCAL)
    specs = _specs(sd)
    assert BOTH <= set(specs) and not any("mount" in specs[name]["explanation"] for name in BOTH)
    v = _card(reg, sd)
    assert v["owners"]["distinct_owners"] == 1 and v["ownership"] == {"measured": True, "words": ""}


def test_a_walk_that_recorded_no_mount_takes_the_stored_one_then_the_declared_one(reg):
    with reg._conn() as conn:
        conn.execute("UPDATE file_systems SET mount_kind = 'smb' WHERE slug = 'share'")
    declared = wm.ownership(wm.of_walk(_sd(), reg, "share"))
    assert declared["measured"] is False and "as declared at registration, not detected" in declared["words"]
    reg.update_filesystem_fields("share", {"mount_fstype": "nfs", "mount_server": "fileserver", "mount_share": "/srv/share",
                                           "mount_seen_at": "2026-11-30T00:00:00"})
    stored = wm.ownership(wm.of_walk(_sd(), reg, "share"))
    assert stored["measured"] is False and "NFS" in stored["words"] and "as recorded 2026-11-30, not on this walk" in stored["words"]
    assert "fileserver" not in stored["words"] and "/srv" not in stored["words"]
    assert wm.ownership(wm.of_walk(_sd(LOCAL), reg, "share")) == {"measured": True, "words": ""}, "the walk's own record wins"


def test_a_mount_that_cannot_be_read_is_not_recorded_never_local(reg, monkeypatch, caplog):
    monkeypatch.setattr("trellis_analytics_re.ods.OdsReader.filesystem_mount", lambda *a: 1 / 0)
    assert wm.ownership(wm.of_walk(_sd(), reg, "share"))["words"].startswith("mount type not recorded")
    assert "could not be read" in caplog.text


def test_a_source_that_reports_no_owner_has_nothing_to_say(reg):
    sd = _sd(SMB)
    sd["walk_extensions"].update(owners=None, modes=None)
    assert _card(reg, sd)["ownership"] is None


def test_the_survey_report_is_built_with_the_file_systems_mount(reg, monkeypatch):
    """The publish passes what the file system's row says, so an older walk of a share that is now known follows it too."""
    from resource_explorer.surveyors.filesystem import egeria_filesystem_surveyor as efs

    reg.update_filesystem_fields("share", {"mount_fstype": "smbfs", "mount_seen_at": "2026-11-30T00:00:00"})
    seen = {}

    class Stop(Exception):
        pass

    def specs(sd, mount=None):
        seen["mount"] = mount
        raise Stop

    monkeypatch.setattr("resource_explorer.surveyors.filesystem.walk_extensions.extension_specs", specs)
    surveyor = efs.EgeriaFileSystemSurveyor.__new__(efs.EgeriaFileSystemSurveyor)
    monkeypatch.setattr(surveyor, "connect", lambda: None, raising=False)
    fs = reg.get_filesystem("share")
    fs.egeria_asset_guid = "guid-1"
    with pytest.raises(Stop):
        surveyor._publish_step_annotations(fs, {**_sd(), "total_files": 40, "total_data_files": 0}, reg)
    assert (seen["mount"]["kind"], seen["mount"]["family"], seen["mount"]["source"]) == ("network", "SMB", "file_system")


def test_the_words_are_the_steps_own(install_steps):  # noqa: F811
    install_steps("fs_activity", "fs_permissions")
    import fs_activity.step as activity
    import fs_permissions.step as permissions

    assert wm.FAKED_WHY == permissions.FAKED_WHY == activity.FAKED_WHY and wm.MAYBE_FAKED == permissions.MAYBE_FAKED
    for m in (SMB, NFS, AFP, LOCAL, RCLONE, {**wm.NOT_RECORDED}):
        for source in ("walk", "file_system", "registration"):
            m = {**m, "source": source, "seen_at": "2026-11-30T00:00:00"}
            faked = permissions._not_measured_here(m, wm.WHAT)
            ours = wm.ownership(m)
            if faked:
                assert not ours["measured"] and ours["words"] == faked[0] + permissions._as_of(m)
            else:
                assert ours["measured"] and ours["words"] == permissions._mount_caveat(m).removeprefix("; ")


# ── results stored before the steps read the mount ──

OLD = [("fs_permissions", "fs_permissions", "0.1.1", "0.2.0"), ("fs_permissions", "world_readable_sensitive", "0.1.1", "0.2.0"),
       ("fs_activity", "fs_access_activity", "0.2.1", "0.3.0")]
old = pytest.mark.parametrize("step,measure,before,since", OLD, ids=[o[1] for o in OLD])


def _store(reg, step, measure, version, *, run=RUN, state="measured", reason=""):
    from resource_explorer.surveyors.survey_step_host import measure_step_key

    reg.record_step_annotations("filesystem", "share", measure_step_key(step, measure), run=run, measured_at=run,
                                producer_version=version, annotations=[{
        "scope": "share", "annotation_type": "ResourceMeasureAnnotation", "summary": "1 owner, 0 world-readable",
        "resourceProperties": {"asOf": RUN, "World Readable Files": 0, "World Readable Secret Named Files": 3},
        "additionalProperties": {"resultState": state, "resultStateReason": reason}}])


def _on_card(reg, step, measure) -> dict:
    found = next(s for s in walk_derived.derived_view(reg, "share")["steps"] if s["step"] == step)
    return next(r for r in found["results"] if r["measure"] == measure)


@old
def test_an_older_result_says_to_run_the_step_again_and_is_not_published(reg, step, measure, before, since):
    _store(reg, step, measure, before)
    shown = _on_card(reg, step, measure)
    assert (shown["state"], shown["summary"], shown["values"]) == ("not_established", wm.RUN_AGAIN, {"asOf": RUN})
    assert "saved by an earlier version of this step, which did not check what kind of mount the walk read" in shown["reason"]
    assert before not in shown["reason"]
    out = walk_derived.report_annotations(reg, "share", RUN)
    assert out["sent"] == [] and [r["why"].split(":")[0] for r in out["not_sent"] if r["measure"] == measure] == [wm.RUN_AGAIN]
    assert "1 owner" not in json.dumps(out["not_sent"])


@old
def test_a_result_of_this_version_is_shown_and_sent_as_it_was_stored(reg, step, measure, before, since):
    _store(reg, step, measure, before, run="2026-11-30T10:00:00")
    _store(reg, step, measure, since)
    assert _on_card(reg, step, measure)["summary"] == "1 owner, 0 world-readable"
    assert [r["measure"] for r in walk_derived.report_annotations(reg, "share", RUN)["sent"]] == [measure]


@old
def test_every_other_reader_gets_the_same_answer(reg, step, measure, before, since):
    from resource_explorer.surveyors.annotation_readers import measurement_rows
    from resource_explorer.surveyors.survey_step_host import measure_step_key

    _store(reg, step, measure, before)
    key = measure_step_key(step, measure)
    [row] = measurement_rows(reg, "filesystem", "share", key, "ResourceMeasureAnnotation")
    assert (row["state"], row["properties"]) == ("not_established", {"asOf": RUN})
    assert reg.query_step_annotations("filesystem", "share", key, state="measured") == (RUN, [])


@old
def test_readers_that_count_say_run_it_again_never_that_nothing_was_found(reg, step, measure, before, since):
    from resource_explorer import publish_table
    from resource_explorer.surveyors.annotation_readers import headline_reader
    from resource_explorer.surveyors.survey_step_host import measure_step_key

    _store(reg, step, measure, before)
    said = [headline_reader("filesystem", measure_step_key(step, measure), "ResourceMeasureAnnotation")(reg, "share")["label"]]
    rows = [r for r in publish_table.build_rows(reg, "filesystem", "share")["rows"] if r.get("measure") == measure]
    assert rows
    for r in rows:
        assert r["value"] is None and r["absence"] == "not_measured"
        said.append(r["absence_words"])
    for words in said:
        assert "to check the mount" in words and "nothing" not in words.lower(), words


def test_an_older_count_offers_no_request_for_action(reg):
    from resource_explorer import fs_findings

    _store(reg, "fs_permissions", "world_readable_sensitive", "0.1.1")
    assert fs_findings.offer_for(reg, "share", "fs_permissions", "world_readable_sensitive") is None
    with pytest.raises(fs_findings.FindingRefused) as refused:              # a page opened before the change presses it
        fs_findings.reread(reg, "share", "fs_permissions", "world_readable_sensitive", RUN)
    assert refused.value.status == 409 and refused.value.words.endswith("run the step again to check the mount")
    _store(reg, "fs_permissions", "world_readable_sensitive", "0.2.0", run="2026-12-02T10:00:00")
    assert fs_findings.offer_for(reg, "share", "fs_permissions", "world_readable_sensitive")["count"] == 3


def test_an_older_not_measured_keeps_its_own_words_and_a_version_that_cannot_be_read_is_older(reg):
    _store(reg, "fs_permissions", "fs_permissions", "0.1.1", state="not_established", reason="S3 objects carry no POSIX permissions")
    assert _on_card(reg, "fs_permissions", "fs_permissions")["reason"] == "S3 objects carry no POSIX permissions"
    for version in ("", "next"):
        _store(reg, "fs_permissions", "fs_permissions", version, run=f"2026-12-0{3 + len(version)}T10:00:00")
        assert _on_card(reg, "fs_permissions", "fs_permissions")["summary"] == wm.RUN_AGAIN


def test_a_result_that_does_not_depend_on_the_mount_is_left_alone(reg):
    _store(reg, "fs_activity", "fs_activity", "0.2.1")          # modified times are the files' own on every mount
    assert _on_card(reg, "fs_activity", "fs_activity")["state"] == "measured"


def test_the_installed_steps_are_at_or_past_the_version_that_reads_the_mount(install_steps):  # noqa: F811
    install_steps("fs_activity", "fs_permissions")
    import fs_activity
    import fs_permissions

    installed = {"fs_activity": fs_activity.__version__, "fs_permissions": fs_permissions.__version__}
    for step, first in wm.CHECKED_FROM.values():
        assert wm._version(installed[step]) >= first
