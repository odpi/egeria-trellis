"""The code: `run(inputs) -> results`. It owns the measurement and its reasons, and nothing else.

From the newest walk run whose per-file rows RE kept: the NAMES and sizes of files, run through `trellis_layout`'s
recognizer for each layout profile the file system's owner chose. No file is opened, no content is read, nothing is
written into the tree. The paths go to the recognizer through a private temporary folder that is removed when the run
ends (the recognizer reads a path list); that folder holds names and sizes only.

Two kinds of chosen profile, never confused:

- a profile that declares conformance rules (a closed set, a required path): scored, with the rules that fired and a
  few example paths each (at most `FILE_CAP`, the rest counted);
  A layout that does not start at this folder is not scored: it is "not checked here" (`starts_elsewhere`), with the
  folders below where it does start;
- a profile that declares none: recognised only. Its recognition shares are reported; it is never "conformant" and has
  no score.

For drift between runs (RE layout L3), each checked profile's conformance and part findings (slimmed, at most
`MAX_KEPT_FINDINGS`) and its configuration record go to the host under `KEPT_VALUE_KEY`, only when the host says it
keeps them (`inputs.ods.keeps_layout_findings()` answers True: a host flag, not a registry read). The host keeps them in
Resource Explorer and takes the key out of the result before it is stored: they are never part of the stored or
published result.

Beside them, under the same key and the same rule, go the units each profile recognised (a campaign, a design point):
every component finding, for a profile that only recognises too, slimmed to `KEPT_UNIT_KEYS`.

Never a silent zero or a silent pass (the result's state is the library's four; the words say which absence it is):
- no profile chosen: ``not_established``, "not measured · no profile chosen", nothing measured;
- no walk: ``not_established``, "not measured · walk first";
- a walk with no files: ``nothing_found``;
- a walk past `MAX_ROWS` files: ``not_established``, "not measured · too many files to check here", with the count;
- a chosen profile that cannot be loaded, or rows the recognizer cannot read: that is said, by name, as "unreadable".
"""
from __future__ import annotations

import bisect
import json
import os
import shutil
import tempfile
import time
from pathlib import Path

#: The kind of resource-scope event that records an owner's choice of a layout profile (RE's registry).
CHOICE_KIND = "fs_layout_profile"
#: Example paths shown per rule; the rest are counted ("and N more").
FILE_CAP = 20
#: Rules shown per profile; the rest are counted.
RULE_CAP = 50
#: The most files this step checks in one run. Set from timed runs of the recognizer over synthetic trees (names only):
#: 1,000,000 files took about 14 s (bids-dataset) and 11 s (code-repo) and about 300 MB above the rows themselves; 2,000,000
#: took 29 s and 21 s and about 600 MB above them. The time is linear and is not the limit: the walk's rows are all read in one
#: go (every file system step does the same), so the limit is held at the largest size measured, with the doubling above it
#: left unmeasured on a real registry. Above it the answer is "not measured", with the count.
MAX_ROWS = 1_000_000
#: At most this many chosen profiles are run at once.
PROFILE_CAP = 5
#: What a run keeps per checked profile for drift between runs (RE layout L3): the conformance findings (and part
#: findings), at most this many; above it the run keeps none and says how many there were. Measured on real trees: at most
#: 91 conformance findings per profile (folder-level, not per file), about 15 KB.
MAX_KEPT_FINDINGS = 100_000
#: The finding keys kept: pyegeria.layout.findings.FINDING_KEYS, and what drift.diff reads to tell parts apart.
KEPT_KEYS = ("finding_id", "path", "kind", "status", "rule_id", "reason", "grain", "part_of")
#: The units kept per profile that ran, scored or recognised only: at most this many; above it the run keeps none and says
#: how many there were.
MAX_KEPT_UNITS = 100_000
#: What is kept of a unit: what it is, where, what it is part of, the rule that found it, and the values its name carries.
KEPT_UNIT_KEYS = ("finding_id", "path", "kind", "part_of", "rule_id", "yields", "tokens")
#: The state of a profile whose layout does not start at this folder: not judged, so no score and no findings.
NOT_HERE = "not_here"
NOT_HERE_WORDS = "this layout doesn't start at this folder"
#: Folders named where the layout does start; the rest are counted.
START_CAP = 20
#: The most folders tried for that. On made-up trees 2,000 took about 5 s; any beyond it are counted as not tried.
START_TRIES = 2_000
#: The value key that carries the kept findings to the host, which takes it out before anything is stored or published.
KEPT_VALUE_KEY = "Layout Findings"
#: Folders this step makes are named with this prefix; a stale one (a killed worker) is removed at the next start.
WORK_PREFIX = "re-layout-conformance-"
STALE_AFTER_SECONDS = 3600
#: Where the work folder is made: the worker's own temporary area unless RE_LAYOUT_WORK_DIR says otherwise.
WORK_DIR_ENV = "RE_LAYOUT_WORK_DIR"

