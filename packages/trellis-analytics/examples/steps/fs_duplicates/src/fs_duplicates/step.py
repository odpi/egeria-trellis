"""The code: `run(inputs) -> results`. It owns the measurement and its reasons, and nothing else.

From the newest walk run that hashed, of those whose per-file rows RE kept (the newest run when none did): files whose size and SHA-256 are the same are one content.
Two results, each for the whole file system and naming no file (a result can be published; the paths stay in
Resource Explorer):

- `fs_duplicates` (the step's own measure): sets of two or more files here with the same content, the copies beyond
  the first of each, and the bytes those copies take;
- `fs_duplicates_elsewhere`: files here whose content another registered file system's newest walk also holds.

Never a silent zero:
- no walk: ``not_established``;
- a walk after it that did not hash does not hide the hashes. A file whose size or time that later walk saw changed, or
  that it no longer found, is left out and counted ("Files Changed Since"), and the result says which walk it is from;
- no file hashed on any kept walk ("no hashes": hashing off, every file over the limit, ...): ``not_established``,
  naming why from the walk's own hash states;
- no other registered file system has hashed files: ``not_established`` for the cross-file-system measure;
- files the walk did not hash are counted on every result: a duplicate among them cannot be seen, and the result says
  how much it compared ("compared 120 of 2,400 files (5% of bytes)", its "Coverage").
Empty files all share one content and are never counted as duplicates; they are counted apart.
"""
from __future__ import annotations

from collections import Counter

ELSEWHERE = "fs_duplicates_elsewhere"
CAVEAT = ("the SHA-256 and size the walk kept for each file it hashed (plain files under the walk's hash limit with "
          "no secret-looking name); a file the walk did not hash is never compared")

#: The walk's hash states (walk_extensions), in words, for "why there are no hashes".
_WHY = {"hashing_off": "hashing off", "over_limit": "over the hash limit", "secret_name": "with a secret-looking name",
        "symlink": "linked", "unreadable": "unreadable", "over_budget": "not hashed: the run's hashing budget ran out",
        "not_a_file": "not a plain file", "not_attempted": "not attempted"}


#: Said when the walk did not hash because it was not asked to (the default walk, T71-3a): never "no duplicates".
NO_HASHES_YET = "not compared: no content hashes yet (Assessment)"


def _absent(scope: str, reason: str, words: str, measure: str = "", *, summary: str = "") -> dict:
    out = {"scope": scope, "state": "not_established", "reason": reason, "summary": summary or f"not measured · {words}"}
    return {**out, "measure": measure} if measure else out


def _n(count: int, one: str, many: str) -> str:
    return f"{count:,} {one if count == 1 else many}"


def _percent(part: int, whole: int) -> str:
    """"5%", "under 1%" (some, but less than one in a hundred), "100%" only when all; "-" when there is nothing to divide."""
    if whole <= 0:
        return "-"
    if part >= whole:
        return "100%"
    pct = 100.0 * part / whole
    return "under 1%" if 0 < pct < 1 else f"{min(99, round(pct))}%"


def coverage_words(hashed: list[dict], rows: list[dict]) -> str:
    """"compared 120 of 2,400 files (5% of bytes)": how much of the walk the comparison could see. A file the walk did
    not hash is never compared, so a capped hash pass says how little it covered rather than reading as the whole tree."""
    total = sum(int(r.get("size_bytes") or 0) for r in rows)
    seen = sum(int(r.get("size_bytes") or 0) for r in hashed)
    return f"compared {len(hashed):,} of {len(rows):,} files ({_percent(seen, total)} of bytes)"


def _not_hashed_words(states: Counter) -> str:
    return ", ".join(f"{n:,} {_WHY.get(s, s)}" for s, n in states.most_common() if s != "hashed")


def _current(hashed: list[dict], newest: list[dict], capped) -> list[dict]:
    """The hashed rows a later walk saw unchanged (size and modified time). One it did not list is gone, unless that walk
    may have stopped at a limit: then not listing it says nothing."""
    seen = {r["file_path"]: (r.get("size_bytes"), r.get("modified_at") or "") for r in newest}
    out = []
    for r in hashed:
        now = seen.get(r["file_path"])
        if now == (r.get("size_bytes"), r.get("modified_at") or "") or (now is None and capped != 0):
            out.append(r)
    return out


