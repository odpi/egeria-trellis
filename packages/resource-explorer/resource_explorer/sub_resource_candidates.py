"""P0 (sub-resources design, D-SUB-1..10): folders inside a file system that may be resources of their own, listed as
clusters from the newest walk's stored names. No file is opened; nothing is chosen or created (that is P1's press).

Two signals, one pass over the walk's per-file rows (`filesystem_walk_files`, paths relative to the root):

* **Markers** (`configdata/sub_resource_markers.yaml`): a folder at any depth holding a known name, such as
  `pyproject.toml`, `package.json`, `datapackage.json` or a `conf/base` folder. A folder with markers of several kinds is
  called by the first kind the config lists. A `.git` FOLDER is never walked (`local_filesystem_surveyor.IGNORE_DIRS`),
  so it cannot be a marker; a `.git` FILE (a submodule or worktree) is.
* **Layouts**: folders holding at least `LAYOUT_MIN_FILES` files, each ranked as if it were the root by the same ranking
  S8d uses (`fs_layout_suggest.step.rank`), and counted only at fit "some" or better. Folders are visited from the top
  down, largest first; a folder that is a candidate is not looked inside. Siblings are ranked as a group: a group of
  `SAMPLE_FROM` or more ranks a spread-out sample of `SAMPLE` members (the Gap 21 idea, D-SUB-9), and when every sampled
  member has the same best layout the whole group is one cluster. A folder whose own sub-folders are such a group is a
  container, not a candidate. At most `MAX_RANKED` folders are ranked; a capped listing says how many it ranked.

Rules: a candidate is never the root itself, never inside another candidate with the same marker (the outermost wins),
and nothing inside a marker candidate is ranked for a layout.

Clusters: layout candidates by (parent folder, layout), so 212 look-alike runs read "212 sub-folders under runs/* share
one layout (kedro)"; marker candidates by kind ("3 sub-folders look like code repositories (pyproject.toml)"). Each
cluster keeps its pattern, member count, up to `EXAMPLES` example paths and its evidence.

Kept as a step run (`STEP_KEY`), computed right after a walk keeps its rows (`walk_extensions.attach_extensions`) and
read back; never a silent zero: no walk, an older walk, nothing found, and a ranking that is not installed each say so.
"""
from __future__ import annotations

import bisect
import logging
import shutil
import tempfile
from collections import Counter, defaultdict
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path

log = logging.getLogger(__name__)

STEP_KEY = "fs_sub_resource_candidates"
MARKERS_YAML = Path(__file__).resolve().parent / "configdata" / "sub_resource_markers.yaml"

#: A folder is ranked for a layout only when it holds at least this many files (all depths below it).
LAYOUT_MIN_FILES = 10
#: Sibling groups this large are ranked from a sample ...
SAMPLE_FROM = 6
#: ... of this many members, spread out across the group.
SAMPLE = 5
#: At most this many folders are ranked for a layout per walk.
MAX_RANKED = 200
#: Layout fits that count as a candidate.
FITS = ("strong", "some")
#: Example paths kept per cluster.
EXAMPLES = 5
#: Cluster lines shown before "more".
SHOWN = 5
#: The walk rows read at most (the layout ranking's own cap, as S8d).
MAX_ROWS = 1_000_000

# On screen these are "folders that may be resources of their own": "sub-resource" stays an internal word
# (wording-component-files-blueprint.test.mjs).
HEADING = "Folders that may be resources of their own"
NO_WALK = "not listed yet: walk the folders first"
NOT_YET = "not listed for the newest walk yet: they are listed when a walk finishes, so walk the folders again"
NOTHING = "no sub-folder looks like a resource of its own"
NOT_HERE = "layout recognition cannot run here: the layout ranking is not installed"
COULD_NOT_READ = "could not be read"


# ── markers ─────────────────────────────────────────────────────────────────────────────────────────────────────────

