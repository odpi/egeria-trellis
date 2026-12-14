"""Where a local file system's path really comes from: the mount that holds it, read from the platform's mount table.

A local file system is stored as a path. A path under a network mount (an SMB share at /Volumes/Share) names whatever is
mounted there NOW: unmount it, mount another server's same-named share at the same place, and a walk reads a different
file system as the same resource, mixing two histories. So the source is recorded at registration and checked before
anything reads files (`check`):

* **The source** (`Source`): the file-system type, and for a network mount its server and share. The user part of a
  network source is never kept (`//someone@server/share` keeps `server` and `share`). A server's mDNS service suffix is
  dropped (`server._smb._tcp.local` is `server`), so the same server reached two ways is the same source. Only the types
  in `LOCAL` are "local disk". Anything else (a FUSE mount such as rclone, s3fs or gcsfuse; a container pass-through
  such as virtiofs, fakeowner, grpcfuse or 9p) is "not known (<type>)", and its whole source string is what is compared
  (review of #1250: guessing "local disk" for those let a changed source go unnoticed).
* **The mount table**: macOS `mount` (no arguments: it lists, it changes nothing), Linux `/proc/self/mountinfo`. The mount
  holding a path is the longest mount point that is a prefix of the path, by whole components.
* **The check**: the current source against the stored one. The same: nothing to say. Different: `SourceChanged`, with one
  plain line, before anything is read. Nothing stored (a row from before this): the walk records the current source as
  the first one seen once it has succeeded, and says so. The owner can accept a new source (`accept`), an activity row.

Detected, never typed: this is not the reach record a person keeps (`reach_provenance`, "nothing here is guessed").
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

log = logging.getLogger(__name__)

#: File-system types that are network mounts, by family (the family is what is compared and said).
NETWORK = {
    "smbfs": "SMB", "cifs": "SMB", "smb3": "SMB", "smb2": "SMB",
    "nfs": "NFS", "nfs4": "NFS",
    "afpfs": "AFP",
    "webdav": "WebDAV", "davfs": "WebDAV", "fuse.davfs": "WebDAV",
    "fuse.sshfs": "SSHFS", "sshfs": "SSHFS",
}
#: macOS FUSE: SSHFS only when the source proves it (`user@host:/path`); any other macfuse mount is not known.
MACFUSE = frozenset({"macfuse", "osxfuse"})
_SSH_SOURCE = re.compile(r"^(?:[^@/\s]+@)?(?P<host>[^:/\s]+):(?P<path>/?.*)$")
#: File-system types that are truly local disks (or memory). Everything else that is not a network mount is not known.
LOCAL = frozenset({"apfs", "hfs", "ext2", "ext3", "ext4", "xfs", "btrfs", "zfs", "ntfs", "ntfs3", "exfat", "msdos",
                   "vfat", "tmpfs", "overlay"})
#: mDNS service suffixes dropped from a server's name.
_SERVICE = re.compile(r"\._[a-z0-9-]+\._tcp\.local\.?$", re.IGNORECASE)

LOCAL_DISK = "local disk"
#: The stored fields on `file_systems` (registry.FILE_SYSTEMS_MOUNT_SOURCE_COLUMNS).
FIELDS = ("mount_fstype", "mount_server", "mount_share", "mount_point", "mount_seen_at")


@dataclass(frozen=True)
class Mount:
    point: str
    fstype: str
    source: str
    root: str = "/"          # Linux: the part of the source file system mounted here ("/" unless a bind mount)


@dataclass(frozen=True)
class Source:
    fstype: str
    server: str = ""
    share: str = ""
    point: str = ""

    @property
    def family(self) -> str:
        t = self.fstype.lower()
        if t in MACFUSE:
            return "SSHFS" if self.server else ""          # split_source keeps a server only for an ssh-shaped source
        return NETWORK.get(t, "")

    @property
    def network(self) -> bool:
        return bool(self.family)

    @property
    def kind(self) -> str:
        """"network", "local", or "unknown" (neither a network family nor a type in LOCAL)."""
        if self.network:
            return "network"
        return "local" if self.fstype.lower() in LOCAL else "unknown"

    def same_as(self, other: Source) -> bool:
        """The same source: a network mount's family, server and share; both local disks; or, for a type that is not
        known, the same type and the same source string."""
        if self.kind != other.kind:
            return False
        if self.kind == "local":
            return True
        if self.kind == "unknown":
            return (self.fstype.lower(), self.share) == (other.fstype.lower(), other.share)
        return (self.family, self.server.lower(), self.share.rstrip("/")) == (
            other.family, other.server.lower(), other.share.rstrip("/"))

    def words(self) -> str:
        """"on fileserver · SMB", "local disk", or "not known (fuse.rclone)"."""
        if self.kind == "local":
            return LOCAL_DISK
        if self.kind == "unknown":
            return f"not known ({self.fstype})"
        return f"on {self.server or 'an unnamed server'} · {self.family}"

    def record(self, seen_at: str = "") -> dict:
        return {"mount_fstype": self.fstype, "mount_server": self.server, "mount_share": self.share,
                "mount_point": self.point, "mount_seen_at": seen_at}


# ── reading the mount table ─────────────────────────────────────────────────────────────────────────────────────────

_MAC = re.compile(r"^(?P<src>.+?) on (?P<point>/.*?) \((?P<opts>[^()]*)\)$")


def parse_macos(text: str) -> list[Mount]:
    """macOS `mount`'s lines: `<source> on <point> (<fstype>, <option>, ...)`. A point may hold spaces."""
    out = []
    for line in text.splitlines():
        m = _MAC.match(line.strip())
        if m:
            fstype = m["opts"].split(",", 1)[0].strip()
            out.append(Mount(point=m["point"], fstype=fstype, source=m["src"]))
    return out


