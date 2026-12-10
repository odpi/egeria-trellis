"""The code: `run(inputs) -> results`. It owns the suggestion and its reasons, and nothing else.

From the newest walk run whose per-file rows RE kept: the NAMES of files, ranked against the layout profiles by
pyegeria.layout's `suggest` (named signals: manifest names, how much of the tree a profile's grammar explains, what the
profile applies to). No file is opened, no content is read, nothing is written into the tree, nothing is chosen: a
suggestion is applied only by the owner's own click. The names reach `suggest` through the same private, short-lived
path list the conformance step uses (`fs_layout_conformance.step`), removed when the run ends.

What is kept: up to `TOP` suggestions, in suggest's own order (a composition and the workspace precedence as it gives
them), each with its score as a plain word, its reasons and the profile ids one click would choose. Building blocks are
never offered, and the generic fallback is never offered as a fit. A profile at or below the fallback's score is not a
suggestion, whatever its place in suggest's order.

Profiles that are not pyegeria's shipped ones (trellis's own, and the install's own folder): ranked beside the shipped
ones when this pyegeria's `suggest` takes `search_dirs`; until then they are named under "Not Suggested Yet", never left
out in silence.

Never a silent zero (the result's state is the library's four; the words say which absence it is):
- no walk: ``not_established``, "not measured · suggest after a walk";
- a walk with no files: ``nothing_found``;
- a walk past `MAX_ROWS` files: ``not_established``, "not measured · too many files to read here", with the count;
- nothing scores above the fallback: ``nothing_found``, "no profile fits these names; generic hides build output only".
"""
from __future__ import annotations

import inspect
import json
import os
import shutil
import tempfile
import time
from pathlib import Path

from fs_layout_conformance.step import (
    MAX_ROWS,
    STALE_AFTER_SECONDS,
    WORK_DIR_ENV,
    _pathlist,
    profile_dirs,
)

#: Suggestions kept and shown.
TOP = 3
#: Folders this step makes are named with this prefix; a stale one (a killed worker) is removed at the next start.
WORK_PREFIX = "re-layout-suggest-"
#: A score as a word: at least this much is the word.
FIT_WORDS = ((0.6, "strong"), (0.3, "some"), (0.0, "weak"))
GENERIC = "generic-relevance"

BASIS = ("the names on the walk's per-file rows, ranked against the layout profiles by pyegeria.layout's suggest "
         "(manifest names, path grammar, what each profile applies to); no file is opened and no content is read")
SUGGESTED_FROM_NAMES = "suggested from names: nothing is chosen until you choose it"
NOTHING_FITS = "no profile fits these names; generic hides build output only"


def _absent(scope: str, reason: str, words: str) -> dict:
    return {"scope": scope, "state": "not_established", "reason": reason, "summary": f"not measured · {words}"}


def _work_base() -> Path:
    return Path(os.environ.get(WORK_DIR_ENV) or tempfile.gettempdir())


def sweep_stale(base: Path | None = None, now: float | None = None) -> int:
    """Remove this step's work folders left by a killed worker (its prefix, older than the conformance step's
    `STALE_AFTER_SECONDS`). Never touches a folder without the prefix."""
    base = base or _work_base()
    now = time.time() if now is None else now
    removed = 0
    try:
        entries = list(base.iterdir())
    except OSError:
        return 0
    for p in entries:
        if p.name.startswith(WORK_PREFIX) and p.is_dir() and not p.is_symlink():
            try:
                if now - p.stat().st_mtime > STALE_AFTER_SECONDS:
                    shutil.rmtree(p, ignore_errors=True)
                    removed += 1
            except OSError:
                continue
    return removed


def fit_word(score: float) -> str:
    for floor, word in FIT_WORDS:
        if score >= floor:
            return word
    return "weak"


def takes_search_dirs(fn) -> bool:
    """Does this pyegeria's `suggest` rank profiles from other folders (`search_dirs`, odpi/egeria-python#669)?"""
    try:
        return "search_dirs" in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False


def _source_of(entry, trellis_dir: Path) -> str:
    if entry.source == "shipped":
        return "shipped"
    return "trellis" if Path(entry.path).resolve().parent == trellis_dir else "yours"


