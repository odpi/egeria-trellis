"""The code: `run(inputs) -> results`. It owns the measurement and its reasons, and nothing else.

From the newest walk run whose per-file rows RE kept, ages are taken at the WALK's time (its run id), not at the
time this runs, so the same walk always gives the same answer. Two results, each for the whole file system and
naming no file:

- `fs_activity` (the step's own measure): files and bytes by time since last MODIFIED: hot (within `hot_days`),
  warm, and cold (more than `cold_days`), and the newest modified time ("Newest Modified");
- `fs_access_activity`: the same by time since last READ, where the walk recorded access times and the mount
  updates them, and the newest read counted ("Newest Access": a read that may be Resource Explorer's own is not).

Both carry the walk's files and bytes ("Files Walked", "Bytes Walked").

Never a silent zero, and "can't tell" said when it is so:
- no walk: ``not_established``;
- a walk that kept no access times (walked before Resource Explorer recorded them): ``not_established``, "access
  times not recorded on this walk";
- no file read after its last modification: ``not_established``, "access times not recorded on this mount" (what a
  mount with access-time updates off shows; a tree nobody read since writing it would look the same, so it cannot
  be told apart and is not called cold);
- the mount the walk read (the library's `filesystem_mount`): on an SMB or NFS mount access times are the mount's,
  not the files', so the access measure is ``not_established``, "not measured on an SMB mount: <why>"; where the
  mount type is not recorded or not known, it is shown with "mount type not recorded; on a network mount these may
  be faked"; on a local disk as measured. Modified times are the files' own on every mount and are not caveated;
- Resource Explorer's own walk reads a file to hash it, so a file the PREVIOUS walk hashed, last read at or after
  that walk's start, may show Resource Explorer's read: it is counted apart, never as hot.
- With no earlier walk that kept rows, this walk's own hashing is a read there is to name: any access at or after this
  walk's start may be Resource Explorer's own and is counted apart with the same words. So is any access at or after the
  start of a profile, narrative or data-class run Resource Explorer made since the previous walk (the library's
  `filesystem_own_reads`, TR-114): the earliest of these leads, whichever branch led. A file last read before it is not
  caveated. A run recorded only by its end (older narrative and data-class runs) is dated by that end, so reads inside
  it are not claimed; when the read itself fails, that is said in the summary, never taken as "no reads of its own".
"""
from __future__ import annotations

from datetime import datetime, timezone

#: What the S3 walk writes for owner, group and mode (resource_explorer.reach_mechanisms.NOT_REPORTED): the sign that
#: the walk read an object store, as fs_permissions reads it.
NOT_REPORTED = "not reported by this source"
#: The access measure's words for an object store, like fs_permissions' NO_POSIX_WORDS for modes (W46).
NO_ATIME_WORDS = "S3 objects carry no access time; reads cannot be told"

ACCESS = "fs_access_activity"
MODIFY_BASIS = "each file's modified time as the walk's stat read it, aged at the walk's own time"
ACCESS_BASIS = ("each file's access time as the walk's stat read it before the walk opened the file, aged at the "
                "walk's own time; a mount that does not update access times, and Resource Explorer's own earlier "
                "reads, are said rather than counted")


# ── what kind of mount the walk read (D2/D7) ──
#: On these mounts the values are the mount's, not the files': said as "not measured on an SMB mount: <why>".
FAKED_WHY = {
    "SMB": "{what} on an SMB mount are set by the client from the mount's own options and cache, not read from the files",
    "NFS": "{what} on an NFS mount are the server's as the client caches them, and may be remapped or never updated",
}
MAYBE_FAKED = "on a network mount these may be faked"


def _a(word: str) -> str:
    return f"an {word}" if word[:1].upper() in "AEFHILMNORSX" else f"a {word}"


