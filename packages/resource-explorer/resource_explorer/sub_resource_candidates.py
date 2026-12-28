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

* **Size** (W2b part 6): a folder holding at least `SHARE_MIN` of the bytes, the outer one of a nest (a folder's share
  includes what is inside it). A folder holding `WRAPPER_SHARE` or more is nearly the whole resource, so what is inside it
  is looked at instead (`heavy_folders`).

Shown on Discovery as "Suggested as resources of their own" (`section`): single folders, at most `SHOWN` before "more",
those with two signals first, then a marker or a layout, then size alone, larger first. A cluster is one line with no
press and is not one of the `SHOWN`. Analysis keeps a one-line pointer (`pointer`).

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

# On screen these are "folders suggested as resources of their own": "sub-resource" stays an internal word
# (wording-component-files-blueprint.test.mjs).
HEADING = "Suggested as resources of their own"
NO_WALK = "not listed yet: detail every file first"
NOT_YET = "not listed for the newest file detail yet: they are listed when it finishes, so detail every file again"
NOTHING = "no sub-folder looks like a resource of its own"
NOT_HERE = "layout recognition cannot run here: the layout ranking is not installed"
COULD_NOT_READ = "could not be read"
NOT_ONE_BY_ONE = "not offered one by one"
NO_SIZES = "folder sizes were not looked at for this file detail: detail every file again to suggest by size too"
PART_ONLY = "the file detail stopped at a limit, so shares are of the part it reached"
PART_LOOKED_AT = "the file detail stopped at a limit, so only the part it reached was looked at"

#: A folder holding at least this share of the resource's bytes is suggested for its size alone. A first value, to be
#: tuned on real file systems.
SHARE_MIN = 0.10
#: A folder holding this share or more is a wrapper round nearly the whole resource: what is inside it is looked at.
WRAPPER_SHARE = 0.90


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


# ── size ────────────────────────────────────────────────────────────────────────────────────────────────────────────

def folder_bytes(rows: list[dict]) -> tuple[Counter, int]:
    """(bytes under each folder at all depths, bytes in all), from the walk's rows; the root left out of the first."""
    size: Counter = Counter()
    total = 0
    for r in rows:
        n = int(r.get("size_bytes") or 0)
        total += n
        folder = _parent(str(r.get("file_path") or ""))
        if folder:
            size[folder] += n
            for a in _ancestors(folder):
                size[a] += n
    return size, total


def heavy_folders(size: Counter, total: int) -> list[dict]:
    """[{folder, bytes, share}] of the folders holding at least SHARE_MIN of the bytes, larger first: the outer one of a
    nest, except that a wrapper (WRAPPER_SHARE or more) gives way to the ones inside it when any qualifies."""
    if total <= 0:
        return []
    inside: dict[str, list[str]] = defaultdict(list)
    for f, n in size.items():
        if n / total >= SHARE_MIN:
            inside[_parent(f)].append(f)

    def pick(parent: str) -> list[str]:
        out: list[str] = []
        for f in inside.get(parent, []):
            deeper = pick(f) if size[f] / total >= WRAPPER_SHARE else []
            out += deeper or [f]
        return out

    return [{"folder": f, "bytes": size[f], "share": round(size[f] / total, 4)}
            for f in sorted(pick(""), key=lambda f: (-size[f], f))]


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


def _where(c: dict) -> str:
    """" under runs/*"; the top folder's own sub-folders are said in words, not as " under *"."""
    return {"": "", "*": " of the top folder"}.get(c["pattern"], f" under {c['pattern']}")