@lru_cache(maxsize=1)
def markers() -> tuple[tuple[dict, ...], tuple[str, ...]]:
    """(markers, kinds in the order a folder is called by), from the config. `kind_one()` has each kind's singular."""
    import yaml

    doc = yaml.safe_load(MARKERS_YAML.read_text(encoding="utf-8")) or {}
    ms = tuple({"name": str(m["name"]), "match": str(m.get("match") or "file"), "kind": str(m["kind"])}
               for m in doc.get("markers") or [])
    kinds = tuple(str(k["name"]) for k in doc.get("kinds") or [])
    for m in ms:
        if m["kind"] not in kinds:
            raise ValueError(f"sub_resource_markers.yaml: marker {m['name']!r} has kind {m['kind']!r}, not in kinds")
        if m["match"] not in ("file", "path"):
            raise ValueError(f"sub_resource_markers.yaml: marker {m['name']!r} has match {m['match']!r}")
    return ms, kinds


def kind_one(kind: str) -> str:
    """A kind's singular ("a code repository"), from the config."""
    import yaml

    doc = yaml.safe_load(MARKERS_YAML.read_text(encoding="utf-8")) or {}
    return next((str(k.get("one") or kind) for k in doc.get("kinds") or [] if k.get("name") == kind), kind)


def _parent(path: str) -> str:
    return path.rsplit("/", 1)[0] if "/" in path else ""


def _ancestors(folder: str):
    """The folders above `folder`, nearest first, without the root."""
    while "/" in folder:
        folder = folder.rsplit("/", 1)[0]
        yield folder


def marker_folders(paths: list[str]) -> dict[str, dict]:
    """{folder: {"markers": [names], "kind": kind}} for every folder (never the root) holding a marker."""
    ms, kinds = markers()
    by_file = {m["name"]: m for m in ms if m["match"] == "file"}
    by_path = [m for m in ms if m["match"] == "path"]
    found: dict[str, set[str]] = defaultdict(set)
    for p in paths:
        name = p.rsplit("/", 1)[-1]
        if name in by_file:
            folder = _parent(p)
            if folder:
                found[folder].add(name)
        for m in by_path:
            needle = f"/{m['name']}/"
            at = f"/{p}".find(needle)
            if at > 0:                                   # at 0 the marker is at the root: the root is never a candidate
                found[p[:at - 1]].add(m["name"])
    kind_of = {m["name"]: m["kind"] for m in ms}
    out = {}
    for folder, names in found.items():
        ks = {kind_of[n] for n in names}
        out[folder] = {"markers": sorted(names), "kind": next(k for k in kinds if k in ks)}
    return out


def outermost(found: dict[str, dict]) -> dict[str, dict]:
    """Drop a folder inside another candidate holding one of the same markers: the outermost one wins."""
    keep = {}
    for folder, f in found.items():
        mine = set(f["markers"])
        if any(a in found and mine & set(found[a]["markers"]) for a in _ancestors(folder)):
            continue
        keep[folder] = f
    return keep


# ── layouts ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def _ranker():
    from resource_explorer import discovery_contents

    return discovery_contents._ranker()


def file_counts(paths: list[str]) -> Counter:
    """Files under each folder (all depths), the root left out."""
    n: Counter = Counter()
    for p in paths:
        folder = _parent(p)
        if folder:
            n[folder] += 1
            for a in _ancestors(folder):
                n[a] += 1
    return n


def spread(members: list[str], k: int = SAMPLE) -> list[str]:
    """k members spread across the group (first, last and evenly between), never the first k."""
    if len(members) <= k:
        return list(members)
    step = (len(members) - 1) / (k - 1)
    return [members[round(i * step)] for i in range(k)]


class _Layouts:
    """Ranks folders as if each were the root, from the sorted walk rows, within the cap."""

    def __init__(self, rows: list[dict], ranker, dirs: list[str], cap: int):
        self.rows = rows
        self.paths = [str(r.get("file_path") or "") for r in rows]
        self.rank, self.pathlist = ranker
        self.dirs, self.cap = dirs, cap
        self.ranked = 0
        self.work = Path(tempfile.mkdtemp(prefix="re-sub-resources-"))       # mode 0700, removed in close()

    def close(self):
        shutil.rmtree(self.work, ignore_errors=True)

    def best(self, folder: str) -> dict | None:
        """The folder's best layout at fit "some" or better, or None. Counts against the cap."""
        prefix = f"{folder}/"
        lo = bisect.bisect_left(self.paths, prefix)
        hi = bisect.bisect_left(self.paths, prefix[:-1] + "0")              # "0" sorts right after "/"
        subset = [{"file_path": self.paths[i][len(prefix):], "size_bytes": self.rows[i].get("size_bytes")}
                  for i in range(lo, hi)]
        self.ranked += 1
        listing = self.work / "paths.tsv"
        try:
            self.pathlist(subset, listing)
            s = (self.rank(listing, self.dirs).get("suggestions") or [None])[0]
        except ValueError:
            return None
        # P0 item 5: the floor and the profile's defining names, the same rule as Discovery's layout lines.
        from resource_explorer.discovery_contents import recognised

        best = recognised({"profile_id": s["profile_id"], "fit": s["fit"]} if s else None, [r["file_path"] for r in subset])
        return best if best and best["fit"] in FITS else None

    def left(self) -> int:
        return self.cap - self.ranked