def run(inputs) -> list[dict]:
    slug = inputs.slug
    runs = inputs.ods.filesystem_walk_runs(slug, limit=6)
    if not runs:
        why = "no walk has kept per-file rows for this file system yet"
        return [_absent(slug, why, "no walk yet"), _absent(slug, why, "no walk yet", ELSEWHERE)]
    walk = next((r for r in runs if int(r.get("hashed") or 0)), runs[0])
    rows = inputs.ods.filesystem_walk_files(slug, walk["run_id"])
    states = Counter(r.get("hash_state") or "not_attempted" for r in rows)
    hashed = [r for r in rows if r.get("hash_state") == "hashed"]
    not_hashed = len(rows) - len(hashed)
    changed = 0
    if walk is not runs[0]:
        current = _current(hashed, inputs.ods.filesystem_walk_files(slug, runs[0]["run_id"]), runs[0].get("capped"))
        changed = len(hashed) - len(current)
        hashed = current
    if not hashed:
        why = (f"no file was hashed on the walk of {walk['run_id']}"
               + (f" ({_not_hashed_words(states)})" if rows else ": the walk found no files"))
        # W2b G-4: a walk that hashed none of its files says how much was compared ("compared 0 of 18,795 files"),
        # then why, never only "18,795 past the run's hashing budget".
        said = (NO_HASHES_YET if set(states) == {"hashing_off"} else
                f"not compared: {coverage_words([], rows)} · {_not_hashed_words(states)}") if rows else ""
        return [_absent(slug, why, "no hashes", summary=said), _absent(slug, why, "no hashes", ELSEWHERE, summary=said)]

    empty = sum(1 for r in hashed if not int(r.get("size_bytes") or 0))
    groups = Counter((r["content_hash"], int(r["size_bytes"])) for r in hashed if int(r.get("size_bytes") or 0))
    sets = {k: n for k, n in groups.items() if n > 1}
    copies = sum(n - 1 for n in sets.values())
    copy_bytes = sum(size * (n - 1) for (_, size), n in sets.items())
    coverage = coverage_words(hashed, rows)
    common = {"asOf": walk["run_id"], "Files Hashed": len(hashed), "Files Not Hashed": not_hashed,
              "Empty Files Not Compared": empty, "Files Walked": len(rows), "Coverage": coverage, "basis": CAVEAT}
    caveat = f"; {coverage}: {_n(not_hashed, 'file', 'files')} not hashed, so not compared" if not_hashed else ""
    if walk is not runs[0]:
        common = {**common, "Files Changed Since": changed}
        caveat += (f"; from the hashes of the walk of {str(walk['run_id'])[:16].replace('T', ' ')}, the last that hashed"
                   + (f"; {_n(changed, 'file', 'files')} changed or gone since, so not compared" if changed else ""))
    value = {**common, "Duplicate Sets": len(sets), "Files In Duplicate Sets": sum(sets.values()),
             "Redundant Files": copies, "Redundant Bytes": copy_bytes}
    if sets:
        here = {"scope": slug, "state": "measured", "value": value,
                "summary": (f"{_n(len(sets), 'set', 'sets')} of identical files: {_n(copies, 'copy', 'copies')} "
                            f"beyond the first take {copy_bytes:,} bytes{caveat}")}
    else:
        here = {"scope": slug, "state": "nothing_found", "value": value,
                "summary": f"no two of the {len(hashed):,} hashed files have the same content{caveat}"}
    return [here, _elsewhere(inputs, slug, walk, hashed, common, caveat)]


def _elsewhere(inputs, slug: str, walk: dict, hashed: list[dict], common: dict, caveat: str) -> dict:
    found = inputs.ods.filesystem_hash_matches(slug, walk["run_id"])
    compared = [p for p in found.get("peers") or [] if int(p.get("hashed") or 0)]
    if not compared:
        others = len(found.get("peers") or [])
        why = ("no other registered file system has a walk with per-file rows" if not others else
               f"none of the {others:,} other registered file systems has hashed files on a kept walk")
        return _absent(slug, why, "no other file system's hashes to compare with", ELSEWHERE)
    keys = {(m["content_hash"], int(m["size_bytes"])) for m in found.get("matches") or []}
    mine = [r for r in hashed if (r["content_hash"], int(r.get("size_bytes") or 0)) in keys]
    by_fs: Counter = Counter()
    for m in found.get("matches") or []:
        by_fs[m["filesystem_slug"]] += int(m["files"])
    value = {**common, "Files Also Elsewhere": len(mine), "Bytes Also Elsewhere": sum(int(r["size_bytes"]) for r in mine),
             "File Systems Compared": len(compared), "File Systems With Matches": len(by_fs),
             "Matches By File System": "; ".join(f"{fs}: {n:,} files" for fs, n in sorted(by_fs.items()))}
    if mine:
        return {"scope": slug, "state": "measured", "measure": ELSEWHERE, "value": value,
                "summary": (f"{_n(len(mine), 'file here has', 'files here have')} the same content as files in "
                            f"{_n(len(by_fs), 'other registered file system', 'other registered file systems')} "
                            f"({value['Matches By File System']}){caveat}")}
    return {"scope": slug, "state": "nothing_found", "measure": ELSEWHERE, "value": value,
            "summary": (f"no file here has the same content as a file in the {len(compared):,} other registered "
                        f"file system{'s' if len(compared) != 1 else ''} compared{caveat}")}
