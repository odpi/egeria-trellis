"""How Resource Explorer reaches a file system's data, as recorded by a person (BRIEF-RE-REACH-PROVENANCE-2026-11-30 (a)).

The record is five optional fields on `file_systems` (FILE_SYSTEMS_REACH_PROVENANCE_COLUMNS): `reach_mode`, `reach_host`,
`mount_kind`, `copied_at` and `copy_source`. Nothing here is guessed or detected: an unset field reads "not recorded" where
the record is edited, and adds nothing anywhere else (the design's §1 rule is that a survey must never present a copy or a
mount as the original, so a RECORDED copy or mount says so; an unrecorded one says nothing it cannot know).

One table, `FIDELITY`, holds what each kind of reach does to the signals a survey shows (ADDENDUM-1's measurements). Kinds
that were not measured say "not measured for <kind>", never a claim of fidelity.

Host names only: an IP literal or a CIDR is refused in `reach_host` and in the host of `copy_source` (`is_ip_literal`).
"""
from __future__ import annotations

import ipaddress
from html import escape

REACH_MODES = ("local", "copy", "mount", "object", "remote_worker")
MOUNT_KINDS = ("local", "nfs4", "smb", "sshfs", "other")

#: The edit dialog's and the reach JSON's word for an unset field (owner's ruling, POINT 1: never in the header).
NOT_RECORDED = "not recorded"

#: The text fields of the record, in form order. `lab_no_egeria` (the flag) is not part of the reach record.
TEXT_FIELDS = ("reach_mode", "reach_host", "mount_kind", "copied_at", "copy_source")

#: The longest description an edit stores (the length api_reference already caps a description at).
DESCRIPTION_MAX = 2000

#: What each kind of reach does to a survey's signals (ADDENDUM-1). Keys: the kind ("copy", or a mount kind); values: the
#: words per signal. A signal with no entry is faithful for that kind and gets no label.
_UNMEASURED = "not measured for {kind}"
FIDELITY: dict[str, dict[str, str]] = {
    "copy": {
        "ctime": "the copy time",
        "atime": "refreshed by the copy",
        "owner": "the copier's group",
        "group": "the copier's group",
    },
    "sshfs": {
        "ctime": "synthesised from mtime",
        "atime": "from the server, or noatime",
        "owner": "the mounting user",
        "group": "the mounting user",
    },
    "nfs4": {s: _UNMEASURED.format(kind="nfs4") for s in ("ctime", "atime", "owner", "group", "mtime", "size", "mode")},
    "smb": {s: _UNMEASURED.format(kind="smb") for s in ("ctime", "atime", "owner", "group", "mtime", "size", "mode")},
}


class ReachProvenanceError(ValueError):
    """A reach field a person typed that cannot be stored, in words the form shows."""


# ── host names, never addresses ────────────────────────────────────────────────────────────────────────────────────

def _ip_or_cidr(text: str) -> bool:
    t = (text or "").strip()
    if not t:
        return False
    if t.startswith("[") and "]" in t:
        t = t[1:t.index("]")]
    t = t.split("%", 1)[0]          # an IPv6 zone id ("…%en0")
    try:
        ipaddress.ip_address(t)
        return True
    except ValueError:
        pass
    if "/" in t:
        try:
            ipaddress.ip_network(t, strict=False)
            return True
        except ValueError:
            return False
    return False


def is_ip_literal(host: str) -> bool:
    """True for an IPv4 or IPv6 address (bracketed or not, with or without a zone id) or a CIDR. A name such as
    `node-10` is not one."""
    h = (host or "").strip()
    if not h:
        return False
    if _ip_or_cidr(h):
        return True
    # A bracketless host holding a colon is an IPv6 literal, or nothing a host name can be.
    return ":" in h and not h.startswith("[")


def copy_source_host(copy_source: str) -> str:
    """The host of `host:path` (a bracketed host keeps its brackets off)."""
    s = (copy_source or "").strip()
    if s.startswith("["):
        return s[1:s.index("]")] if "]" in s else s[1:]
    return s.split(":", 1)[0] if ":" in s else ""


def copy_source_names_an_address(copy_source: str) -> bool:
    """Whether `copy_source` puts an address where its host belongs. Read three ways, since `host:path` with an IPv6 host
    is ambiguous without brackets: the bracketed host, the text before the first colon, and the text before the first
    slash (trailing colons dropped)."""
    s = (copy_source or "").strip()
    if not s:
        return False
    candidates = {copy_source_host(s), s.split("/", 1)[0].rstrip(":")}
    return any(_ip_or_cidr(c) for c in candidates if c)


# ── validation (the form and the routes share it) ──────────────────────────────────────────────────────────────────

def validate(fields: dict) -> dict:
    """The reach fields as they will be stored, stripped. Raises ReachProvenanceError with the form's words. Only the keys
    present are checked (an edit is partial)."""
    out: dict = {}
    for key in TEXT_FIELDS:
        if key in fields and fields[key] is not None:
            out[key] = str(fields[key]).strip()
    mode = out.get("reach_mode")
    if mode and mode not in REACH_MODES:
        raise ReachProvenanceError(f"reach mode {mode!r} is not one of: {', '.join(REACH_MODES)}")
    kind = out.get("mount_kind")
    if kind and kind not in MOUNT_KINDS:
        raise ReachProvenanceError(f"mount kind {kind!r} is not one of: {', '.join(MOUNT_KINDS)}")
    if out.get("reach_host") and is_ip_literal(out["reach_host"]):
        raise ReachProvenanceError("reach host must be a host name, not an IP address or network")
    if out.get("copy_source") and copy_source_names_an_address(out["copy_source"]):
        raise ReachProvenanceError("the copy's source host must be a host name, not an IP address or network")
    return out