BASIS = ("the names and sizes on the walk's per-file rows, checked against the chosen layout profiles' own rules "
         "(trellis-layout); no file is opened and no content is read")
NAME_AND_DEPTH_WORDS = "name and depth checks are unaffected by reach"
#: Said with every scored result: this is Resource Explorer's own check, which stays of the older layout model. Egeria's
#: survey of a folder layout specification (its 0583 model, eight violation types) is read in the layout comparison.
MODEL_WORDS = ("Resource Explorer's own check of the profile's rules, on file names and sizes; it is of the older "
               "layout model, not Egeria's folder layout specification survey, whose findings are in the layout "
               "comparison")


def _absent(scope: str, reason: str, words: str) -> dict:
    return {"scope": scope, "state": "not_established", "reason": reason, "summary": f"not measured · {words}"}


def chosen_profiles(events: list[dict]) -> list[str]:
    """The profile ids the owner has chosen: each locator's latest event of this kind, kept when it is a `set` of
    `chosen`. Sorted by id (the order the result reports them in)."""
    latest: dict[str, dict] = {}
    for e in sorted((e for e in events if e.get("kind") == CHOICE_KIND), key=lambda e: e.get("id") or 0):
        latest[str(e.get("locator") or "")] = e
    return sorted(loc for loc, e in latest.items() if loc and e.get("action") == "set" and e.get("choice") == "chosen")


def _work_base() -> Path:
    return Path(os.environ.get(WORK_DIR_ENV) or tempfile.gettempdir())


def sweep_stale(base: Path | None = None, now: float | None = None) -> int:
    """Remove work folders left by a killed worker: this step's prefix, older than `STALE_AFTER_SECONDS`. Returns how
    many were removed. Never touches a folder without the prefix."""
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


def _pathlist(rows: list[dict], target: Path) -> int:
    """Write `path<TAB>size`, sorted, one per line; returns the count. A duplicate path raises ValueError."""
    pairs = sorted((str(r["file_path"]), int(r.get("size_bytes") or 0)) for r in rows)
    for a, b in zip(pairs, pairs[1:]):
        if a[0] == b[0]:
            raise ValueError(f"the walk lists the path {a[0]!r} twice")
    with open(target, "w", encoding="utf-8", newline="\n") as fh:
        for path, size in pairs:
            if "\t" in path or "\n" in path or "\r" in path:
                raise ValueError("a path holds a tab or a line break, which the path list cannot carry")
            fh.write(f"{path}\t{size}\n")
    return len(pairs)