def layout_candidates(rows: list[dict], skip: set[str], ranker, dirs: list[str], cap: int = MAX_RANKED) -> dict:
    """{"groups": [{parent, profile_id, fit, members, sampled}], "ranked", "eligible", "capped"}. Top-down from the root's
    sub-folders, largest first; nothing inside `skip` (marker candidates) or inside a layout candidate is visited."""
    L = _Layouts(rows, ranker, dirs, cap)
    counts = file_counts(L.paths)
    children: dict[str, list[str]] = defaultdict(list)
    for f, n in counts.items():
        if n >= LAYOUT_MIN_FILES:
            children[_parent(f)].append(f)
    for v in children.values():
        v.sort(key=lambda f: (-counts[f], f))
    eligible = sum(len(v) for v in children.values())

    def inside_skip(f: str) -> bool:
        return f in skip or any(a in skip for a in _ancestors(f))

    def alike_group(parent: str) -> dict | None:
        """The parent's sub-folders as one look-alike group, from a spread-out sample, or None."""
        members = sorted(f for f in children.get(parent, []) if not inside_skip(f))
        if len(members) < SAMPLE_FROM or L.left() < SAMPLE:
            return None
        sample = spread(members)
        bests = [L.best(f) for f in sample]
        ids = {(b or {}).get("profile_id") for b in bests}
        if None in ids or len(ids) != 1:
            return None
        fit = "strong" if all(b["fit"] == "strong" for b in bests) else "some"
        return {"parent": parent, "profile_id": ids.pop(), "fit": fit, "members": members, "sampled": len(sample)}

    groups: list[dict] = []
    capped = False
    seen: set[str] = set()                                # parents whose sub-folders were already tried as a group
    queue = [""]                                          # parents to look inside, top down
    try:
        while queue and L.left() > 0:
            parent = queue.pop(0)
            if parent not in seen:
                seen.add(parent)
                g = alike_group(parent)
                if g:
                    groups.append(g)
                    continue
            for f in children.get(parent, []):
                if inside_skip(f):
                    continue
                if L.left() <= 0:
                    capped = True
                    break
                b = L.best(f)
                if b:
                    if f not in seen:                     # a container of look-alikes is not itself a candidate
                        seen.add(f)
                        g = alike_group(f)
                        if g:
                            groups.append(g)
                            continue
                    groups.append({"parent": parent, "profile_id": b["profile_id"], "fit": b["fit"], "members": [f],
                                   "sampled": 1})
                else:
                    queue.append(f)
        capped = capped or bool(queue)
    finally:
        L.close()
    return {"groups": groups, "ranked": L.ranked, "eligible": eligible, "capped": capped}


# ── clusters ────────────────────────────────────────────────────────────────────────────────────────────────────────

def _pattern(members: list[str]) -> str:
    parents = {_parent(m) for m in members}
    if len(members) == 1:
        return members[0]
    if len(parents) == 1:
        p = parents.pop()
        return f"{p}/*" if p else "*"
    return ""


def _plural(n: int, one: str, many: str) -> str:
    return one if n == 1 else many


def cluster_words(c: dict) -> str:
    n = c["count"]
    if c["signal"] == "layout":
        e = c["evidence"]
        if n == 1:
            return f"{c['examples'][0]} looks like {e['profile_id']} ({e['fit']})"
        sampled = f", {e['sampled']} of {n} ranked" if e["sampled"] < n else ""
        where = f" under {c['pattern']}" if c["pattern"] else ""
        return f"{n:,} sub-folders{where} share one layout ({e['profile_id']}, {e['fit']}{sampled})"
    kind = c["evidence"]["kind"]
    names = ", ".join(c["evidence"]["markers"])
    if n == 1:
        return f"{c['examples'][0]} looks like {kind_one(kind)} ({names})"
    where = f" under {c['pattern']}" if c["pattern"] else ""
    return f"{n:,} sub-folders{where} look like {kind} ({names})"


