"""A local file system knows where its path comes from, and stops before reading when that changes (SYNTHETIC data only:
the mount tables below are made up, with made-up servers and users).

Found on one host (2026-12-14): a file system registered at /Volumes/<share>, an SMB share from a server. Resource Explorer
kept only the path; another server's same-named share mounted there later would have been walked as the same resource.
Pinned here:
  * the mount table is read for smbfs, nfs, apfs and Linux bind mounts; the mount holding a path is the longest prefix;
  * the user part of a network source is never kept, and an mDNS service suffix is dropped;
  * registration records the source; the card and the summary say "on <server> · SMB" or "local disk";
  * a changed source stops the walk (and the content readers) with one plain line, and writes nothing;
  * "Accept the new source" records it and writes an activity row; a legacy row records its source on its first walk.
"""
from __future__ import annotations

import pytest

from resource_explorer import mount_source as ms
from resource_explorer.registry import FileSystemEntity, ProjectRegistry

pytestmark = pytest.mark.usefixtures("signed_in_caller")

MAC = """\
/dev/disk3s1s1 on / (apfs, sealed, local, read-only, journaled)
devfs on /dev (devfs, local, nobrowse)
/dev/disk3s5 on /System/Volumes/Data (apfs, local, journaled, nobrowse, protect, root data)
//someone@fileserver._smb._tcp.local/Share_1 on /Volumes/Share_1 (smbfs, nodev, nosuid, mounted by someone)
//OFFICE;someone@otherserver.example.org/Projects on /Volumes/Team Projects (smbfs, nodev, nosuid, mounted by someone)
nas-one:/export/data on /Volumes/data (nfs, nodev, nosuid, mounted by someone)
//someone@oldmac.local/Archive on /Volumes/Archive (afpfs, nodev, nosuid, mounted by someone)
"""

LINUX = r"""22 1 8:1 / / rw,relatime shared:1 - ext4 /dev/sda1 rw
30 22 0:40 / /mnt/nas rw,relatime shared:9 - nfs4 nas-one:/export/data rw,vers=4.2
31 22 0:41 / /mnt/share rw,relatime shared:10 - cifs //someone@fileserver/Share_1 rw,vers=3.1.1
40 22 8:1 /srv/datasets /data\040sets rw,relatime shared:1 - ext4 /dev/sda1 rw
41 22 0:42 / /home/someone/remote rw,nosuid shared:11 - fuse.sshfs someone@buildhost:/var/runs rw
"""


def mac():
    return ms.parse_macos(MAC)


# ── reading the mount table ─────────────────────────────────────────────────────────────────────────────────────────

def test_macos_mount_lines_are_read_with_their_types_and_spaces_in_points():
    by_point = {m.point: m for m in mac()}
    assert by_point["/"].fstype == "apfs"
    assert by_point["/Volumes/Share_1"].fstype == "smbfs"
    assert by_point["/Volumes/Team Projects"].source == "//OFFICE;someone@otherserver.example.org/Projects"
    assert by_point["/Volumes/data"].fstype == "nfs"


def test_linux_mountinfo_is_read_with_escapes_and_bind_roots():
    by_point = {m.point: m for m in ms.parse_linux(LINUX)}
    assert by_point["/mnt/nas"].fstype == "nfs4" and by_point["/mnt/nas"].source == "nas-one:/export/data"
    bind = by_point["/data sets"]                                   # \040 is a space
    assert bind.fstype == "ext4" and bind.root == "/srv/datasets"
    assert ms.source_of("/data sets/x", list(by_point.values())).words() == "local disk", "a bind mount is local"


@pytest.mark.parametrize("path,words,server,share", [
    ("/Volumes/Share_1/Brains", "on fileserver · SMB", "fileserver", "/Share_1"),
    ("/Volumes/Team Projects/2026", "on otherserver.example.org · SMB", "otherserver.example.org", "/Projects"),
    ("/Volumes/data/x", "on nas-one · NFS", "nas-one", "/export/data"),
    ("/Volumes/Archive", "on oldmac.local · AFP", "oldmac.local", "/Archive"),
    ("/Users/someone/data", "local disk", "", ""),
    ("/Volumes/Share_10", "local disk", "", ""),                    # a prefix by characters is not a prefix by folder
])
def test_the_source_of_a_path_is_the_longest_mount_holding_it(path, words, server, share):
    s = ms.source_of(path, mac())
    assert (s.words(), s.server, s.share) == (words, server, share)


@pytest.mark.parametrize("path,words", [("/mnt/nas/a", "on nas-one · NFS"), ("/mnt/share/b", "on fileserver · SMB"),
                                        ("/home/someone/remote/r1", "on buildhost · SSHFS")])
def test_linux_network_sources(path, words):
    assert ms.source_of(path, ms.parse_linux(LINUX)).words() == words


def test_the_user_part_is_never_kept():
    for src in [ms.source_of(p, mac()) for p in ("/Volumes/Share_1", "/Volumes/Team Projects")] + [
            ms.source_of("/home/someone/remote", ms.parse_linux(LINUX))]:
        kept = (src.server, src.share)                  # the point is a local path: only the network source is checked
        assert "someone" not in repr(kept) and "OFFICE" not in repr(kept), kept


