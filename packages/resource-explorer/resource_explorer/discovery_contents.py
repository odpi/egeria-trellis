"""T71-8d: Discovery answers "what is in here?" from the newest walk's names, without reading any file.

One step, one read of the walk's stored per-file rows (names, sizes, folders: no content), two answers:

* **Kinds of content**: the files by kind (data, code, documents, media, other), by count and bytes, and the heaviest
  folders. Most of this was in the walk's own measures already (`walk_extensions.folder_measures`); here it is said as
  Discovery's answer rather than as a Scouting count.
* **Layout recognition, per sub-folder**: which known layout profiles the top folder and each notable sub-folder
  resemble, ranked from names by the same ranking the layout suggestions use (`fs_layout_suggest.step.rank`, pyegeria's
  `suggest`): "3 sub-folders look like python-package; 1 like kedro". A listing only: nothing is chosen, and no
  sub-folder becomes a resource of its own (that is a design question, not this step).

The result is kept as a step run (`STEP_KEY`), newest read back for the card; nothing is published. Never a silent zero:
no walk, a walk with no files, and a ranking that cannot run here each say so.
"""
from __future__ import annotations

import logging
import shutil
import tempfile
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path

log = logging.getLogger(__name__)

PRESS = "discovery-contents"

#: The step run the result is kept under (not the press's cost key, `press:discovery-contents`).
STEP_KEY = "fs_discovery_contents"
#: Notable sub-folders: the top-level folders holding at least this many files (or this share of all files) ...
MIN_FILES = 20
MIN_SHARE = 0.02
#: ... at most this many, most files first.
TOP_SUBFOLDERS = 8
#: Heaviest folders named.
HEAVIEST = 3
#: The walk rows read at most (the layout ranking's own cap).
MAX_ROWS = 1_000_000

CODE = {".py", ".pyi", ".ipynb", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".java", ".kt", ".scala", ".go", ".rs",
        ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".rb", ".php", ".swift", ".m", ".r", ".jl", ".lua", ".pl", ".sh",
        ".bash", ".zsh", ".ps1", ".sql", ".css", ".scss", ".vue", ".svelte", ".toml", ".cfg", ".ini", ".gradle"}
DOCUMENTS = {".md", ".rst", ".txt", ".adoc", ".pdf", ".doc", ".docx", ".odt", ".rtf", ".html", ".htm", ".tex",
             ".ppt", ".pptx", ".key", ".pages", ".epub"}
MEDIA = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".svg", ".webp", ".heic", ".ico", ".mp3", ".wav",
         ".flac", ".aac", ".ogg", ".m4a", ".mp4", ".mov", ".avi", ".mkv", ".webm"}
KIND_ORDER = ("data files", "code", "documents", "media", "other")

NO_WALK = "not looked at yet: walk the folders first"
NO_FILES = "the newest walk found no files"
NOT_HERE = "layout recognition cannot run here: the layout ranking is not installed"


def _data_extensions() -> set[str]:
    from resource_explorer.surveyors.filesystem.walk_extensions import _data_extensions as data

    return {e if e.startswith(".") else f".{e}" for e in data()}


def kind_of(path: str, data: set[str]) -> str:
    """The kind a file name says it is: by its extension only (no file is opened)."""
    ext = Path(path).suffix.lower()
    if ext in data:
        return "data files"
    if ext in CODE:
        return "code"
    if ext in DOCUMENTS:
        return "documents"
    if ext in MEDIA:
        return "media"
    return "other"


def kinds_of_content(rows: list[dict]) -> dict:
    """{"kinds": [{kind, files, bytes, share}], "heaviest": [{folder, files, bytes}]}, from names and sizes only."""
    data = _data_extensions()
    files: Counter = Counter()
    size: Counter = Counter()
    for r in rows:
        k = kind_of(str(r.get("file_path") or ""), data)
        files[k] += 1
        size[k] += int(r.get("size_bytes") or 0)
    total = sum(files.values()) or 1
    kinds = [{"kind": k, "files": files[k], "bytes": size[k], "share": round(files[k] / total, 3)}
             for k in KIND_ORDER if files[k]]
    from resource_explorer.surveyors.filesystem.walk_extensions import folder_measures

    heavy = [{"folder": f["path"], "files": f["files"], "bytes": f["bytes"]}
             for f in folder_measures([{"folder_path": str(r.get("folder_path") or ""),
                                        "size_bytes": r.get("size_bytes")} for r in rows])["largest_folders"][:HEAVIEST]]
    return {"kinds": kinds, "heaviest": heavy}