def clusters(found: dict[str, dict], layouts: dict) -> list[dict]:
    """Marker candidates by kind, layout groups as they are; most members first."""
    out = []
    by_kind: dict[str, list[str]] = defaultdict(list)
    for folder, f in found.items():
        by_kind[f["kind"]].append(folder)
    for kind, members in by_kind.items():
        members.sort()
        names = sorted({n for m in members for n in found[m]["markers"]})
        out.append({"signal": "marker", "pattern": _pattern(members), "count": len(members), "members": members,
                    "examples": members[:EXAMPLES], "evidence": {"kind": kind, "markers": names}})
    merged: dict[tuple[str, str], dict] = {}
    for g in layouts.get("groups") or []:
        key = (g["parent"], g["profile_id"])
        if key in merged:
            m = merged[key]
            m["members"] = sorted(m["members"] + g["members"])
            m["sampled"] += g["sampled"]
            m["fit"] = "strong" if m["fit"] == g["fit"] == "strong" else "some"
        else:
            merged[key] = {**g, "members": list(g["members"])}
    for g in merged.values():
        members = g["members"]
        out.append({"signal": "layout", "pattern": _pattern(members), "count": len(members), "members": members,
                    "examples": spread(members, EXAMPLES), "evidence": {"profile_id": g["profile_id"], "fit": g["fit"],
                                                                         "sampled": g["sampled"]}})
    out.sort(key=lambda c: (-c["count"], c["signal"], c["pattern"] or c["examples"][0]))
    for c in out:
        c["words"] = cluster_words(c)
    return out


def listing(rows: list[dict], *, ranker=None, dirs: list[str] | None = None, cap: int = MAX_RANKED) -> dict:
    """{"clusters", "candidates", "layouts": {state, ranked, eligible, capped, words}, "words"} from walk rows only."""
    rows = sorted(rows, key=lambda r: str(r.get("file_path") or ""))
    paths = [str(r.get("file_path") or "") for r in rows]
    found = outermost(marker_folders(paths))
    ranker = ranker if ranker is not None else _ranker()
    if ranker is None:
        lay = {"state": "not_here", "groups": [], "ranked": 0, "eligible": 0, "capped": False, "words": NOT_HERE}
    else:
        lay = {"state": "measured", **layout_candidates(rows, set(found), ranker, dirs or [], cap)}
        lay["words"] = (f"ranked {lay['ranked']:,} of {lay['eligible']:,} folders, largest first; the rest were not "
                        "ranked" if lay["capped"] else "")
    cs = clusters(found, lay)
    lay.pop("groups", None)
    total = sum(c["count"] for c in cs)
    return {"clusters": cs, "candidates": total, "layouts": lay,
            "words": f"{total:,} folder{'s' if total != 1 else ''} that may be resources of their own" if cs else NOTHING}


# ── kept and read back ──────────────────────────────────────────────────────────────────────────────────────────────

def run(registry, slug: str, *, ranker=None) -> dict | None:
    """List the newest walk's candidates and keep them as a step run. None when no walk kept rows."""
    from resource_explorer import discovery_contents, layout_profile_choice

    got = discovery_contents._newest_walk(registry, slug)
    if not got:
        return None
    walk, rows = got
    capped_rows = len(rows) > MAX_ROWS
    result = {"walk": walk, "files": min(len(rows), MAX_ROWS), "rows_capped": capped_rows,
              **listing(rows[:MAX_ROWS], ranker=ranker, dirs=layout_profile_choice.profile_dirs())}
    registry.record_step_run(slug, STEP_KEY, datetime.now(UTC).isoformat(timespec="seconds"), entity_type="filesystem",
                             source="local", executor="local", metrics=result)
    return result


def after_walk(registry, slug: str) -> None:
    """Called once a walk has kept its rows. A failure is logged and leaves the section saying it is not listed yet."""
    try:
        run(registry, slug)
    except Exception:  # the walk stands; the section says the newest walk is not listed
        log.exception("%s: could not list the possible sub-resources", slug)