def test_the_same_server_reached_two_ways_is_the_same_source():
    a = ms.Source("smbfs", "fileserver", "/Share_1")
    b = ms.source_of("/Volumes/x", ms.parse_macos("//u@FileServer/Share_1 on /Volumes/x (smbfs)\n"))
    assert a.same_as(b)
    assert not a.same_as(ms.Source("smbfs", "otherserver", "/Share_1"))
    assert not a.same_as(ms.Source("apfs"))
    assert ms.Source("apfs").same_as(ms.Source("hfs"))


# ── registration, the card, the check, accept ───────────────────────────────────────────────────────────────────────

@pytest.fixture
def reg(tmp_path):
    return ProjectRegistry(db_path=str(tmp_path / "mount.db"))


def _fs(reg, path="/Volumes/Share_1/Brains", **kw) -> FileSystemEntity:
    reg.register_filesystem(FileSystemEntity(slug="brains", display_name="Brains", local_mount_point=path, **kw))
    return reg.get_filesystem("brains")


def test_registration_records_the_source_and_the_card_says_it(reg, monkeypatch, tmp_path):
    from resource_explorer import start_summary
    from resource_explorer.web.routes import filesystems as routes

    table = f"//someone@fileserver._smb._tcp.local/Share_1 on {tmp_path} (smbfs, nodev)\n"
    monkeypatch.setattr(ms, "read_mounts", lambda: ms.parse_macos(table))
    fields = routes._mount_source_fields(str(tmp_path / "Brains"))
    assert fields["mount_server"] == "fileserver" and fields["mount_share"] == "/Share_1" and fields["mount_seen_at"]
    fs = _fs(reg, str(tmp_path / "Brains"), **fields)
    assert ms.describe(fs) == "on fileserver · SMB"
    parts = [p["words"] for p in start_summary._filesystem(reg, "brains")["status"]]
    assert "on fileserver · SMB" in parts
    base = {n: (None if n.endswith("_count") else "") for n, f in routes.FileSystemSummary.model_fields.items()
            if f.is_required()}
    assert routes.FileSystemSummary(**{**base, "mount_source": "local disk"}).model_dump()["mount_source"] == "local disk"
    assert "mount_source" not in routes.FileSystemSummary(**base).model_dump(), "absent, not empty, until recorded"


def test_a_changed_source_stops_the_walk_with_one_line_and_writes_nothing(reg, tmp_path, monkeypatch):
    from resource_explorer.surveyors.filesystem.local_filesystem_surveyor import (
        LocalFileSystemSurveyor,
    )

    (tmp_path / "a.csv").write_text("x\n1\n")
    fs = _fs(reg, str(tmp_path), **ms.Source("smbfs", "fileserver", "/Share_1", str(tmp_path)).record("t"))
    other = ms.parse_macos(f"//someone@otherserver/Share_1 on {tmp_path} (smbfs, nodev)\n")
    monkeypatch.setattr(ms, "read_mounts", lambda: other)
    with pytest.raises(ms.SourceChanged) as e:
        LocalFileSystemSurveyor(fs, reg).run(profile_contents=False, walk_extensions=True)
    assert str(e.value) == f"{tmp_path} now comes from otherserver, not fileserver · nothing read"
    with reg._conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM filesystem_walk_files").fetchone()[0] == 0
    assert ms.stored(reg.get_filesystem("brains")).server == "fileserver", "the stored source is not changed"


@pytest.mark.parametrize("reader", ["narrative_docs", "file_class_match"])
def test_the_content_readers_check_the_source_too(reader):
    import importlib

    mod = importlib.import_module(f"resource_explorer.surveyors.filesystem.{reader}")
    from pathlib import Path

    src = Path(mod.__file__).read_text()
    assert "mount_source.check(fs_entity)" in src
    fp = Path(importlib.import_module("resource_explorer.surveyors.filesystem.file_profiles").__file__).read_text()
    assert "mount_source.check(fs_entity)" in fp


def test_a_changed_source_reads_as_one_line_and_its_next_action_on_the_card():
    from resource_explorer import start_summary

    why = "Survey · by someone · refused · /Volumes/Share_1 now comes from otherserver, not fileserver · nothing read"
    p = start_summary.last_run_problem(None, "filesystem", "brains", {"last_run_failed": why})
    assert p["line"] == "Not read · /Volumes/Share_1 now comes from otherserver, not fileserver"
    assert p["action"]["kind"] == "accept_source" and p["action"]["words"] == "Accept the new source"
    assert "remount the right one" in p["action"]["confirm"]