def _mount(inputs, slug: str, run_id: str) -> dict:
    """The mount the walk read (the library's `filesystem_mount`): a host without the read, or a read that fails, is
    "not recorded", which is said with the values, never taken as local."""
    unknown = {"kind": "not_recorded", "family": "", "fstype": "", "source": "", "seen_at": ""}
    read = getattr(inputs.ods, "filesystem_mount", None)
    if read is None:
        return unknown
    try:
        return read(slug, run_id)
    except Exception:  # noqa: BLE001 -- not knowing the mount is said with the values, not a failure of the measure
        return unknown


def _mount_type(m: dict) -> str:
    """The value's "Mount Type": "local disk", the network family ("SMB"), "not known (<type>)" or "not recorded"."""
    if m["kind"] == "local":
        return "local disk"
    if m["kind"] == "network":
        return m["family"]
    return f"not known ({m['fstype']})" if m["kind"] == "unknown" else "not recorded"


def _as_of(m: dict) -> str:
    """Where the mount fact comes from, when it is not this walk's own record."""
    if m["source"] == "file_system":
        return f" (the mount as recorded {m['seen_at'][:10] or 'earlier'}, not on this walk)"
    return " (as declared at registration, not detected)" if m["source"] == "registration" else ""


def _not_measured_here(m: dict, what: str) -> tuple[str, str] | None:
    """(summary, reason) when the mount fakes `what`; None when the values can be shown."""
    if m["kind"] != "network" or m["family"] not in FAKED_WHY:
        return None
    why = FAKED_WHY[m["family"]].format(what=what)
    return f"not measured on {_a(m['family'])} mount: {why}", f"{why}{_as_of(m)}"


def _mount_caveat(m: dict) -> str:
    """Words added to shown values: '' on a local disk."""
    if m["kind"] == "local":
        return ""
    if m["kind"] == "network":
        return f"; read on {_a(m['family'])} mount{_as_of(m)}: these may not be the files' own"
    if m["kind"] == "unknown":
        return f"; mount type not known ({m['fstype']}); {MAYBE_FAKED}"
    return f"; mount type not recorded; {MAYBE_FAKED}"


def _n(count: int, noun: str) -> str:
    """A count with its noun in number: "1 file", "2 files"."""
    return f"{count:,} {noun}{'' if count == 1 else 's'}"


def _parse(value) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def _absent(scope: str, reason: str, words: str, measure: str = "") -> dict:
    out = {"scope": scope, "state": "not_established", "reason": reason, "summary": f"not measured · {words}"}
    return {**out, "measure": measure} if measure else out


def _bands(ages: list[tuple[float, int]], hot: int, cold: int) -> dict:
    """Hot (age <= hot days), warm and cold (age > cold days) files and bytes, for (age in days, bytes) pairs. The keys
    do not carry the day counts (those are `Hot Days` and `Cold Days`), so a changed parameter keeps its fields."""
    out = {"Hot Files": 0, "Hot Bytes": 0, "Warm Files": 0, "Warm Bytes": 0, "Cold Files": 0, "Cold Bytes": 0}
    for age, size in ages:
        band = "Hot" if age <= hot else "Cold" if age > cold else "Warm"
        out[f"{band} Files"] += 1
        out[f"{band} Bytes"] += size
    return out


def _newest(values) -> str:
    """The newest of the times that can be read, as the walk stored it; '' when none can."""
    best, text = None, ""
    for value in values:
        t = _parse(value)
        if t is not None and (best is None or t > best):
            best, text = t, str(value)
    return text


def _stamp(value) -> str:
    """The page's one time form for words, "MM-DD HH:MM" (W28; as curation_coverage's); the raw value when it cannot
    be read. `asOf` in the value stays raw."""
    t = _parse(value)
    return t.strftime("%m-%d %H:%M") if t else str(value)