def view(registry, slug: str) -> dict | None:
    rows = registry.query_step_runs(slug=slug, step_key=STEP_KEY, entity_type="filesystem", limit=1)
    if not rows:
        return None
    m = rows[0].get("metrics") if isinstance(rows[0].get("metrics"), dict) else {}
    return {**m, "at": rows[0].get("surveyed_at")}


def section(registry, slug: str) -> dict:
    """Analysis's "Possible sub-resources": {"heading", "state", "words", "lines": [{words, count, pattern, examples,
    signal, locator}], "more": [...], "note", "children"}. Never a silent zero. `locator` is the folder of a single-folder
    line (the "Make it a resource" press), "" on a cluster; `children` are the folders already made resources of their
    own (P1), which are not listed as candidates again."""
    from resource_explorer import discovery_contents

    # The made ones show whatever the candidates' state (a folder made a resource stays listed under its parent).
    children = _children(registry, slug)
    out = {"heading": HEADING, "lines": [], "more": [], "note": "", "count": 0, "children": children}
    try:
        with registry._conn() as conn:
            newest = discovery_contents._newest_run_id(conn, registry._normalize_slug(slug))
        v = view(registry, slug)
    except Exception:
        log.warning("%s: could not read the possible sub-resources", slug, exc_info=True)
        return {**out, "state": "could_not_read", "words": COULD_NOT_READ}
    if newest is None:
        return {**out, "state": "no_walk", "words": NO_WALK}
    if not v or str(v.get("walk")) != str(newest):
        return {**out, "state": "not_yet", "words": NOT_YET}
    cs = v.get("clusters") or []
    # P1: a folder already made a resource of its own is not listed again; the made ones are listed apart
    # (`children`), and one whose folder is not in the newest walk says so, never dropped silently.
    made = {c["locator"] for c in children}
    cs = [c for c in (_without(c, made) for c in cs) if c]
    lines = [{**{k: c.get(k) for k in ("words", "count", "pattern", "examples", "signal")},
              # the folder a single-folder line names: the press makes it a resource ("Make it a resource")
              "locator": (c.get("members") or c.get("examples") or [""])[0] if c.get("count") == 1 else ""}
             for c in cs]
    lay = v.get("layouts") or {}
    notes = [w for w in (lay.get("words"), f"from the first {MAX_ROWS:,} files of the walk only"
                         if v.get("rows_capped") else "") if w]
    count = sum(int(c.get("count") or 0) for c in cs)
    words = (f"{count:,} folder{'s' if count != 1 else ''} that may be resources of their own" if cs else NOTHING) \
        if made else (v.get("words") or NOTHING)
    return {**out, "state": "listed" if cs else "nothing_found", "words": words,
            "count": count if made else int(v.get("candidates") or 0), "lines": lines[:SHOWN], "more": lines[SHOWN:],
            "note": "; ".join(notes)}


def _without(c: dict, made: set[str]) -> dict | None:
    """The cluster less the folders already made resources of their own, recounted and reworded; None when none is
    left. A cluster stored before P1 with no members list is kept as it was."""
    members = c.get("members")
    if not made or not members or not (set(members) & made):
        return c
    left = [m for m in members if m not in made]
    if not left:
        return None
    out = {**c, "members": left, "count": len(left), "pattern": _pattern(left),
           "examples": spread(left, EXAMPLES) if c.get("signal") == "layout" else left[:EXAMPLES]}
    out["words"] = cluster_words(out)
    return out


def _children(registry, slug: str) -> list[dict]:
    """The folders already made resources of their own (P1), each with the words to show. Never raises: a failed read
    is logged and lists none, and the candidates still show."""
    from resource_explorer import sub_resources

    try:
        kids = sub_resources.children_view(registry, slug)
        fs = registry.get_filesystem(slug)
    except Exception:
        log.warning("%s: could not read its sub-resources", slug, exc_info=True)
        return []
    name = (fs.display_name if fs else "") or slug
    for k in kids:
        k["words"] = (f"{k['locator']}: {k['name']}" if k["found"] is not False
                      else f"{k['locator']}: {k['name']} · folder not found in {name}'s newest walk")
    return kids


def hint(registry, slug: str) -> dict | None:
    """Discovery's one line, "N folders that may be resources of their own", or None when there are none (or none are listed yet)."""
    s = section(registry, slug)
    if s["state"] != "listed":
        return None
    return {"words": s["words"], "stage": "analysis"}