def test_accept_records_the_new_source_and_writes_an_activity_row(reg, tmp_path):
    fs = _fs(reg, str(tmp_path), **ms.Source("smbfs", "fileserver", "/Share_1", str(tmp_path)).record("t"))
    other = ms.parse_macos(f"//someone@otherserver/Share_1 on {tmp_path} (smbfs, nodev)\n")
    out = ms.accept(reg, fs, "owner1", mounts=other)
    assert out["source"] == "on otherserver · SMB" and out["was"] == "on fileserver · SMB"
    row = reg.get_activity(out["activity_id"])
    assert row["summary"] == f"Source accepted · by owner1 · {tmp_path} comes from otherserver, was fileserver"
    assert ms.stored(reg.get_filesystem("brains")).server == "otherserver"
    assert ms.check(reg.get_filesystem("brains"), mounts=other) is None, "the next walk goes ahead"


def test_the_accept_route_needs_the_write_right(reg, monkeypatch, tmp_path):
    from fastapi import HTTPException

    from resource_explorer.web.routes import filesystems as routes

    _fs(reg, str(tmp_path), **ms.Source("smbfs", "fileserver", "/Share_1", str(tmp_path)).record("t"))
    monkeypatch.setattr(routes, "ProjectRegistry", lambda: reg)

    def refuse(*a, **k):
        raise HTTPException(status_code=403, detail="not yours")

    monkeypatch.setattr("resource_explorer.web.routes.curate.require_resource_write", refuse)
    with pytest.raises(HTTPException) as e:
        routes.accept_mount_source("brains")
    assert e.value.status_code == 403
    assert ms.stored(reg.get_filesystem("brains")).server == "fileserver"


def test_a_legacy_row_records_its_source_on_its_first_walk(reg, tmp_path, monkeypatch):
    from resource_explorer.surveyors.filesystem.local_filesystem_surveyor import (
        LocalFileSystemSurveyor,
    )

    (tmp_path / "a.txt").write_text("x")
    fs = _fs(reg, str(tmp_path))
    assert ms.stored(fs) is None
    monkeypatch.setattr(ms, "read_mounts", lambda: ms.parse_macos(f"/dev/disk9s1 on {tmp_path} (apfs, local)\n"))
    sd = LocalFileSystemSurveyor(fs, reg).run(profile_contents=False)
    assert sd["mount_source_note"] == "source recorded on this walk, the first since sources are kept: local disk"
    assert ms.stored(reg.get_filesystem("brains")).fstype == "apfs"


def test_no_mount_table_means_nothing_is_claimed(reg, tmp_path, monkeypatch):
    monkeypatch.setattr(ms, "read_mounts", lambda: None)
    fs = _fs(reg, str(tmp_path), **ms.Source("smbfs", "fileserver", "/Share_1", str(tmp_path)).record("t"))
    assert ms.check(fs) is None
    assert ms.check(FileSystemEntity(slug="s3", display_name="S", local_mount_point="s3://b", protocol="s3")) is None


# ── review of #1250: only truly local types are "local disk" ────────────────────────────────────────────────────────

@pytest.mark.parametrize("fstype", ["apfs", "hfs", "ext4", "xfs", "btrfs", "zfs", "ntfs", "exfat", "msdos", "vfat",
                                    "tmpfs", "overlay"])
def test_the_truly_local_types_are_local_disk(fstype):
    from resource_explorer import mount_source as ms

    s = ms.Source(fstype=fstype)
    assert s.kind == "local" and s.words() == "local disk"


@pytest.mark.parametrize("fstype, source", [
    ("fuse.rclone", "remote-store:bucket/photos"), ("fuse.s3fs", "s3fs"), ("fuse.gcsfuse", "a-bucket"),
    ("virtiofs", "mount0"), ("fakeowner", "/run/host_mark/Users"), ("fuse.grpcfuse", "grpcfuse"), ("9p", "drvfs"),
])
def test_fuse_and_container_pass_throughs_are_not_known_and_compare_their_source(fstype, source):
    from resource_explorer import mount_source as ms

    server, share = ms.split_source(fstype, source)
    s = ms.Source(fstype=fstype, server=server, share=share, point="/mnt/x")
    assert s.kind == "unknown" and s.words() == f"not known ({fstype})"
    assert s.same_as(ms.Source(fstype=fstype, share=source))
    other = ms.Source(fstype=fstype, share=source + "-elsewhere")
    assert not s.same_as(other), "a changed source of a type that is not known is noticed"
    assert not s.same_as(ms.Source(fstype="apfs")), "and it is never the same as a local disk"
    words = ms.changed_words("/mnt/x", other, s)
    assert "local disk" not in words and f"({fstype})" in words


def test_macfuse_is_sshfs_only_when_the_source_proves_it():
    from resource_explorer import mount_source as ms

    server, share = ms.split_source("macfuse", "someone@buildhost:/var/runs")
    ssh = ms.Source(fstype="macfuse", server=server, share=share)
    assert ssh.family == "SSHFS" and ssh.words() == "on buildhost · SSHFS" and ssh.server == "buildhost"
    for fstype, source in (("macfuse", "rclone-remote"), ("osxfuse", "/dev/macfuse0")):
        server, share = ms.split_source(fstype, source)
        s = ms.Source(fstype=fstype, server=server, share=share)
        assert s.family == "" and s.kind == "unknown" and s.words() == f"not known ({fstype})"
