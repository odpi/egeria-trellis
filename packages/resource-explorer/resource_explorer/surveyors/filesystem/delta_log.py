"""Replay a Delta Lake table's JSON commit log: which Parquet parts the table holds now, and which it retired.

Pure: the caller passes the walk's relative paths and a function that reads one file's bytes (a mounted path or a
reach mechanism, whichever opened the files), so this module opens nothing itself and writes nothing.

The rules (said in the result's rules text, `RULES`):

1. Only the commit files `<table>/_delta_log/NNNNNNNNNNNNNNNNNNNN.json` (20 digits; version = the number) are read,
   in ascending version order. Checkpoints (`*.checkpoint*.parquet`), `_last_checkpoint`, `*.crc`, `_commits/` and
   any other file under `_delta_log/` are not.
2. A log that cannot be replayed is "not read", with one reason: "needs a checkpoint" (no version 0, and a checkpoint
   or `_last_checkpoint` is present), "commits missing" (no version 0 and no checkpoint, or a gap in the versions),
   "malformed commit <version>" (a line that is not a JSON object, or an add or remove without a string path, or a
   path that leaves the table folder), "unreadable" (the file could not be read), or "too large" (more than
   `MAX_LOG_BYTES` of commits).
3. One JSON action per line; blank lines are skipped. Only `add` and `remove` change a part: an add makes it live
   (again, after a remove), a remove retires it. Every other action (metaData, protocol, commitInfo, txn, cdc,
   domainMetadata ...) is ignored, and so are the files under `_change_data/`.
4. A path is URI-encoded and relative to the table folder: it is unquoted and normalised. A path with a scheme
   (`s3://...`, `file:/...`) is a part outside the table folder: counted apart, never matched to the walk.
5. A partition path (`year=2024/part-0.parquet`) is joined to the table folder as it is.
6. A part with a deletion vector is still live.
7. Live and retired are the log's, not the walk's. Parquet files the walk found under the table folder that no commit
   names are counted as "in no commit".
8. A table inside another table's folder is its own table: its files are not the outer table's.
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from pathlib import PurePosixPath
from urllib.parse import unquote

DELTA_LOG = "_delta_log"
CHANGE_DATA = "_change_data"
#: Commits read per table, in total; beyond it the log is "not read: too large".
MAX_LOG_BYTES = 64 * 1024 * 1024
COMMIT = re.compile(r"^(\d{20})\.json$")
CHECKPOINT = re.compile(r"^\d{20}\.checkpoint(\.\d+\.\d+)?\.parquet$")
SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")

NEEDS_CHECKPOINT = "needs a checkpoint"
COMMITS_MISSING = "commits missing"
UNREADABLE = "unreadable"
TOO_LARGE = "too large"

RULES = ("Delta Lake log: the JSON commit files only, in version order (no checkpoint is read; a log that needs one, "
         "misses a commit, holds a malformed line or is over 64 MiB is not read, and says why); add makes a part live, "
         "remove retires it; parts under _change_data are not counted; a part named by a full URI is counted apart as "
         "outside the table folder")


def table_folder(rel: str) -> str | None:
    """The table folder of a path under a `_delta_log/` folder ("" for a table at the root), else None."""
    parts = PurePosixPath(rel).parts
    if DELTA_LOG not in parts[:-1]:
        return None
    i = len(parts) - 1 - list(reversed(parts[:-1])).index(DELTA_LOG) - 1   # the innermost _delta_log above the file
    return "/".join(parts[:i])


def tables_of(paths: Iterable[str]) -> set[str]:
    """Every table folder the walk shows: a folder holding a `_delta_log/` with at least one JSON commit file."""
    out = set()
    for rel in paths:
        t = table_folder(rel)
        if t is not None and PurePosixPath(rel).parent.name == DELTA_LOG and rel.lower().endswith(".json"):
            out.add(t)
    return out


def _under(rel: str, folder: str) -> bool:
    return folder == "" or rel == folder or rel.startswith(folder + "/")


def owner_table(rel: str, tables: set[str]) -> str | None:
    """The innermost table whose folder holds `rel` (rule 8), or None."""
    best = None
    for t in tables:
        if _under(rel, t) and (best is None or len(t) > len(best)):
            best = t
    return best


def _join(table: str, rel: str) -> str:
    return f"{table}/{rel}" if table else rel


def _is_table_part(rel: str, table: str) -> bool:
    """A Parquet data file of `table`: not in its log, not change data."""
    inner = PurePosixPath(rel[len(table) + 1:] if table else rel).parts
    return (rel.lower().endswith(".parquet") and DELTA_LOG not in inner[:-1] and CHANGE_DATA not in inner[:-1])


def as_found_parts(paths: Iterable[str], tables: set[str]) -> dict[str, int]:
    """Per table, the Parquet parts the walk found under its folder (the count when the log is not read)."""
    out = {t: 0 for t in tables}
    for rel in paths:
        t = owner_table(rel, tables)
        if t is not None and _is_table_part(rel, t):
            out[t] += 1
    return out


def _normalise(path: str) -> str | None:
    """A relative part path, unquoted and normalised; None when it leaves the table folder."""
    p = PurePosixPath(unquote(path))
    if p.is_absolute() or ".." in p.parts:
        return None
    return str(p)


def replay(table: str, paths: list[str], read: Callable[[str], bytes | None], *, tables: set[str] | None = None,
           max_bytes: int = MAX_LOG_BYTES) -> dict:
    """Replay one table's log. Returns {"read": bool, "reason", "live", "retired", "outside", "uncommitted",
    "as_found"}; counts only. When the log is not read, live is the as-found count and the others are 0."""
    tables = tables if tables is not None else {table}
    log_dir = _join(table, DELTA_LOG)
    in_log = [r for r in paths if str(PurePosixPath(r).parent) == log_dir or (table == "" and
                                                                             str(PurePosixPath(r).parent) == DELTA_LOG)]
    names = {PurePosixPath(r).name: r for r in in_log}
    versions = sorted((int(m.group(1)), r) for n, r in names.items() if (m := COMMIT.match(n)))
    parts = [r for r in paths if owner_table(r, tables) == table and _is_table_part(r, table)]
    found = len(parts)

    def not_read(reason: str) -> dict:
        return {"read": False, "reason": reason, "live": found, "retired": 0, "outside": 0, "uncommitted": 0,
                "as_found": found}

    has_checkpoint = "_last_checkpoint" in names or any(CHECKPOINT.match(n) for n in names)
    if not versions or versions[0][0] != 0:
        return not_read(NEEDS_CHECKPOINT if has_checkpoint else COMMITS_MISSING)
    if any(b[0] != a[0] + 1 for a, b in zip(versions, versions[1:])):
        return not_read(COMMITS_MISSING)

    state: dict[str, bool] = {}       # relative part path -> live
    outside: dict[str, bool] = {}     # full-URI part -> live
    total = 0
    for version, rel in versions:
        data = read(rel)
        if data is None:
            return not_read(UNREADABLE)
        total += len(data)
        if total > max_bytes:
            return not_read(TOO_LARGE)
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            return not_read(f"malformed commit {version}")
        for line in text.splitlines():
            if not line.strip():
                continue
            try:
                action = json.loads(line)
            except json.JSONDecodeError:
                return not_read(f"malformed commit {version}")
            if not isinstance(action, dict):
                return not_read(f"malformed commit {version}")
            for kind, live in (("add", True), ("remove", False)):
                if kind not in action:
                    continue
                body = action[kind]
                path = body.get("path") if isinstance(body, dict) else None
                if not isinstance(path, str) or not path:
                    return not_read(f"malformed commit {version}")
                if SCHEME.match(path):
                    outside[path] = live
                    continue
                norm = _normalise(path)
                if norm is None:
                    return not_read(f"malformed commit {version}")
                if CHANGE_DATA in PurePosixPath(norm).parts[:-1]:
                    continue
                state[norm] = live
    named = {_join(table, p) for p in state}
    return {"read": True, "reason": "", "live": sum(state.values()), "retired": sum(not v for v in state.values()),
            "outside": sum(outside.values()), "uncommitted": sum(1 for r in parts if r not in named),
            "as_found": found}


def replay_all(paths: list[str], read: Callable[[str], bytes | None], *, max_bytes: int = MAX_LOG_BYTES) -> dict:
    """Every table the walk shows, replayed: {table folder: replay(...)}. The keys are paths: they stay in RE."""
    tables = tables_of(paths)
    return {t: replay(t, paths, read, tables=tables, max_bytes=max_bytes) for t in sorted(tables)}
