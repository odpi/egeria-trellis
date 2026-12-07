"""Which of a walk's content hashes may be published as Egeria FingerprintAnnotations, and which may not, and why.

The walk hashes files only when asked to (`walk_extensions.ContentWork(hash=True)`: SHA-256, under a size limit and a run
budget; secret-named files, links and multipart objects are never hashed); the default walk hashes nothing (T71-3a).
Nothing here hashes anything: it reads the hashes the newest walk THAT KEPT HASHES kept (`filesystem_walk_files`) and
sorts them. When that walk is older than the newest walk, the press says which walk the hashes come from, and a file
the newest walk sees changed (its size or modified time differs) or gone is refused as stale.

A hash is publishable when all of these hold:

1. the row says `hashed` and its value is a SHA-256 hex digest. An object store's walk keeps the source's ETag
   (`etag:<md5>`) in the same column with the same state; that is the store's checksum, not a SHA-256 of the content,
   and is never published (`ETAG_PREFIX`, and the walk's own recorded algorithm when it is not SHA-256);
2. the file was not modified after the walk's own time (`run_id`): its hash would be older than the file ("hash older
   than the file"). The walk's stat is taken before the hash, so a change between the two cannot be seen from the row;
   the annotation's basis says so;
3. the file is a data file (the walk's data-file extensions): Egeria catalogues data files only, as DataFile elements,
   and a fingerprint is attached to the file's own DataFile element, never to a path;
4. that DataFile element exists in Egeria (looked up by the publisher, `EgeriaFileSystemSurveyor.publish_fingerprints`).

Counts of each refusal are kept; the paths stay in Resource Explorer.
"""
from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import PurePosixPath

#: What an object store's walk keeps in place of a content hash.
ETAG_PREFIX = "etag:"
SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")
ALGORITHM = "SHA-256"
#: The most fingerprints one press creates (the Architect's ruling): a second press continues where this one stopped.
MAX_PER_PRESS = 1000

# Refusal reasons, as the press says them (counts only).
NOT_SHA256 = "not a SHA-256 of the content (an object store's checksum)"
STALE = "hash older than the file"
NOT_DATA_FILE = "not a data file: only data files are cataloged in Egeria"
NO_DATA_FILE = "no data-file entry in Egeria"
NOT_CHECKED = "the data-file entry could not be looked up"
OVER_CAP = "over this press's limit: the next press sends them"
#: Past the files this press creates (MAX_PER_PRESS), no look-up is made in Egeria: counted, and the next press continues.
NOT_LOOKED = "not looked at this press: the next press looks them up"
STALE_SINCE = "changed or gone since the walk that hashed it"
#: Said when walks exist but none kept a content hash (the default walk keeps none).
NO_HASH_WALK = ("no walk has kept content hashes yet: a hash pass (Assessment) takes them; "
                "the newest walk read file names, sizes and times only")

BASIS = ("the SHA-256 of the file's content, read by Resource Explorer's walk at the walk's time; the walk's stat of "
         "the file comes first, so a change between the stat and the read cannot be seen from the walk")


def _as_time(value) -> datetime | None:
    """A stored time as a naive UTC datetime, or None when it cannot be read."""
    try:
        t = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return t.astimezone(UTC).replace(tzinfo=None) if t.tzinfo is not None else t


def _data_extensions() -> dict[str, str]:
    from resource_explorer.surveyors.sub_surveyors.data_profiler import _DATA_EXTENSIONS

    return _DATA_EXTENSIONS


def _walk_algorithm(registry, slug: str, run_id: str) -> str:
    """The hash algorithm the walk recorded for itself ('' when its survey row is not found)."""
    for row in registry.list_filesystem_surveys(slug):
        sd = row.get("survey_data") or {}
        ext = sd.get("walk_extensions") if isinstance(sd, dict) else None
        if isinstance(ext, dict) and (ext.get("run_id") or sd.get("surveyed_at")) == run_id:
            return str((ext.get("hashing") or {}).get("algorithm") or "")
    return ""