def _unescape(field: str) -> str:
    """mountinfo's octal escapes (`\\040` is a space)."""
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), field)


def parse_linux(text: str) -> list[Mount]:
    """/proc/self/mountinfo: `id parent maj:min root point options [optional...] - fstype source superoptions`."""
    out = []
    for line in text.splitlines():
        left, sep, right = line.partition(" - ")
        if not sep:
            continue
        a, b = left.split(), right.split()
        if len(a) < 5 or len(b) < 2:
            continue
        out.append(Mount(point=_unescape(a[4]), fstype=b[0], source=_unescape(b[1]), root=_unescape(a[3])))
    return out


def read_mounts() -> list[Mount] | None:
    """This host's mount table, or None where it cannot be read (said by the caller, never guessed)."""
    try:
        if sys.platform == "darwin":
            done = subprocess.run(["/sbin/mount"], capture_output=True, text=True, timeout=10, check=True)
            return parse_macos(done.stdout)
        if sys.platform.startswith("linux"):
            return parse_linux(Path("/proc/self/mountinfo").read_text(encoding="utf-8", errors="replace"))
    except (OSError, subprocess.SubprocessError):
        log.warning("could not read the mount table", exc_info=True)
    return None


# ── the source of a path ────────────────────────────────────────────────────────────────────────────────────────────

def holding(path: str, mounts: list[Mount]) -> Mount | None:
    """The mount holding `path`: the longest mount point that is a prefix of it, by whole components."""
    p = os.path.normpath(path)
    best = None
    for m in mounts:
        mp = os.path.normpath(m.point)
        if (p == mp or mp == "/" or p.startswith(mp.rstrip("/") + "/")) and (best is None or len(mp) > len(best.point)):
            best = Mount(point=mp, fstype=m.fstype, source=m.source, root=m.root)
    return best


def _server(host: str) -> str:
    host = host.rsplit("@", 1)[-1]                       # the user part (and an SMB domain before it) is never kept
    return _SERVICE.sub("", host).strip("[]").lower()


def split_source(fstype: str, source: str) -> tuple[str, str]:
    """(server, share) of a network mount's source, the user part dropped. ("", "") for a local one. For a type that is
    not known: ("", the whole source string), which is what is compared. macfuse/osxfuse with an ssh-shaped source
    (`user@host:/path`) is SSHFS: (host, path)."""
    t = fstype.lower()
    s = source.strip()
    if t in MACFUSE:
        m = _SSH_SOURCE.match(s)
        return (_server(m["host"]), m["path"] or "/") if m else ("", s)
    if t in LOCAL:
        return "", ""
    if t not in NETWORK:
        return "", s
    m = re.match(r"^[a-z][a-z0-9+.-]*://(?P<host>[^/]+)(?P<share>/.*)?$", s, re.IGNORECASE)     # https://host/share
    if m:
        return _server(m["host"]), (m["share"] or "/")
    if s.startswith("//"):                               # //user@server/share (smbfs, afpfs, cifs)
        host, _, share = s[2:].partition("/")
        return _server(host), "/" + share
    if ":" in s:                                         # server:/export (nfs), user@host:/path (sshfs)
        host, _, share = s.partition(":")
        return _server(host), share or "/"
    return _server(s), ""


