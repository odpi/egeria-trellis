"""What Resource Explorer may say of figures a network mount can fake: owners, groups, modes and access times (D2/D7).

On an SMB or NFS mount those are the mount's, not the files'. The library's steps (fs_permissions, and fs_activity's
access measure) say so for what they derive. The same figures reach the card and Egeria by two other ways, held to the
same rule here:

* **The walk's own ownership and mode counts** (`of_walk`, `ownership`): on SMB or NFS they are "not measured on an SMB
  mount: <why>" and are not published; where the mount is not recorded or not known they stay, with the caveat.
* **Results an older step stored** (`checked`), from before the steps read the mount: "run again to check the mount", and
  not a measured result to any reader. `ProjectRegistry.query_step_annotations` applies it, so no reader can miss it.

The words are the steps' own (a test pins the two equal): a step is a package of its own and may not be installed.
"""
from __future__ import annotations

import logging

log = logging.getLogger(__name__)

#: On these mounts the values are the mount's, not the files' (fs_permissions.step.FAKED_WHY).
FAKED_WHY = {
    "SMB": "{what} on an SMB mount are set by the client from the mount's own options and cache, not read from the files",
    "NFS": "{what} on an NFS mount are the server's as the client caches them, and may be remapped or never updated",
}
MAYBE_FAKED = "on a network mount these may be faked"
WHAT = "owners and modes"
NOT_RECORDED = {"kind": "not_recorded", "family": "", "fstype": "", "source": "", "seen_at": ""}

#: The stored results that depend on the mount, and the first version of their step that read it.
CHECKED_FROM = {
    "fs_permissions": ("fs_permissions", (0, 2, 0)),
    "fs_permissions:world_readable_sensitive": ("fs_permissions", (0, 2, 0)),
    "fs_activity:fs_access_activity": ("fs_activity", (0, 3, 0)),
}
#: Said once, for a result the mount fakes: the values shown are this computer's, and another run gives the same.
SAME_AGAIN = "running it again will not change this"
FAKED_PLAIN = {
    "SMB": "the {what} shown on this SMB share are set by this computer, not by the share",
    "NFS": "the {what} shown on this NFS share are this computer's copy of the server's, and may be out of date",
}
RUN_AGAIN = "run again to check the mount"
RUN_STEP_AGAIN = "run the step again to check the mount"


def held_back(row: dict) -> str:
    """Why a stored row is held back until its step runs again ('' when it is not): a reader that looks for a count in it
    says this, never that there was nothing to find."""
    reason = str(((row.get("detail") or {}).get("additionalProperties") or {}).get("resultStateReason") or "")
    return reason if reason.endswith(RUN_STEP_AGAIN) else ""


# ── the walk's own counts ───────────────────────────────────────────────────────────────────────────────────────────

def of_walk(sd: dict, registry=None, slug: str = "") -> dict:
    """The mount a stored walk read, most trusted first, as the library's `filesystem_mount` answers for a step: the walk's
    own record; else (with a registry) the file system's stored mount, then what a person declared; else not recorded."""
    m = (sd.get("walk_limits") or {}).get("mount")
    if isinstance(m, dict) and m.get("fstype") and m.get("kind"):
        return {"kind": m["kind"], "family": m.get("family") or "", "fstype": m["fstype"], "source": "walk",
                "seen_at": str(sd.get("surveyed_at") or "")}
    if registry is None or not slug:
        return dict(NOT_RECORDED)
    try:
        from trellis_analytics_re.ods import OdsReader

        return OdsReader(registry.database_url).filesystem_mount(slug, "")
    except Exception as exc:  # noqa: BLE001 -- not knowing the mount is said with the counts, never taken as local
        log.warning("%s: the stored mount could not be read (%s)", slug, type(exc).__name__)
        return dict(NOT_RECORDED)


def _a(word: str) -> str:
    return f"an {word}" if word[:1].upper() in "AEFHILMNORSX" else f"a {word}"


def _as_of(m: dict) -> str:
    if m["source"] == "file_system":
        return f" (the mount as recorded {m['seen_at'][:10] or 'earlier'}, not on this walk)"
    return " (as declared at registration, not detected)" if m["source"] == "registration" else ""