def candidates(registry, slug: str) -> dict:
    """The hashes of the newest walk THAT KEPT HASHES, sorted: {run_id (that walk), newest_run_id, older_than_newest,
    state, files: [{path, fingerprint}], refused: {reason: count}, refused_paths: {reason: [path, ...]} (RE only, first
    20 each)}. `state` is "no_walk" when no walk kept rows, "no_hashes" when walks exist but none kept a hash,
    "unreadable" when the hash walk's time cannot be read, else "read". `files` is in path order, so a capped press and
    the next one walk the same list. When the hash walk is older than the newest walk, a file whose size or modified
    time differs in the newest walk, or that it no longer sees, is refused as `STALE_SINCE`."""
    runs = registry.list_filesystem_walk_runs(slug)
    if not runs:
        return {"run_id": "", "newest_run_id": "", "older_than_newest": False, "state": "no_walk", "files": [],
                "refused": {}, "refused_paths": {}}
    newest_id = str(runs[0]["run_id"])
    kept = next((r for r in runs if int(r.get("hashed") or 0) > 0), None)
    if kept is None:
        return {"run_id": newest_id, "newest_run_id": newest_id, "older_than_newest": False, "state": "no_hashes",
                "files": [], "refused": {}, "refused_paths": {}}
    run_id = str(kept["run_id"])
    older = run_id != newest_id
    head = {"newest_run_id": newest_id, "older_than_newest": older}
    at = _as_time(run_id)
    if at is None:
        return {"run_id": run_id, **head, "state": "unreadable", "files": [], "refused": {}, "refused_paths": {}}
    walk_algorithm = _walk_algorithm(registry, slug, run_id)
    ext = _data_extensions()
    files, refused, paths = [], {}, {}
    now_seen = ({str(r["file_path"]): r for r in registry.list_filesystem_walk_files(slug, newest_id)} if older else {})

    def refuse(reason: str, path: str) -> None:
        refused[reason] = refused.get(reason, 0) + 1
        kept = paths.setdefault(reason, [])
        if len(kept) < 20:
            kept.append(path)

    for row in registry.list_filesystem_walk_files(slug, run_id):
        if row.get("hash_state") != "hashed":
            continue
        path, value = str(row["file_path"]), str(row.get("content_hash") or "").strip().lower()
        if value.startswith(ETAG_PREFIX) or (walk_algorithm and walk_algorithm != ALGORITHM) or not SHA256_HEX.match(value):
            refuse(NOT_SHA256, path)
            continue
        modified = _as_time(row.get("modified_at"))
        if modified is not None and modified > at:
            refuse(STALE, path)
            continue
        if older:
            seen = now_seen.get(path)
            if seen is None or seen.get("size_bytes") != row.get("size_bytes") or \
                    (seen.get("modified_at") or "") != (row.get("modified_at") or ""):
                refuse(STALE_SINCE, path)
                continue
        if PurePosixPath(path).suffix.lstrip(".").lower() not in ext:
            refuse(NOT_DATA_FILE, path)
            continue
        files.append({"path": path, "fingerprint": value})
    return {"run_id": run_id, **head, "state": "read", "files": files, "refused": refused, "refused_paths": paths}


def words(proof: dict) -> str:
    """The press's own sentence: what was added, what was already there, and every count not sent, with why."""
    if proof.get("state") == "no_hashes":
        return NO_HASH_WALK
    parts = []
    if proof.get("older_than_newest"):
        parts.append(f"hashes from the walk of {str(proof.get('run_id') or '')[:10]}; the newest walk "
                     f"({str(proof.get('newest_run_id') or '')[:10]}) kept none")
    added, held = int(proof.get("added") or 0), int(proof.get("already_in_egeria") or 0)
    parts.append(f"{added:,} fingerprint{'' if added == 1 else 's'} added" if added else "no fingerprint added")
    if held:
        parts.append(f"{held:,} already in Egeria")
    for reason, n in (proof.get("not_sent") or {}).items():
        if reason == NO_DATA_FILE:
            parts.append(f"{n:,} hashed data file{'' if n == 1 else 's'} {'has' if n == 1 else 'have'} no data-file "
                         "entry in Egeria; only data files are cataloged")
        else:
            parts.append(f"{n:,} not sent: {reason}")
    return " · ".join(parts)