def source_of(path: str, mounts: list[Mount] | None = None) -> Source | None:
    """The source of `path`, from the mount table; None where the table cannot be read or holds no mount for it."""
    mounts = read_mounts() if mounts is None else mounts
    if not mounts:
        return None
    p = Path(path).expanduser()
    try:
        # A link in the path is followed (the mount is where the data is), but only for a path that exists here.
        resolved = str(p.resolve(strict=True))
    except OSError:
        resolved = os.path.abspath(str(p))
    m = holding(resolved, mounts)
    if m is None:
        return None
    server, share = split_source(m.fstype, m.source)
    return Source(fstype=m.fstype, server=server, share=share, point=m.point)


def stored(fs) -> Source | None:
    """The source recorded on a file system's row, or None when nothing is recorded yet (a row from before this)."""
    fstype = str(getattr(fs, "mount_fstype", "") or "")
    if not fstype:
        return None
    return Source(fstype=fstype, server=str(getattr(fs, "mount_server", "") or ""),
                  share=str(getattr(fs, "mount_share", "") or ""), point=str(getattr(fs, "mount_point", "") or ""))


def describe(fs) -> str:
    """The card's and Describe's words: "on fileserver · SMB", "local disk", or '' when not recorded or not local."""
    if str(getattr(fs, "protocol", "local") or "local") != "local":
        return ""
    s = stored(fs)
    return s.words() if s else ""


# ── the check before anything reads files ───────────────────────────────────────────────────────────────────────────

class SourceChanged(RuntimeError):
    """The path now comes from somewhere else than recorded: nothing was read."""

    def __init__(self, path: str, now: Source, was: Source):
        self.path, self.now, self.was = path, now, was
        super().__init__(changed_words(path, now, was))


def _from(s: Source) -> str:
    if s.kind == "unknown":                     # its source string, with its type: never called a local disk
        return f"{s.share or 'an unnamed source'} ({s.fstype})"
    return s.server if s.network and s.server else (LOCAL_DISK if not s.network else s.words())


def changed_words(path: str, now: Source, was: Source) -> str:
    """"/Volumes/Share now comes from otherserver, not fileserver · nothing read"."""
    point = was.point or now.point or path
    return f"{point} now comes from {_from(now)}, not {_from(was)} · nothing read"


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def check(fs, *, mounts: list[Mount] | None = None) -> Source | None:
    """Before a local file system's files are read. Raises SourceChanged when the path now comes from somewhere else than
    recorded; nothing is read then. Returns the current source when nothing was recorded yet (a row from before this), for
    the walk to record once it has succeeded (`record_first_seen`); else None. A remote reach, or a host whose mount table
    cannot be read, is not checked: nothing known, nothing claimed."""
    if str(getattr(fs, "protocol", "local") or "local") != "local":
        return None
    now = source_of(fs.local_mount_point, mounts)
    if now is None:
        return None
    was = stored(fs)
    if was is None:
        return now
    if not now.same_as(was):
        raise SourceChanged(fs.local_mount_point, now, was)
    return None


FIRST_SEEN = "source recorded on this walk, the first since sources are kept: {words}"


def record_first_seen(registry, fs, src: Source) -> str:
    """Record a legacy row's source after a successful walk; the words say it was recorded now, not at registration."""
    registry.update_filesystem_fields(fs.slug, src.record(_now_iso()))
    return FIRST_SEEN.format(words=src.words())


def accept(registry, fs, by: str, *, mounts: list[Mount] | None = None) -> dict:
    """The owner accepts the path's current source as its source from now on: recorded, and an activity row says from what
    to what. Raises LookupError when the current source cannot be read here."""
    from resource_explorer.activity_logger import log_catalog

    now = source_of(fs.local_mount_point, mounts)
    if now is None:
        raise LookupError("The mount table cannot be read here, so the current source is not known · nothing changed.")
    was = stored(fs)
    registry.update_filesystem_fields(fs.slug, now.record(_now_iso()))
    summary = (f"Source accepted · by {by} · {fs.local_mount_point} comes from {_from(now)}"
               + (f", was {_from(was)}" if was else ""))
    aid = log_catalog(registry, entity_type="filesystem", entity_slug=fs.slug, entity_name=fs.display_name,
                      entity_location=fs.local_mount_point, status="ok", summary=summary,
                      detail=f"mount-source-accepted · {now.words()} · was {was.words() if was else 'not recorded'}")
    return {"source": now.words(), "was": was.words() if was else "", "activity_id": aid}