def rank(listing: Path, dirs: list[str]) -> dict:
    """suggest's result over `listing`, reduced to what the card shows: {suggestions, fallback, not_suggested_yet,
    not_loaded, own_ranked}. Never raises for a profile it cannot load: that is listed with its reason."""
    from trellis_layout import TRELLIS_PROFILES_DIR
    from trellis_layout.recognizer.layout_profile import (
        ProfileError,
        available_profiles,
    )
    from trellis_layout.recognizer.suggest import EPSILON, suggest

    trellis_dir = Path(TRELLIS_PROFILES_DIR).resolve()
    own_ranked = bool(dirs) and takes_search_dirs(suggest)
    try:
        listed = available_profiles(dirs) if dirs else available_profiles()
    except (ProfileError, OSError):
        listed = available_profiles()
    source = {e.profile_id: _source_of(e, trellis_dir) for e in listed if e.ok}
    not_loaded = [{"profile_id": e.profile_id, "source": _source_of(e, trellis_dir), "reason": e.error or ""}
                  for e in listed if not e.ok and e.source != "shipped"]
    res = None
    if own_ranked:
        try:
            res = suggest(listing, top=len(source) + 1, search_dirs=dirs)
        except (ProfileError, OSError):
            own_ranked = False                 # a folder that cannot be read: the shipped profiles are still ranked
    if res is None:
        res = suggest(listing, top=len(source) + 1)
    rows = {r["profile_id"]: r for r in res["suggestions"]}
    comp = res.get("suggested_composition") or res.get("composition")
    out = []
    for pid in res["top"]:
        if len(out) >= TOP:
            break
        if comp is not None and pid == comp["profile"]:
            parts = [x for x in pid.split(",") if x]
            if comp["score"] <= EPSILON:
                continue
            out.append({"kind": "composition", "profile_id": pid, "choose": parts, "score": comp["score"],
                        "fit": fit_word(comp["score"]), "reasons": list(comp.get("reasons") or []),
                        "source": "shipped" if all(source.get(x) == "shipped" for x in parts) else "mixed",
                        "versions": {x: rows[x]["version"] for x in parts if x in rows}})
            continue
        r = rows.get(pid)
        if r is None or pid == GENERIC or r["score"] <= EPSILON:
            continue
        out.append({"kind": "profile", "profile_id": pid, "choose": [pid], "score": r["score"], "fit": fit_word(r["score"]),
                    "version": r.get("version", ""), "reasons": list(r.get("reasons") or []),
                    "source": source.get(pid, r.get("source", "shipped"))})
    generic = rows.get(GENERIC)
    fallback = None if out or generic is None else {
        "profile_id": GENERIC, "version": generic.get("version", ""), "words": NOTHING_FITS, "choose": [GENERIC]}
    not_yet = {} if own_ranked else {
        "yours": sorted(pid for pid, s in source.items() if s == "yours"),
        "trellis": sorted(pid for pid, s in source.items() if s == "trellis")}
    for x in res.get("not_loaded") or []:            # a pyegeria that ranks them says which did not load, too
        if not any(n["profile_id"] == x["profile_id"] for n in not_loaded):
            not_loaded.append({"profile_id": x["profile_id"], "source": x.get("source", ""), "reason": x.get("error", "")})
    return {"suggestions": out, "fallback": fallback, "own_ranked": own_ranked,
            "not_suggested_yet": {k: v for k, v in not_yet.items() if v}, "not_loaded": not_loaded,
            "sampled": (res.get("tree") or {}).get("sampled", False)}


def _summary(r: dict) -> str:
    if not r["suggestions"]:
        return NOTHING_FITS
    parts = [f"{s['profile_id']} ({s['fit']})" for s in r["suggestions"]]
    return "suggested from names: " + ", ".join(parts)


def run(inputs) -> list[dict]:
    slug = inputs.slug
    runs = inputs.ods.filesystem_walk_runs(slug, limit=1)
    if not runs:
        return [_absent(slug, "no walk has kept per-file rows for this file system yet", "suggest after a walk: no walk yet")]
    walk = runs[0]
    if not int(walk.get("files") or 0):
        return [{"scope": slug, "state": "nothing_found", "value": {"asOf": walk["run_id"], "Files Walked": 0, "basis": BASIS},
                 "summary": "the walk found no files, so there is nothing to suggest from"}]
    if int(walk["files"]) > MAX_ROWS:
        return [_absent(slug, f"the walk holds {int(walk['files']):,} files, more than the {MAX_ROWS:,} this step reads in one run",
                        f"too many files to read here ({int(walk['files']):,})")]
    rows = inputs.ods.filesystem_walk_files(slug, walk["run_id"])
    sweep_stale()
    base = _work_base()
    base.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=WORK_PREFIX, dir=base))      # mode 0700, unique to this run
    try:
        listing = work / "paths.tsv"
        try:
            _pathlist(rows, listing)
        except ValueError as exc:
            return [_absent(slug, f"the walk's rows could not be read as a path list: {exc}", "unreadable rows")]
        ranked = rank(listing, profile_dirs(inputs.ods))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    capped = walk.get("capped")
    value = {"asOf": walk["run_id"], "Files Walked": len(rows), "Walk Capped": {1: "yes", 0: "no"}.get(capped, "not recorded"),
             "Profiles Suggested": len(ranked["suggestions"]), "Suggestions": json.dumps(ranked["suggestions"], sort_keys=True),
             "Fallback": json.dumps(ranked["fallback"], sort_keys=True) if ranked["fallback"] else "",
             "Own Profiles Ranked": "yes" if ranked["own_ranked"] else "no",
             "Not Suggested Yet": json.dumps(ranked["not_suggested_yet"], sort_keys=True),
             "Not Loaded": json.dumps(ranked["not_loaded"], sort_keys=True),
             "Words": SUGGESTED_FROM_NAMES, "basis": BASIS}
    caveat = "; the walk was capped, so this is the walked part only" if capped == 1 else ""
    if not ranked["suggestions"]:
        return [{"scope": slug, "state": "nothing_found", "value": value, "summary": NOTHING_FITS + caveat}]
    return [{"scope": slug, "state": "measured", "value": value, "summary": _summary(ranked) + caveat}]