def _rules(findings: list[dict]) -> tuple[list[dict], int]:
    """The rules that fired, most findings first, each with at most FILE_CAP example paths; (rules shown, rules not shown)."""
    by: dict[tuple, list[str]] = {}
    for f in findings:
        by.setdefault((f.get("rule_id", ""), f.get("kind", ""), f.get("status", "")), []).append(str(f.get("path", "")))
    ordered = sorted(by.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    shown = []
    for (rule_id, kind, status), paths in ordered[:RULE_CAP]:
        paths = sorted(set(paths))
        shown.append({"rule_id": rule_id, "kind": kind, "status": status, "count": len(by[(rule_id, kind, status)]),
                      "examples": paths[:FILE_CAP], "more": max(0, len(paths) - FILE_CAP)})
    return shown, max(0, len(ordered) - RULE_CAP)


def host_keeps_findings(ods) -> bool:
    """Does the host keep the findings for drift and strip them from the result (RE layout L3)? Only an answer of exactly
    True; an older host (no such read), one that cannot say, or any other answer is no, and nothing is handed over."""
    read = getattr(ods, "keeps_layout_findings", None)
    if read is None:
        return False
    try:
        return read() is True
    except Exception:  # noqa: BLE001 - a host that cannot say does not keep them
        return False


def profile_dirs(ods) -> list[str]:
    """The host's own layout profile folders (RE layout L1), [] when it has none or cannot say (an older host)."""
    read = getattr(ods, "layout_profile_dirs", None)
    if read is None:
        return []
    try:
        dirs = read()
    except Exception:  # noqa: BLE001 - a host that cannot say has none; the shipped profiles still run
        return []
    return [str(d) for d in (dirs or []) if isinstance(d, str) and d]


def _shipped_ids() -> set[str]:
    """The ids of the profiles shipped with pyegeria (the ones that load)."""
    from trellis_layout.recognizer.layout_profile import shipped_profiles

    return {e.profile_id for e in shipped_profiles() if e.profile is not None}


def _configuration(classes: dict) -> dict:
    """What the run used, from the recognizer's own record (classes.json `configuration`): the hash of the effective
    configuration, whether it is the default, the profiles that were not shipped, and the chain (id, version, shipped)."""
    conf = classes.get("configuration") or {}
    return {k: conf[k] for k in ("config_sha256", "default_configuration", "overlays", "chain") if k in conf}


def starts_elsewhere(summary: dict, classes: dict) -> bool:
    """Whether a checked layout does not start at the folder checked: nothing conforms, every finding is about structure
    (an unexpected entry or a missing required one, never a misnamed one) at the top level, and at least one folder was
    left unjudged below a finding."""
    found = summary["findings"]
    roots = ((classes.get("conformance") or {}).get("not_checked") or {}).get("roots") or []
    return (summary["conformant"] == 0 and bool(found)
            and all(f["kind"] == "structure" and f["status"] in ("unexpected", "missing") and "/" not in f["path"] for f in found)
            and any(r.get("reason") == "below-finding" for r in roots))


def _whole_units(out: Path) -> list[str]:
    """The folders of the units recognised below the folder checked that are not part of another unit, sorted."""
    found = set()
    with open(out / "findings.jsonl", encoding="utf-8") as fh:
        for line in fh:
            f = json.loads(line) if line.strip() else {}
            if f.get("grain") == "component" and not f.get("part_of"):
                found.add(str(f.get("path") or ""))
    return sorted(found - {"", "."})


def find_starts(profile, listing: Path, out: Path, work: Path) -> dict:
    """Where a layout that does not start here does start: {starts_at, starts_more, starts_not_tried, units_below,
    names_units, unit_directly_below}. `names_units` is False for a profile with no rule that recognises a unit
    (bids-dataset): nothing can be looked for, so nothing is claimed about the folders below. For each whole unit
    recognised, the folder that holds it is checked as if it were the top, then the unit's own folder; the
    first that something is judged in, and that is not itself `starts_elsewhere`, is named. In the unit's own folder
    something must also conform: a unit with nothing right in it is no start, while the folder that holds a misnamed one
    is. `unit_directly_below` says a unit is directly in the folder checked, which may then be the right one, with only
    that unit's name wrong. The rows are the path list's own, so nothing is walked again."""
    from trellis_layout.recognizer import conformance
    from trellis_layout.recognizer.recognize import Recognizer

    lines = listing.read_text(encoding="utf-8").split("\n")
    lines = sorted(x for x in lines if x)
    below = work / "below"
    tried: dict[str, tuple] = {}                       # folder -> (the layout starts here, how much conforms)

    def starts(folder: str, own_folder: bool) -> bool:
        if folder not in tried:
            os.utime(work)                             # a live run keeps its folder fresh (sweep_stale)
            first, last = bisect.bisect_left(lines, folder + "/"), bisect.bisect_left(lines, folder + "0")     # "0" follows "/"
            below.write_text("".join(x[len(folder) + 1:] + "\n" for x in lines[first:last]), encoding="utf-8")
            own = work / "below-out"
            shutil.rmtree(own, ignore_errors=True)
            classes = Recognizer(profile).run(below, own)
            s = conformance.summarize(own)
            tried[folder] = (s["checked"]["total"] > 0 and not starts_elsewhere(s, classes), s["conformant"])
        here, conformant = tried[folder]
        return here and (conformant > 0 or not own_folder)

    units = _whole_units(out)
    found, not_tried = set(), 0
    for unit in units:
        folders = [f for f in (unit.rpartition("/")[0], unit) if f]      # "" is the folder already checked
        if len(tried) >= START_TRIES and any(f not in tried for f in folders):
            not_tried += 1
            continue
        hit = next((f for f in folders if starts(f, f == unit)), None)
        if hit:
            found.add(hit)
    return {"starts_at": sorted(found)[:START_CAP], "starts_more": max(0, len(found) - START_CAP),
            "starts_not_tried": not_tried, "units_below": len(units),
            "names_units": any(r.grain == "component" for r in profile.rules),
            "unit_directly_below": any("/" not in u for u in units)}


def check_profile(profile_id: str, listing: Path, work: Path, dirs: list[str] | tuple = (), keep: bool = False) -> dict:
    """One chosen profile over the path list: its block of the result. Never raises for a profile it cannot run. `dirs`:
    the host's own profile folders; any other id is looked up across the shipped profiles and them (one file per id).
    A shipped id is loaded from the shipped profiles only, so a file in `dirs` that reuses it (which the host lists as
    refused) never stops the shipped profile from running."""
    from trellis_layout.recognizer import conformance
    from trellis_layout.recognizer.layout_profile import SHIPPED_DIR, ProfileError, load_profile
    from trellis_layout.recognizer.recognize import Recognizer

    try:
        if dirs and profile_id not in _shipped_ids():
            profile = load_profile(profile_id, search_dirs=dirs)
        else:
            profile = load_profile(profile_id, SHIPPED_DIR)
    except (ProfileError, OSError) as exc:
        return {"profile_id": profile_id, "state": "unreadable", "reason": f"the profile could not be loaded: {str(exc)[:200]}"}
    out = work / f"out-{profile_id}"
    try:
        classes = Recognizer(profile).run(listing, out)
    except (ValueError, ProfileError, OSError) as exc:
        return {"profile_id": profile_id, "version": profile.version, "state": "unreadable",
                "reason": f"the rows could not be read by the recognizer: {str(exc)[:200]}"}
    block = {"profile_id": profile.profile_id, "version": profile.version, **_configuration(classes)}
    if not (profile.allowed_only or profile.required or profile.content_checks):
        shares = classes.get("shares") or {}
        block.update({"declares_conformance": False, "state": "recognised_only",
                      "recognition": {"files": classes.get("total_files"),
                                      "classified_share": shares.get("classified_files"),
                                      "hidden_share": shares.get("hidden_files"),
                                      "unclassified_share": shares.get("unclassified_files")}})
        if keep:
            block["_kept"] = kept_units(out)
        return block
    try:
        s = conformance.summarize(out)
    except (conformance.ConformanceError, OSError, ValueError) as exc:
        return {**block, "state": "unreadable", "reason": f"the conformance report could not be read: {str(exc)[:200]}"}
    if starts_elsewhere(s, classes):
        try:
            where = find_starts(profile, listing, out, work)
        except (conformance.ConformanceError, ProfileError, OSError, ValueError) as exc:
            return {**block, "state": "unreadable", "reason": f"where the layout starts could not be checked: {str(exc)[:200]}"}
        block.update({"declares_conformance": True, "state": NOT_HERE, "reason": NOT_HERE_WORDS, **where})
        if keep:
            block["_kept"] = kept_units(out)             # its units; it has no findings to compare
        return block
    rules, rules_more = _rules(s["findings"])
    if keep:                            # only for a host that keeps them (host_keeps_findings)
        try:
            block["_kept"] = kept_findings(out)
        except (OSError, ValueError) as exc:
            block["_kept"] = {"profile": None, "configuration": None, "findings": None, "unreadable": str(exc)[:200]}
        block["_kept"].update(kept_units(out))
    # Zero findings of zero checked entries is no verdict: no score, and never "100% conformant".
    judged = s["checked"]["total"] > 0 or s["findings_total"] > 0
    block.update({"declares_conformance": True, "state": "checked", "score": s["score"] if judged else None,
                  "headline": conformance.headline(s) if judged else NOTHING_CHECKED_WORDS,
                  "checked": s["checked"]["total"], "conformant": s["conformant"], "findings_total": s["findings_total"],
                  "by_kind_status": s["findings_by_kind_status"], "not_checked_files": s["not_checked_files"],
                  "content_fields": "not checked: no file content is read",
                  "rules": rules, "rules_more": rules_more})
    unchecked = (classes.get("conformance") or {}).get("uncheckable_rules")
    if unchecked:                       # rules no folder can come under: the score says nothing about them
        written = {p.id: p.pattern for p in profile.path_grammar}
        block["uncheckable_rules"] = [{"rule_id": r["rule_id"], "kind": r["kind"], "patterns": r["patterns"],
                                       "names": [written.get(i, "") for i in r["patterns"]]} for r in unchecked]
    return block


def kept_findings(out: Path) -> dict:
    """What drift between two runs needs from one checked profile's outdir (RE layout L3): its `profile` and
    `configuration` records (classes.json) and its conformance and part findings, slimmed to KEPT_KEYS. When there are more
    than MAX_KEPT_FINDINGS, no findings are kept and `too_many` says how many there were."""
    classes = json.loads((out / "classes.json").read_text(encoding="utf-8"))
    kept, n = [], 0
    with open(out / "findings.jsonl", encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            f = json.loads(line)
            if f.get("grain") == "conformance" or (f.get("grain") == "component" and f.get("part_of")):
                n += 1
                if n <= MAX_KEPT_FINDINGS:
                    kept.append({k: f[k] for k in KEPT_KEYS if k in f})
    record = {"profile": classes.get("profile"), "configuration": classes.get("configuration")}
    if n > MAX_KEPT_FINDINGS:
        return {**record, "findings": None, "too_many": n}
    return {**record, "findings": kept}


def kept_units(out: Path) -> dict:
    """Every unit one profile recognised, from its outdir, in the recognizer's order: `units`. With more than
    MAX_KEPT_UNITS none are kept and `units_too_many` says how many there were; `units_unreadable` says why they could not
    be read. Never raises: the result stands without them."""
    units, n = [], 0
    try:
        with open(out / "findings.jsonl", encoding="utf-8") as fh:
            for line in fh:
                f = json.loads(line) if line.strip() else {}
                if f.get("grain") == "component":
                    n += 1
                    if n <= MAX_KEPT_UNITS:
                        units.append({k: f[k] for k in KEPT_UNIT_KEYS if k in f})
    except (OSError, ValueError) as exc:
        return {"units": None, "units_unreadable": str(exc)[:200]}
    if n > MAX_KEPT_UNITS:
        return {"units": None, "units_too_many": n}
    return {"units": units}


NOTHING_CHECKED_WORDS = "nothing was checked: this layout covers nothing in this folder"


def _summary(blocks: list[dict]) -> str:
    parts = []
    for b in blocks:
        pid = f"{b['profile_id']} {b.get('version', '')}".strip()
        if b["state"] == "checked":
            n = len(b.get("uncheckable_rules") or [])
            parts.append(f"{pid}: {b['headline']}" + (f"; {n} rule{'' if n == 1 else 's'} can't be checked" if n else ""))
        elif b["state"] == "recognised_only":
            parts.append(f"{pid}: recognised only (declares no conformance checks)")
        elif b["state"] == NOT_HERE:
            parts.append(f"{pid}: not checked: {NOT_HERE_WORDS}")
        else:
            parts.append(f"{pid}: unreadable")
            continue
        if b.get("default_configuration") is False:
            own = ", ".join(b.get("overlays") or [])
            parts[-1] += f" (non-default configuration{': ' + own if own else ''})"
    return " · ".join(parts)


def run(inputs) -> list[dict]:
    slug = inputs.slug
    chosen = chosen_profiles(inputs.ods.resource_scope_events("filesystem", slug))
    if not chosen:
        return [_absent(slug, "no layout profile is chosen for this file system", "no profile chosen")]
    runs = inputs.ods.filesystem_walk_runs(slug, limit=1)
    if not runs:
        return [_absent(slug, "no walk has kept per-file rows for this file system yet", "walk first: no walk yet")]
    walk = runs[0]
    if not int(walk.get("files") or 0):
        return [{"scope": slug, "state": "nothing_found", "value": {"asOf": walk["run_id"], "Files Walked": 0, "basis": BASIS},
                 "summary": "the walk found no files, so there was nothing to check"}]
    if int(walk["files"]) > MAX_ROWS:
        return [_absent(slug, f"the walk holds {int(walk['files']):,} files, more than the {MAX_ROWS:,} this step checks in one run",
                        f"too many files to check here ({int(walk['files']):,})")]
    if len(chosen) > PROFILE_CAP:
        chosen = chosen[:PROFILE_CAP]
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
        blocks = []
        dirs = profile_dirs(inputs.ods)
        keep = host_keeps_findings(inputs.ods)
        for pid in chosen:
            os.utime(work)         # a live run keeps its folder fresh, so another run's sweep never takes it
            blocks.append(check_profile(pid, listing, work, dirs, keep))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    checked = [b for b in blocks if b["state"] == "checked"]
    recognised = [b for b in blocks if b["state"] == "recognised_only"]
    not_here = [b for b in blocks if b["state"] == NOT_HERE]
    if not checked and not recognised and not not_here:
        why = "; ".join(f"{b['profile_id']}: {b.get('reason', 'unreadable')}" for b in blocks)
        return [_absent(slug, why, "unreadable: " + why)]
    kept = {b["profile_id"]: b.pop("_kept") for b in blocks if "_kept" in b}     # empty unless the host keeps them
    capped = walk.get("capped")
    findings = sum(b.get("findings_total", 0) for b in checked)
    value = {"asOf": walk["run_id"], "Files Walked": len(rows), "Walk Capped": {1: "yes", 0: "no"}.get(capped, "not recorded"),
             "Profiles Chosen": len(chosen), "Profiles Checked": len(checked), "Findings": findings,
             "Profiles": json.dumps(blocks, sort_keys=True), "Rules Note": NAME_AND_DEPTH_WORDS, "Model Note": MODEL_WORDS,
             "basis": BASIS}
    if kept:
        value[KEPT_VALUE_KEY] = json.dumps(kept, sort_keys=True)     # the host keeps it in RE and takes it out of the result
    caveat = "; the walk was capped, so this is the walked part only" if capped == 1 else ""
    if not checked and not_here:
        # No chosen profile could be judged at this folder: no score, and no number of findings.
        del value["Findings"]
        return [{"scope": slug, "state": "not_established", "value": value, "reason": NOT_HERE_WORDS,
                 "summary": "not measured · " + _summary(blocks) + caveat}]
    if checked and all(b["score"] is None for b in checked):
        # Every checked profile had no rule for anything here, recognise-only ones beside it or not: no score, and no
        # number of findings.
        del value["Findings"]
        return [{"scope": slug, "state": "not_established", "value": value, "reason": NOTHING_CHECKED_WORDS,
                 "summary": "not measured · " + _summary(blocks) + caveat}]
    if not checked:
        # Only recognition-only profiles were chosen: said as such, never as conformant, never with a score.
        return [{"scope": slug, "state": "not_established", "value": value,
                 "reason": "the chosen profiles declare no conformance checks",
                 "summary": "not measured · recognised only: " + _summary(blocks) + caveat}]
    return [{"scope": slug, "state": "measured", "value": value, "summary": _summary(blocks) + caveat}]
