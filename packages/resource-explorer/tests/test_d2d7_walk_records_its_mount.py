"""D2/D7: a walk records what kind of mount it read, and the library's steps read it (SYNTHETIC mount tables only).

On an SMB share the walk's access times and modes are the mount's, not the files': every file 0755, one owner, and
access times the client sets. The steps (fs_activity, fs_permissions) cannot see the mount themselves: they read stored
rows only. So the walk records the mount it read, in its own `walk_limits.mount` (type, family and kind; never a server,
share or path), and the library's `filesystem_mount` read takes the walk's record first. Pinned here:
  * a walk of an SMB mount records {fstype, family, kind} and names no server, share or path;
  * a walk of a local disk records it as local; no mount table records nothing (never guessed);
  * the library's copy of the network and local type tables is the same as Resource Explorer's;
  * the library read of a stored walk gives the walk's own record, and the host hands a step that read.
"""
from __future__ import annotations

import json

import pytest
from resource_explorer import mount_source as ms
from resource_explorer.registry import FileSystemEntity, ProjectRegistry

pytestmark = pytest.mark.usefixtures("signed_in_caller")


@pytest.fixture
def reg(tmp_path):
    return ProjectRegistry(db_path=str(tmp_path / "walk-mount.db"))


def _walk(reg, tmp_path, monkeypatch, table: str):
    from resource_explorer.surveyors.filesystem.local_filesystem_surveyor import (
        LocalFileSystemSurveyor,
    )

    root = tmp_path / "tree"
    root.mkdir()
    for name in ("a.txt", "b.csv"):
        (root / name).write_text("x")
    reg.register_filesystem(FileSystemEntity(slug="share", display_name="Share", local_mount_point=str(root)))
    monkeypatch.setattr(ms, "read_mounts", lambda: ms.parse_macos(table.format(root=root)) if table else None)
    return LocalFileSystemSurveyor(reg.get_filesystem("share"), reg).run(profile_contents=False)


def test_a_walk_of_an_smb_mount_records_its_type_and_family_and_no_server_share_or_path(reg, tmp_path, monkeypatch):
    sd = _walk(reg, tmp_path, monkeypatch, "//someone@fileserver._smb._tcp.local/Share_1 on {root} (smbfs, nodev)\n")
    assert sd["walk_limits"]["mount"] == {"fstype": "smbfs", "family": "SMB", "kind": "network"}
    text = json.dumps(sd["walk_limits"]["mount"])
    assert not any(n in text for n in ("fileserver", "Share_1", "someone", str(tmp_path)))


def test_a_walk_of_a_local_disk_records_local_and_no_mount_table_records_nothing(reg, tmp_path, monkeypatch):
    sd = _walk(reg, tmp_path, monkeypatch, "/dev/disk9s1 on {root} (apfs, local)\n")
    assert sd["walk_limits"]["mount"] == {"fstype": "apfs", "family": "", "kind": "local"}


def test_no_mount_table_records_nothing(reg, tmp_path, monkeypatch):
    sd = _walk(reg, tmp_path, monkeypatch, "")
    assert "mount" not in sd["walk_limits"]


def test_the_librarys_type_tables_are_resource_explorers():
    from trellis_analytics_re.ods import OdsReader

    assert OdsReader.MOUNT_NETWORK == ms.NETWORK
    assert OdsReader.MOUNT_LOCAL == ms.LOCAL
    assert OdsReader.MOUNT_MACFUSE == ms.MACFUSE


def test_the_library_read_of_a_stored_walk_takes_the_walks_own_record(reg, tmp_path, monkeypatch):
    from trellis_analytics_re.ods import OdsReader

    sd = _walk(reg, tmp_path, monkeypatch, "//someone@fileserver/Share_1 on {root} (smbfs, nodev)\n")
    run_id = sd.get("surveyed_at") or sd.get("run_id")
    sd.pop("walk_files", None)
    reg.add_filesystem_survey("share", run_id, sd)
    m = OdsReader(reg.database_url).filesystem_mount("share", run_id)
    assert (m["kind"], m["family"], m["source"]) == ("network", "SMB", "walk")


SSHFS_ON_MACOS = "someone@fileserver:/srv/data on {root} (macfuse, nodev)\n"
OTHER_FUSE = "rclone-remote on {root} (macfuse, nodev)\n"
table = pytest.mark.parametrize("table,kind,family", [(SSHFS_ON_MACOS, "network", "SSHFS"), (OTHER_FUSE, "unknown", "")],
                                ids=["sshfs", "not proven"])


@table
def test_a_walk_of_a_macos_fuse_mount_is_read_back_as_the_walk_recorded_it(reg, tmp_path, monkeypatch, table, kind, family):
    from trellis_analytics_re.ods import OdsReader

    sd = _walk(reg, tmp_path, monkeypatch, table)
    assert sd["walk_limits"]["mount"] == {"fstype": "macfuse", "family": family, "kind": kind}
    sd.pop("walk_files", None)
    reg.add_filesystem_survey("share", sd["surveyed_at"], sd)
    got = OdsReader(reg.database_url).filesystem_mount("share", sd["surveyed_at"])
    assert (got["source"], got["fstype"], got["kind"], got["family"]) == ("walk", "macfuse", kind, family)


@table
def test_the_stored_file_system_row_reads_a_macos_fuse_mount_the_same_way(reg, tmp_path, monkeypatch, table, kind, family):
    from trellis_analytics_re.ods import OdsReader

    _walk(reg, tmp_path, monkeypatch, "")                       # registers the share; this walk recorded no mount
    root = str(tmp_path / "tree")
    source = ms.source_of(root, ms.parse_macos(table.format(root=root)))
    reg.update_filesystem_fields("share", source.record("2026-12-01T00:00:00+00:00"))
    got = OdsReader(reg.database_url).filesystem_mount("share", "")
    assert (got["source"], got["fstype"], got["kind"], got["family"]) == ("file_system", "macfuse", kind, family)
    assert "fileserver" not in json.dumps(got)


def test_a_step_is_handed_the_mount_read():
    """The host narrows what a step may read to the library's declared reads: the mount read is one of them."""
    from resource_explorer.surveyors.survey_step_host import STEP_ODS_METHODS

    assert "filesystem_mount" in STEP_ODS_METHODS