def _top(path: str) -> str:
    return path.split("/", 1)[0] if "/" in path else ""


def notable_subfolders(rows: list[dict]) -> list[tuple[str, int]]:
    """The top-level folders worth a look: (name, files), most files first, at most TOP_SUBFOLDERS."""
    counts: Counter = Counter(_top(str(r.get("file_path") or "")) for r in rows)
    counts.pop("", None)
    floor = max(MIN_FILES, int(len(rows) * MIN_SHARE))
    return sorted(((f, n) for f, n in counts.items() if n >= floor), key=lambda kv: (-kv[1], kv[0]))[:TOP_SUBFOLDERS]


def _ranker():
    """The layout ranking (fs_layout_suggest.step.rank) and its path-list writer, or None where it is not installed."""
    try:
        from fs_layout_conformance.step import _pathlist
        from fs_layout_suggest.step import rank
    except ImportError:
        return None
    return rank, _pathlist


def _best(ranked: dict) -> dict | None:
    s = (ranked.get("suggestions") or [None])[0]
    return None if not s else {"profile_id": s["profile_id"], "fit": s["fit"], "kind": s["kind"]}


def recognise(rows: list[dict], dirs: list[str], ranker=None) -> dict:
    """{"top": best or None, "subfolders": [{folder, files, best}], "state"}. Each folder's names are ranked as if that
    folder were the root. A folder whose names cannot be listed is said, never dropped."""
    ranker = ranker or _ranker()
    if ranker is None:
        return {"state": "not_here", "top": None, "subfolders": [], "words": NOT_HERE}
    rank, pathlist = ranker
    work = Path(tempfile.mkdtemp(prefix="re-discovery-contents-"))       # mode 0700, removed when this ends
    try:
        def best_of(subset: list[dict]) -> dict | None:
            listing = work / "paths.tsv"
            pathlist(subset, listing)
            return _best(rank(listing, dirs))

        top = best_of(rows)
        subs = []
        for folder, n in notable_subfolders(rows):
            prefix = f"{folder}/"
            subset = [{"file_path": str(r["file_path"])[len(prefix):], "size_bytes": r.get("size_bytes")}
                      for r in rows if str(r.get("file_path") or "").startswith(prefix)]
            try:
                subs.append({"folder": folder, "files": n, "best": best_of(subset)})
            except ValueError as exc:
                subs.append({"folder": folder, "files": n, "best": None, "error": str(exc)[:160]})
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return {"state": "measured", "top": top, "subfolders": subs, "words": layout_words(top, subs)}


def layout_words(top: dict | None, subs: list[dict]) -> str:
    """"the top folder looks like a; 3 sub-folders look like b; 1 like c; 2 like none of the profiles"."""
    parts = [f"the top folder looks like {top['profile_id']} ({top['fit']})" if top
             else "the top folder looks like none of the profiles"]
    by: dict[str, int] = defaultdict(int)
    for s in subs:
        by[(s["best"] or {}).get("profile_id") or ""] += 1
    first = True
    for pid, n in sorted(by.items(), key=lambda kv: (kv[0] == "", -kv[1], kv[0])):
        noun = f"{n} sub-folder{'s' if n != 1 else ''} " if first else f"{n} "
        verb = ("look" if n != 1 else "looks") if first else ""
        like = pid or "none of the profiles"
        parts.append(f"{noun}{verb + ' ' if verb else ''}like {like}")
        first = False
    if not subs:
        parts.append("no sub-folder holds enough files to look at on its own")
    return "; ".join(parts)


def _newest_run_id(conn, s: str) -> str | None:
    got = conn.execute("SELECT run_id FROM filesystem_walk_files WHERE filesystem_slug = ? "
                       "ORDER BY run_id DESC LIMIT 1", (s,)).fetchone()
    if not got:
        return None
    return got[0] if not hasattr(got, "keys") else got["run_id"]


def ready(registry, slug: str) -> bool:
    """Whether the step can run now: the same read `run` makes (a walk that kept per-file rows). The card offers the
    press only when this is true, so the press is never offered and then refused (the Reviewer's #1245 finding)."""
    try:
        with registry._conn() as conn:
            return _newest_run_id(conn, registry._normalize_slug(slug)) is not None
    except Exception:
        log.warning("%s: could not read whether a walk kept its rows", slug, exc_info=True)
        return False