def cluster_words(c: dict) -> str:
    from resource_explorer.discovery_contents import fit_words

    n = c["count"]
    if c["signal"] == "layout":
        e = c["evidence"]
        if n == 1:
            return f'{c["examples"][0]} matches the layout "{e["profile_id"]}" ({fit_words(e["fit"])})'
        sampled = f", {e['sampled']} of {n} compared" if e["sampled"] < n else ""
        return f'{n:,} sub-folders{_where(c)} share the layout "{e["profile_id"]}" ({fit_words(e["fit"])}{sampled})'
    kind = c["evidence"]["kind"]
    names = ", ".join(c["evidence"]["markers"])
    if n == 1:
        return f"{c['examples'][0]} looks like {kind_one(kind)} ({names})"
    return f"{n:,} sub-folders{_where(c)} look like {kind} ({names})"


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
    size, all_bytes = folder_bytes(rows)
    for c in cs:
        if c["count"] == 1:
            c["bytes"] = size[c["members"][0]]              # orders the single folders; a cluster is not ordered by size
        if c["signal"] == "marker":                         # its members large enough to be suggested on their own
            c["heavy"] = {m: size[m] for m in c["members"] if all_bytes and size[m] / all_bytes >= SHARE_MIN}
    total = sum(c["count"] for c in cs)
    return {"clusters": cs, "candidates": total, "layouts": lay, "heavy": heavy_folders(size, all_bytes),
            "bytes": all_bytes,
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


def _size_words(h: dict) -> str:
    from resource_explorer.byte_format import format_bytes

    # Rounded first: 0.29 * 100 is 28.999..., which would read 28%.
    return f"holds {int(round(h['share'] * 100, 6))}% of the bytes ({format_bytes(int(h['bytes']))})"


def suggest(v: dict, made: set[str]) -> tuple[list[dict], list[dict]]:
    """(single folders, groups) to show, from a kept listing, less the folders already made resources (`made`).
    A folder: {locator, words, signals, bytes}; ordered two signals first, then a marker or layout, then size alone, larger
    first. Look-alikes sharing one layout stay one group however large each is (they are parts of one set); a folder of a
    marker group that is also heavy is suggested on its own and leaves its group. A folder is not suggested for its size
    alone inside one that is already suggested, and nothing inside a folder already made a resource is suggested."""
    total = int(v.get("bytes") or 0)

    def taken(folder: str) -> bool:
        return folder in made or any(a in made for a in _ancestors(folder))

    heavy = {h["folder"]: h for h in v.get("heavy") or [] if not taken(h["folder"])}
    found: dict[str, dict] = {}
    groups = []

    def add(folder: str, signal: str, why: str, size: int) -> None:
        h = {"bytes": size, "share": size / total} if total and size / total >= SHARE_MIN else None
        found[folder] = {"locator": folder, "signals": [signal] + (["size"] if h else []),
                         "words": f"{folder}: " + " · ".join([_size_words(h), why] if h else [why]),
                         "bytes": size}

    for kept in v.get("clusters") or []:
        # A made folder, and everything inside one: what is inside is that resource's own Discovery.
        c = _without(kept, {m for m in kept.get("members") or [] if taken(m)})
        if c is None:
            continue
        members = c.get("members") or []
        if c["count"] > 1 and c["signal"] == "layout":
            heavy = {f: h for f, h in heavy.items() if f not in members}
        elif kept["count"] > 1 and c["signal"] == "marker":
            # The group's marker names are every member's together, so only the kind is said for one of them.
            kind = f"looks like {kind_one(c['evidence']['kind'])}"
            own = {m: int(n) for m, n in (c.get("heavy") or {}).items() if m in members}
            for m, n in own.items():
                add(m, c["signal"], kind, n)
            c = _without(c, set(own))
            if c is None:
                continue
            if c["count"] == 1:
                add(c["members"][0], c["signal"], kind, 0)
                continue
        if c["count"] > 1:
            groups.append({**{k: c.get(k) for k in ("count", "pattern", "examples", "signal")},
                           "words": f"{c['words']}: {NOT_ONE_BY_ONE}"})
            continue
        folder = (c.get("members") or c.get("examples") or [""])[0]
        if folder:
            add(folder, c["signal"], c["words"].removeprefix(f"{folder} "), int(c.get("bytes") or 0))
    signalled = set(found)
    for f, h in heavy.items():
        if f not in found and not any(a in signalled for a in _ancestors(f)):
            found[f] = {"locator": f, "signals": ["size"], "words": f"{f}: {_size_words(h)}", "bytes": int(h["bytes"])}

    def rank(x: dict) -> int:
        return 0 if len(x["signals"]) > 1 else 2 if x["signals"] == ["size"] else 1

    return sorted(found.values(), key=lambda x: (rank(x), -x["bytes"], x["locator"])), groups


def _stopped_short(registry, slug: str, walk: str) -> bool:
    """Whether the walk these rows came from stopped at a limit (its shares are then of a part)."""
    from resource_explorer.surveyors.filesystem import walk_derived

    sd = walk_derived._newest_walk(registry, slug) or {}
    return str(sd.get("surveyed_at") or "")[:19] == str(walk)[:19] and bool((sd.get("walk_limits") or {}).get("capped"))


def section(registry, slug: str) -> dict:
    """Discovery's "Suggested as resources of their own": {"heading", "state", "words", "lines": [{locator, words, signals,
    bytes}], "more": [...], "groups": [{words, count, pattern, examples, signal}], "count", "note", "children"}. Never a
    silent zero. `locator` is the folder the "Make it a resource" press takes; a group has none. `children` are the folders
    already resources of their own, made from here (P1) or registered under their own path, said as such and not
    suggested again."""
    from resource_explorer import discovery_contents

    # The made ones show whatever the candidates' state (a folder made a resource stays listed under its parent).
    children = _children(registry, slug)
    out = {"heading": HEADING, "lines": [], "more": [], "groups": [], "note": "", "count": 0, "children": children}
    try:
        with registry._conn() as conn:
            newest = discovery_contents._newest_run_id(conn, registry._normalize_slug(slug))
        v = view(registry, slug)
        if newest is None:
            return {**out, "state": "no_walk", "words": NO_WALK}
        if not v or str(v.get("walk")) != str(newest):
            return {**out, "state": "not_yet", "words": NOT_YET}
        lines, groups = suggest(v, {c["locator"] for c in children})
        short = _stopped_short(registry, slug, str(newest))
    except Exception:
        log.warning("%s: could not read the possible sub-resources", slug, exc_info=True)
        return {**out, "state": "could_not_read", "words": COULD_NOT_READ}
    lay = v.get("layouts") or {}
    notes = [w for w in (lay.get("words"), f"from the first {MAX_ROWS:,} files only" if v.get("rows_capped") else "",
                         (PART_ONLY if v.get("heavy") else PART_LOOKED_AT) if short else "", NO_SIZES if "heavy" not in v else "") if w]
    n, g = len(lines), len(groups)
    words = " · ".join(w for w in (f"{n:,} folder{'s' if n != 1 else ''}" if n else "",
                                   f"{g:,} group{'s' if g != 1 else ''} of look-alikes" if g else "") if w)
    return {**out, "state": "listed" if words else "nothing_found", "words": words or NOTHING, "count": n,
            "lines": lines[:SHOWN], "more": lines[SHOWN:], "groups": groups, "note": "; ".join(notes)}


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
    """The folders already resources of their own, made from here (P1) or registered under their own path, each with the
    words to show. Never raises: a failed read is logged and lists none, and the candidates still show (the press asks
    again, and does not register one twice)."""
    from resource_explorer import sub_resources

    try:
        kids = sub_resources.children_view(registry, slug)
        fs = registry.get_filesystem(slug)
        separate = sub_resources.registered_inside(registry, fs) if fs else []
    except Exception:
        log.warning("%s: could not read its sub-resources", slug, exc_info=True)
        return []
    name = (fs.display_name if fs else "") or slug
    for k in kids:
        k["words"] = (f"{k['locator']}: {k['name']}" if k["found"] is not False
                      else f"{k['locator']}: {k['name']} · folder not found in {name}'s newest file detail")
    for r in separate:
        how = f"made from {r['part_of']}" if r["part_of"] else "registered under its own path"
        kids.append({**r, "found": None, "words": f"{r['locator']}: {r['name']} · {how}"})
    return kids


def pointer(registry, slug: str) -> dict | None:
    """Analysis's one line to Discovery, where the folders are suggested, or None when there are none (or none are listed yet)."""
    s = section(registry, slug)
    if s["state"] != "listed":
        return None
    return {"words": f"{s['heading']}: {s['words']}", "stage": "discovery"}