def run(inputs) -> list[dict]:
    slug = inputs.slug
    hot = int(inputs.parameters.get("hot_days", 7))
    cold = int(inputs.parameters.get("cold_days", 365))
    runs = inputs.ods.filesystem_walk_runs(slug, limit=2)
    if not runs:
        why = "no walk has kept per-file rows for this file system yet"
        return [_absent(slug, why, "no walk yet"), _absent(slug, why, "no walk yet", ACCESS)]
    walk = runs[0]
    at = _parse(walk["run_id"])
    if at is None:
        why = f"the walk's time could not be read ({walk['run_id']}), so no age can be taken"
        return [_absent(slug, why, "walk time unreadable"), _absent(slug, why, "walk time unreadable", ACCESS)]
    rows = inputs.ods.filesystem_walk_files(slug, walk["run_id"])

    def age(text) -> float | None:
        t = _parse(text)
        return max(0.0, (at - t).total_seconds() / 86400.0) if t else None

    common = {"asOf": walk["run_id"], "Hot Days": hot, "Cold Days": cold, "Files Walked": len(rows),
              "Bytes Walked": sum(int(r.get("size_bytes") or 0) for r in rows)}
    mod = [(a, int(r.get("size_bytes") or 0)) for r in rows if (a := age(r.get("modified_at"))) is not None]
    no_mtime = len(rows) - len(mod)
    out = []
    if not rows:
        out.append({"scope": slug, "state": "nothing_found", "value": {**common, "basis": MODIFY_BASIS},
                    "summary": "the walk found no files"})
    elif not mod:
        out.append(_absent(slug, f"no file on the walk of {_stamp(walk['run_id'])} has a modified time", "no modified times"))
    else:
        v = {**common, **_bands(mod, hot, cold), "Files Without A Modified Time": no_mtime,
             "Newest Modified": _newest(r.get("modified_at") for r in rows), "basis": MODIFY_BASIS}
        out.append({"scope": slug, "state": "measured", "value": v,
                    "summary": (f"{_n(v['Hot Files'], 'file')} modified within {hot} days; {v['Cold Files']:,} not "
                                f"modified for over {cold} days ({v['Cold Bytes']:,} bytes) "
                                f"on the walk of {_stamp(walk['run_id'])}"
                                + (f"; {no_mtime:,} without a modified time" if no_mtime else ""))})
    out.append(_access(slug, walk, runs[1] if len(runs) > 1 else None, rows, age, hot, cold, common, inputs))
    return out


def _own_reads(inputs, slug, walk, previous):
    """(the times Resource Explorer began reading this file system's files between the previous walk and this one, why
    they could not be read or None). A read that cannot be made is said, never taken as "there were none"."""
    read = getattr(inputs.ods, "filesystem_own_reads", None)
    if read is None:
        return [], "this host does not offer the read"
    try:
        runs = read(slug, previous["run_id"] if previous is not None else "")
    except Exception as exc:  # noqa: BLE001 -- any failure of the read is said, not an empty answer
        return [], str(exc) or exc.__class__.__name__
    at = _parse(walk["run_id"])
    times = []
    for r in runs:
        # a profile run is recorded at its start; the narrative and data-class runs at their end, and keep `started_at`.
        # Without a start, the time it was recorded is all that is known (a later bound: reads before it are not claimed).
        begun = _parse(r.get("started_at")) or _parse(r.get("surveyed_at"))
        if begun is not None and (at is None or begun <= at):     # a run that began after this walk cannot be in what it saw
            times.append(begun)
    return times, None


def _first_own_read(walk, previous, own_reads=()) -> datetime | None:
    """The earliest time Resource Explorer itself opened this file system's files that the per-file rows do not already
    attribute: the earliest of this walk's own start when it hashed and no earlier walk kept rows to say which files (so
    the previous-walk rule has nothing to read), and the start of each profile, narrative or data-class run since the
    previous walk (`own_reads`, from the library's `filesystem_own_reads`). None when there is neither."""
    firsts = list(own_reads)
    if previous is None and int(walk.get("hashed") or 0) > 0:
        firsts.append(_parse(walk["run_id"]))
    firsts = [t for t in firsts if t is not None]
    return min(firsts) if firsts else None