def ownership(m: dict) -> dict:
    """{"measured", "words"} for a walk's owners, groups, world-readable files and modes. Not measured: the words are why,
    and the counts are neither shown nor published. Measured: the words are the caveat that goes with them, '' on a local
    disk."""
    if m["kind"] == "network" and m["family"] in FAKED_WHY:
        return {"measured": False,
                "words": f"not measured on {_a(m['family'])} mount: {FAKED_WHY[m['family']].format(what=WHAT)}{_as_of(m)}"}
    if m["kind"] == "local":
        words = ""
    elif m["kind"] == "network":
        words = f"read on {_a(m['family'])} mount{_as_of(m)}: these may not be the files' own"
    elif m["kind"] == "unknown":
        words = f"mount type not known ({m['fstype']}); {MAYBE_FAKED}"
    else:
        words = f"mount type not recorded; {MAYBE_FAKED}"
    return {"measured": True, "words": words}


# ── results stored before the steps read the mount ──────────────────────────────────────────────────────────────────

def _version(text) -> tuple[int, ...]:
    """A dotted version as numbers; () when it cannot be read, which is older than any."""
    try:
        return tuple(int(p) for p in str(text or "").split("."))
    except ValueError:
        return ()


def read_the_mount(rows: list[dict], measure: str) -> bool:
    """Whether a step's stored rows are from a version that read the mount: an older one's say "run again", so its press
    stays."""
    _step, since = CHECKED_FROM[measure]
    return bool(rows) and all(_version(r.get("producer_version")) >= since for r in rows)


def faked(registry, slug: str) -> str:
    """The share's family ("SMB", "NFS") when what this file system's newest mount record says owners and modes are not the
    files' own; '' when they can be measured or the mount is not known."""
    try:
        from trellis_analytics_re.ods import OdsReader

        runs = registry.list_filesystem_walk_runs(slug)
        m = OdsReader(registry.database_url).filesystem_mount(slug, str(runs[0]["run_id"]) if runs else "")
    except Exception as exc:  # noqa: BLE001 -- not knowing the mount only leaves the press where it was
        log.warning("%s: the mount could not be read (%s)", slug, type(exc).__name__)
        return ""
    return m["family"] if m["kind"] == "network" and m["family"] in FAKED_WHY else ""


def _plain(row: dict) -> dict:
    """A stored "not measured on an SMB mount" result in plain words, said once: its summary and its reason were the same
    sentence. Worked out on the read, so a result an older version stored says it too."""
    summary = str(row.get("summary") or "")
    for family, why in FAKED_WHY.items():
        head, tail = why.split("{what}")
        start = f"not measured on {_a(family)} mount: "
        if not summary.startswith(start) or tail not in summary:
            continue
        what = summary[len(start):summary.index(tail)]
        said = f"{FAKED_PLAIN[family].format(what=what)}; {SAME_AGAIN}"
        detail = row.get("detail") or {}
        extra = {**(detail.get("additionalProperties") or {}), "resultStateReason": said}
        return {**row, "summary": said, "explanation": said, "detail": {**detail, "additionalProperties": extra}}
    return row


def checked(entity_type: str, step_key: str, rows: list[dict]) -> list[dict]:
    """Stored rows as their readers may use them: a result that depends on the mount, from a version of its step that did
    not read it, is not established, keeps only which walk it was of, and says to run the step again. What the step could
    not measure then stands in its own words. The stored rows are not changed."""
    if entity_type != "filesystem" or step_key not in CHECKED_FROM:
        return rows
    step, first = CHECKED_FROM[step_key]
    return [_plain(r) if _version(r.get("producer_version")) >= first or _state(r) not in ("measured", "nothing_found")
            else _unchecked(r, step) for r in rows]


def _state(row: dict) -> str:
    return str(((row.get("detail") or {}).get("additionalProperties") or {}).get("resultState") or row.get("result_state") or "")


def _unchecked(row: dict, step: str) -> dict:
    detail = row.get("detail") or {}
    as_of = (detail.get("resourceProperties") or {}).get("asOf")
    by = f"{step} {row.get('producer_version')}" if row.get("producer_version") else f"an earlier {step}"
    why = (f"stored by {by}, which did not check what kind of mount the walk read, so on a network mount its figures may "
           f"not be the files' own: {RUN_STEP_AGAIN}")
    return {**row, "result_state": "not_established", "summary": RUN_AGAIN, "explanation": why,
            "detail": {**detail, "resourceProperties": {"asOf": as_of} if as_of else {},
                       "additionalProperties": {**(detail.get("additionalProperties") or {}),
                                                "resultState": "not_established", "resultStateReason": why}}}