def _newest_walk(registry, slug: str) -> tuple[str, list[dict]] | None:
    """(run_id, rows) of the newest walk that kept per-file rows: names, folders and sizes only."""
    s = registry._normalize_slug(slug)
    with registry._conn() as conn:
        run_id = _newest_run_id(conn, s)
        if run_id is None:
            return None
        rows = conn.execute("SELECT file_path, folder_path, size_bytes FROM filesystem_walk_files "
                            "WHERE filesystem_slug = ? AND run_id = ? ORDER BY file_path LIMIT ?",
                            (s, run_id, MAX_ROWS + 1)).fetchall()
    return str(run_id), [dict(r) if hasattr(r, "keys") else {"file_path": r[0], "folder_path": r[1], "size_bytes": r[2]}
                         for r in rows]


class NothingToRead(RuntimeError):
    """No walk has kept per-file rows for this file system yet."""


def run(registry, slug: str, *, ranker=None) -> dict:
    """Read the newest walk's names once, answer both questions, keep the answer as a step run. Opens no file."""
    from resource_explorer import layout_profile_choice

    got = _newest_walk(registry, slug)
    if not got:
        raise NothingToRead(f"Nothing to look at yet: {NO_WALK}.")
    run_id, rows = got
    capped = len(rows) > MAX_ROWS
    rows = rows[:MAX_ROWS]
    if not rows:
        result = {"walk": run_id, "files": 0, "kinds": [], "heaviest": [], "layouts": {"state": "nothing_found",
                  "top": None, "subfolders": [], "words": NO_FILES}, "words": NO_FILES}
    else:
        contents = kinds_of_content(rows)
        layouts = recognise(rows, layout_profile_choice.profile_dirs(), ranker)
        result = {"walk": run_id, "files": len(rows), "capped": capped, **contents, "layouts": layouts,
                  "words": f"{kinds_words(contents['kinds'])} · {layouts['words']}"}
    registry.record_step_run(slug, STEP_KEY, datetime.now(UTC).isoformat(timespec="seconds"),
                             entity_type="filesystem", source="local", executor="local", metrics=result)
    return result


def kinds_words(kinds: list[dict]) -> str:
    return ", ".join(f"{k['files']:,} {k['kind'] if k['files'] != 1 else k['kind'].rstrip('s')}" for k in kinds) or NO_FILES


def view(registry, slug: str) -> dict | None:
    """The newest kept answer, or None when the step has not run here."""
    rows = registry.query_step_runs(slug=slug, step_key=STEP_KEY, entity_type="filesystem", limit=1)
    if not rows:
        return None
    m = rows[0].get("metrics") if isinstance(rows[0].get("metrics"), dict) else {}
    return {**m, "at": rows[0].get("surveyed_at")}


def line_press(registry, slug: str) -> str:
    """The "not looked at yet" line's own press: "discovery-contents" when the step has not run and can run now, else ''."""
    try:
        return PRESS if ready(registry, slug) and not view(registry, slug) else ""
    except Exception:
        log.warning("%s: could not read whether to offer the kinds of content", slug, exc_info=True)
        return ""


def lines(registry, slug: str) -> list[str]:
    """Discovery's "what is in here?" lines for the card: kinds, heaviest folders, layouts; or the step's need."""
    from resource_explorer.byte_format import format_bytes

    try:
        v = view(registry, slug)
    except Exception:
        log.warning("%s: could not read the kinds of content", slug, exc_info=True)
        return ["kinds of content: could not be read"]
    if not v:
        return [f"kinds of content and layouts: {NO_WALK}" if not ready(registry, slug)
                else "kinds of content and layouts: not looked at yet"]
    out = [f"kinds of content: {kinds_words(v.get('kinds') or [])}"]
    if v.get("heaviest"):
        out.append("heaviest folders: " + ", ".join(f"{h['folder']} ({format_bytes(int(h['bytes'] or 0))})"
                                                    for h in v["heaviest"]))
    out.append(f"layouts: {(v.get('layouts') or {}).get('words') or NO_FILES}")
    if v.get("capped"):
        out.append(f"from the first {MAX_ROWS:,} files of the walk only")
    return out