def _access(slug, walk, previous, rows, age, hot, cold, common, inputs) -> dict:
    if not rows:
        return {"scope": slug, "state": "nothing_found", "measure": ACCESS, "value": {**common, "basis": ACCESS_BASIS},
                "summary": "the walk found no files"}
    timed = [r for r in rows if r.get("accessed_at")]
    if not timed and all(r.get("mode_octal") == NOT_REPORTED for r in rows):
        # An object store keeps no access time at all, so this is not a walk that predates RE keeping them (W46).
        return _absent(slug, f"the walk of {_stamp(walk['run_id'])} read an object store: {NO_ATIME_WORDS}",
                       f"{NO_ATIME_WORDS}", ACCESS)
    if not timed:
        return _absent(slug, f"access times not recorded on this walk ({_stamp(walk['run_id'])}): it was walked before "
                             "Resource Explorer kept them, so which files were read cannot be told",
                       "access times not recorded on this walk", ACCESS)
    mount = _mount(inputs, slug, walk["run_id"])
    faked = _not_measured_here(mount, "access times")
    if faked:
        summary, why = faked
        return {"scope": slug, "state": "not_established", "measure": ACCESS,
                "reason": f"the walk of {_stamp(walk['run_id'])}: {why}", "summary": summary}
    if not any((r.get("accessed_at") or "") > (r.get("modified_at") or "") for r in timed):
        return _absent(slug, "access times not recorded on this mount: no file's access time is later than its "
                             "modification time, which is what a mount with access-time updates off shows; a tree "
                             "nobody read since writing it would look the same, so which files are read cannot be told",
                       "access times not recorded on this mount", ACCESS)
    ours: set[str] = set()
    own_times, own_unread = _own_reads(inputs, slug, walk, previous)
    first_read = _first_own_read(walk, previous, own_times)
    if first_read is not None:
        ours = {r["file_path"] for r in timed if (_parse(r.get("accessed_at")) or datetime.min) >= first_read}
    if previous is not None:
        hashed_then = {r["file_path"] for r in inputs.ods.filesystem_walk_files(slug, previous["run_id"])
                       if r.get("hash_state") == "hashed"}
        ours |= {r["file_path"] for r in timed
                 if r["file_path"] in hashed_then and (r.get("accessed_at") or "") >= previous["run_id"]}
    pairs = [(a, int(r.get("size_bytes") or 0)) for r in timed
             if r["file_path"] not in ours and (a := age(r.get("accessed_at"))) is not None]
    v = {**common, **_bands(pairs, hot, cold), "Files Without An Access Time": len(rows) - len(timed),
         "Access Possibly Resource Explorer's Own Read": len(ours), "Mount Type": _mount_type(mount),
         "basis": ACCESS_BASIS}
    newest = _newest(r.get("accessed_at") for r in timed if r["file_path"] not in ours)
    if newest:
        # The newest read counted: one that may be Resource Explorer's own is not a read of anyone's.
        v["Newest Access"] = newest
    caveat = (f"; {len(ours):,} last read possibly by Resource Explorer's own reads (its walk, profiles, narrative files or data-class matches), not counted" if ours else "")
    if own_unread:
        # not "no own reads": the read failed, so profile, narrative and data-class reads are not separated here
        caveat += (f"; Resource Explorer's own reads could not be read ({own_unread}), so reads by its profiles, narrative "
                   "files and data-class matches are not separated")
    caveat += _mount_caveat(mount)
    return {"scope": slug, "state": "measured", "measure": ACCESS, "value": v,
            "summary": (f"{_n(v['Hot Files'], 'file')} read within {hot} days; {v['Cold Files']:,} not read for over "
                        f"{cold} days on the walk of {_stamp(walk['run_id'])}{caveat}")}