def validate_description(text: str | None, *, strip: bool = True) -> str:
    """The description as it will be stored (an edit strips it; registration keeps it as typed, as it always has)."""
    t = (text or "").strip() if strip else (text or "")
    if len(t) > DESCRIPTION_MAX:
        raise ReachProvenanceError(f"a description is at most {DESCRIPTION_MAX} characters ({len(t)} given)")
    return t


def _text(fs, key: str) -> str:
    """A recorded field as text ('' for anything that is not a string: an unset field, or a stand-in object)."""
    v = getattr(fs, key, "")
    return v.strip() if isinstance(v, str) else ""


# ── what the record says ───────────────────────────────────────────────────────────────────────────────────────────

def effective_mode(fs) -> str:
    """The recorded mode; for an S3 file system with none recorded, "object" (derived on display, never written)."""
    mode = _text(fs, "reach_mode")
    if mode:
        return mode
    return "object" if _text(fs, "protocol").lower() == "s3" else ""


def fidelity_kind(fs) -> str:
    """The FIDELITY key for this file system: "copy", a mount's kind, or '' (no label)."""
    mode = _text(fs, "reach_mode")
    if mode == "copy":
        return "copy"
    if mode == "mount":
        kind = _text(fs, "mount_kind")
        return kind if kind in FIDELITY else ""
    return ""


def fidelity(fs, signal: str) -> str:
    """"as seen through <kind>: <words>" for one signal (ctime, atime, owner, group, mtime, size, mode), or ''."""
    kind = fidelity_kind(fs)
    words = FIDELITY.get(kind, {}).get(signal, "")
    if not words:
        return ""
    return f"as seen through {kind}: {words}"


def fidelity_table(fs) -> dict[str, str]:
    """Every labelled signal for this file system ({} when nothing is labelled), for the screens to read."""
    kind = fidelity_kind(fs)
    return {s: fidelity(fs, s) for s in FIDELITY.get(kind, {})}


def _mount_words(fs) -> str:
    kind = _text(fs, "mount_kind")
    host = _text(fs, "reach_host")
    words = "mounted"
    if kind:
        words += f" over {kind}"
    if host:
        words += f" from {host}"
    return words


def reach_line(fs) -> str:
    """"How RE reaches this" in words, from the RECORDED mode only ('' when none is recorded: the header adds nothing)."""
    mode = _text(fs, "reach_mode")
    if not mode:
        return ""
    if mode == "local":
        return "local disk"
    if mode == "copy":
        src = _text(fs, "copy_source")
        at = _text(fs, "copied_at")
        words = "copy"
        if src:
            words += f" of {src}"
        if at:
            words += f", taken {at}"
        return words
    if mode == "mount":
        return _mount_words(fs)
    if mode == "object":
        bucket = _text(fs, "bucket")
        return f"object store {bucket}" if bucket else "object store"
    if mode == "remote_worker":
        host = _text(fs, "reach_host")
        return f"read by a worker on {host}" if host else "read by a worker on another host"
    return ""


def headline(fs) -> str:
    """What a survey headline adds, '' when nothing is recorded. A copy or a mount always says so (design §1); an S3 file
    system with no recorded mode reads "object store <bucket>" here only (POINT 1)."""
    mode = effective_mode(fs)
    if not mode:
        return ""
    if mode == "object" and not _text(fs, "reach_mode"):
        bucket = _text(fs, "bucket")
        words = f"object store {bucket}" if bucket else "object store"
    else:
        words = reach_line(fs)
    if mode == "copy":
        return f"surveyed a {words} · not the original"
    if mode == "mount":
        return f"surveyed through a mount: {words}"
    return words


def with_headline(sentence: str, fs) -> str:
    """`sentence` with the headline appended (" · <headline>"), unchanged when there is none."""
    h = headline(fs)
    if not h:
        return sentence
    return f"{sentence} · {h}" if sentence else h


def as_dict(fs) -> dict:
    """The record for the reach JSON and the edit dialog: each field as stored, plus the words ("not recorded" for an unset
    mode), the derived mode, the header line and the fidelity labels."""
    out = {k: _text(fs, k) for k in TEXT_FIELDS}
    out["lab_no_egeria"] = getattr(fs, "lab_no_egeria", False) is True
    out["effective_mode"] = effective_mode(fs)
    out["mode_words"] = out["effective_mode"] or NOT_RECORDED
    out["reach_line"] = reach_line(fs)
    out["headline"] = headline(fs)
    out["fidelity"] = fidelity_table(fs)
    return out


def reach_line_html(fs) -> str:
    """The header's line as escaped HTML text ('' when none is recorded). The page builds its own markup in app.js; this is
    for server-rendered views."""
    line = reach_line(fs)
    return escape(line) if line else ""
