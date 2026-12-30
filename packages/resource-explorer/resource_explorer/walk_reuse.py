"""T71 S8f: a stage survey never repeats a fresh walk, and never repeats a fresh reach check.

Scouting walks the tree. A stage survey run soon after it used to walk the whole tree again: Discovery's "Narrative file
heads" walked every folder just to open the README-type files (about 735 s over SMB on a 19,201-file share, whose stored
walk had already found no narrative file). Now a stage survey's chain (`filesystem_chain`) asks here first:

* **A walk step** ("Detail every file", "Narrative file heads") uses the newest stored walk when it is fresher than
  `RE_WALK_FRESH_HOURS` (default 24): the walk step runs nothing, and its row says "uses the walk of <time>".
* **Narrative heads** are read from that walk's own per-file rows: only the narrative files it lists (the walk's
  narrative rule, `walk_extensions.is_narrative_candidate`) are opened, for their title and first paragraph. None listed
  is "nothing to read · the walk of <time> found no narrative file", at once. The heads are kept on that walk's own
  survey row, so every reader of them names the walk they came from.
* **The reach check** uses a check from the last `RE_REACH_FRESH_MINUTES` (default 60) when it passed. A failed check is
  never used again: it is checked anew.

A walk a later Check for changes found changed, a walk older than the setting, none at all, a walk Egeria led, a walk whose rows are not kept or a file system read
through a remote mechanism (whose reads go through the walk) walk as before, and the plan says why. Content hashes
(Assessment) are used again only when the fresh walk hashed: hashing reads every file's bytes, so it needs a walk of
its own otherwise.

**A step a person runs on its own does what it says** (`runs_anew_alone`): Run on "Detail every file" lists the files again,
on "Content hashes" hashes them again, on "Check" checks again. "Narrative file heads" still opens the files the fresh walk
listed: that is what it says it does. Only the whole survey skips what is fresh.

Both settings are read on every use (no restart needed). Set them in the process environment or `.env`
(`.env.example` lists them).
"""
from __future__ import annotations

import logging
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

log = logging.getLogger(__name__)

WALK_FRESH_ENV = "RE_WALK_FRESH_HOURS"
DEFAULT_WALK_FRESH_HOURS = 24
REACH_FRESH_ENV = "RE_REACH_FRESH_MINUTES"
DEFAULT_REACH_FRESH_MINUTES = 60

#: The reach states a check may be used again in: someone can read the path. Every other state (nobody can read it, a
#: remote mechanism refused, a broken connection, not checked, undecided) is checked anew.
_PASSING_STATES = ("egeria", "expected", "re_only", "mounts_unknown", "egeria_cannot", "remote", "lab")

#: A step's own words when it used what was already there.
WALK_STEP = "walk"
HEADS_STEP = "heads"
HASHES_STEP = "hashes"
CHECK_STEP = "check"


def runs_anew_alone(step_id: str) -> bool:
    """Whether this step, run on its own, runs again although a fresh stored walk or check is there. One rule for the run
    (`filesystem_chain`) and for what the plan says its Run does (`filesystem_stage_surveys`)."""
    return step_id in (WALK_STEP, HASHES_STEP, CHECK_STEP)


def _positive_int(env: str, default: int) -> int:
    raw = (os.environ.get(env) or "").strip()
    if not raw:
        return default
    try:
        n = int(raw)
    except ValueError:
        n = -1
    if n < 0:
        log.warning("%s=%r is not a whole number of at least 0; using %d", env, raw, default)
        return default
    return n


def walk_fresh_hours() -> int:
    """`RE_WALK_FRESH_HOURS` when a whole number of at least 0 (0: never use a stored walk), else 24."""
    return _positive_int(WALK_FRESH_ENV, DEFAULT_WALK_FRESH_HOURS)


def reach_fresh_minutes() -> int:
    """`RE_REACH_FRESH_MINUTES` when a whole number of at least 0 (0: always check), else 60."""
    return _positive_int(REACH_FRESH_ENV, DEFAULT_REACH_FRESH_MINUTES)


def _when(ts) -> datetime | None:
    if not ts:
        return None
    try:
        d = datetime.fromisoformat(str(ts))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def time_words(ts: str, now: datetime | None = None) -> str:
    """"08:20 UTC" for today, "2026-12-13 08:20 UTC" before it."""
    d = _when(ts)
    if d is None:
        return str(ts or "")
    d = d.astimezone(UTC)
    now = (now or datetime.now(UTC)).astimezone(UTC)
    return d.strftime("%H:%M UTC") if d.date() == now.date() else d.strftime("%Y-%m-%d %H:%M UTC")


def _remote(fs) -> bool:
    try:
        from resource_explorer import reach_mechanisms

        return bool(reach_mechanisms.is_remote(fs))
    except Exception:  # noqa: BLE001 -- not known: walk as before
        return True


def fresh_walk(registry, slug: str, *, now: datetime | None = None, need_hashes: bool = False) -> dict:
    """{use, run, at, words, why}: whether a stage survey uses the newest stored walk instead of walking.

    `use` is True only for the newest walk with per-file rows kept, led by Resource Explorer, younger than the setting,
    on a file system read here (not through a remote mechanism), that no later check found changed; with `need_hashes`,
    only when that walk hashed. `why`
    says why not, in words for the plan and the row."""
    now = now or datetime.now(UTC)
    hours = walk_fresh_hours()
    out: dict = {"use": False, "run": "", "at": "", "words": "", "why": ""}
    if hours <= 0:
        out["why"] = f"stored file detail is not used ({WALK_FRESH_ENV}=0)"
        return out
    fs = registry.get_filesystem(slug)
    if fs is None:
        out["why"] = "the file system is not known"
        return out
    if _remote(fs):
        out["why"] = "read through a remote mechanism: the files are read each time"
        return out
    try:
        runs = registry.list_filesystem_walk_runs(slug)
    except Exception:  # a registry without per-file rows: no stored walk to use
        log.warning("%s: the stored walks could not be read", slug, exc_info=True)
        runs = []
    if not runs:
        out["why"] = "no stored file detail"
        return out
    newest = runs[0]
    run = str(newest.get("run_id") or "")
    out.update(run=run, at=run)
    when = _when(run)
    if when is None:
        out["why"] = "the newest file detail has no readable time"
        return out
    if (newest.get("led_by") or "re") != "re":
        out["why"] = f"the file detail of {time_words(run, now)} was beside Egeria's survey"
        return out
    age = now - when
    if age > timedelta(hours=hours):
        out["why"] = f"the file detail of {time_words(run, now)} is older than {hours} hour{'' if hours == 1 else 's'}"
        return out
    if need_hashes and not int(newest.get("hashed") or 0):
        out["why"] = f"the file detail of {time_words(run, now)} did not hash: hashes read every file"
        return out
    try:
        found = _changed_since(registry, slug, run)
    except Exception:  # not known whether the files changed: walk, and say why
        log.warning("%s: the checks for changes could not be read", slug, exc_info=True)
        out["why"] = "the checks for changes could not be read, so the stored file detail is not used"
        return out
    if found:
        out["why"] = f"a check at {time_words(found, now)} found changes since the file detail of {time_words(run, now)}"
        return out
    out.update(use=True, words=f"uses the file detail of {time_words(run, now)}")
    return out


def _changed_since(registry, slug: str, run: str) -> str:
    """When a Check for changes found the files changed since the walk `run` (the change still stands), else ""."""
    from resource_explorer import change_check

    changed = change_check.notice(registry, "filesystem", slug, run)["changed"]
    return str(changed.get("checked_at") or "") if changed else ""


def fresh_reach(registry, slug: str, *, now: datetime | None = None) -> dict:
    """{use, at, words, why}: whether a stage survey's Check step uses the newest reach check instead of checking.
    Only a check that passed (someone can read the path) and is younger than the setting; a failed one never."""
    from resource_explorer import file_reach

    now = now or datetime.now(UTC)
    minutes = reach_fresh_minutes()
    out: dict = {"use": False, "at": "", "words": "", "why": ""}
    if minutes <= 0:
        out["why"] = f"checks are not used again ({REACH_FRESH_ENV}=0)"
        return out
    latest = registry.get_latest_reachability(slug)
    if not latest:
        out["why"] = "not checked yet"
        return out
    at = str(latest.get("probed_at") or "")
    out["at"] = at
    when = _when(at)
    if when is None or now - when > timedelta(minutes=minutes):
        out["why"] = f"the last check is older than {minutes} minute{'' if minutes == 1 else 's'}"
        return out
    fs = registry.get_filesystem(slug)
    state = file_reach.fork_for(registry, fs).state if fs is not None else ""
    if state not in _PASSING_STATES:
        out["why"] = "the last check did not pass: checked again"
        return out
    out.update(use=True, words=f"uses the check of {time_words(at, now)}")
    return out


# ── Narrative heads from the stored walk ─────────────────────────────────────────────────────────────────────────────

class HeadsNeedAWalk(Exception):
    """The stored walk cannot give the heads (its rows lack what the narrative rule needs, or the root is not readable
    here): the step walks as before, and says why."""


def _survey_row_of_walk(registry, slug: str, run: str) -> dict | None:
    for row in registry.list_filesystem_surveys(slug):
        sd = row.get("survey_data") or {}
        if (sd.get("walk_extensions") or {}).get("run_id") == run:
            return row
    return None


def heads_from_walk(registry, slug: str, run: str, *, now: datetime | None = None) -> dict:
    """Read the narrative heads of the walk `run`'s own listed narrative files (and no other file), and keep them on that
    walk's survey row. Returns {files_listed, files_read, opened, words}. Raises HeadsNeedAWalk when it cannot."""
    from resource_explorer import mount_source
    from resource_explorer.surveyors.filesystem import walk_extensions as we

    fs = registry.get_filesystem(slug)
    if fs is None:
        raise HeadsNeedAWalk("the file system is not known")
    rows = registry.list_filesystem_walk_files(slug, run)
    if not rows:
        raise HeadsNeedAWalk(f"the file detail of {time_words(run, now)} kept no file rows")
    if any(r.get("hash_state") is None or r.get("folder_path") is None for r in rows[:1]):
        raise HeadsNeedAWalk(f"the file detail of {time_words(run, now)} predates narrative recognition")
    row = _survey_row_of_walk(registry, slug, run)
    if row is None:
        raise HeadsNeedAWalk(f"the file detail of {time_words(run, now)} has no survey row to keep the heads on")
    root = Path(fs.local_mount_point or "")
    listed = we.narrative_candidates(rows, root.name)
    when = time_words(run, now)
    if not listed:
        narratives = {"entries": [], "summary": {**we.heads_not_read()["summary"], "heads_read": True,
                                                 "folders": len({r["folder_path"] for r in rows})}}
        opened: list[str] = []
        words = f"nothing to read · the file detail of {when} found no narrative file"
    else:
        if not root.is_dir():
            raise HeadsNeedAWalk(f"the mount point {fs.local_mount_point} cannot be reached from here")
        mount_source.check(fs)     # raises SourceChanged when the path now comes from another source: nothing read
        opened = []

        def reader(rel: str, n: int) -> bytes | None:
            opened.append(rel)
            return we.read_plain_file(root / rel, n)

        # Only the rows of the folders that hold a listed file: the rule reads siblings' names, and opens only candidates.
        folders = {e["folder"] for e in listed}
        narratives = we.folder_narratives(root, [r for r in rows if r["folder_path"] in folders],
                                          lookup=we.classifier_lookup(), reader=reader)
        narratives["summary"]["folders"] = len({r["folder_path"] for r in rows})
        n = narratives["summary"]["files_read"]
        words = (f"{n:,} narrative file{'' if n == 1 else 's'} read of {len(listed):,} listed · from the file detail of {when}")
    _keep(registry, row, narratives, now=now)
    return {"files_listed": len(listed), "files_read": narratives["summary"]["files_read"], "opened": opened,
            "words": words, "walk": run}


def _keep(registry, row: dict, narratives: dict, *, now: datetime | None = None) -> None:
    """The heads on the walk's own survey row: `folder_narratives` (what every reader of narrative heads reads) and the
    walk block's narrative summary, with when they were read and that the walk itself did not read them."""
    sd = dict(row.get("survey_data") or {})
    block = dict(sd.get("walk_extensions") or {})
    block["narratives"] = narratives["summary"]
    cw = dict(block.get("content_work") or {})
    cw["narrative_heads"] = True
    block["content_work"] = cw
    block["heads_read_later"] = {"at": (now or datetime.now(UTC)).isoformat(timespec="seconds"),
                                 "from_walk": block.get("run_id") or ""}
    sd["walk_extensions"] = block
    sd["folder_narratives"] = narratives["entries"]
    registry.set_filesystem_survey_data(int(row["id"]), sd)


def plan_words(registry, slug: str, step_id: str, press: str, content: str, *, lead: str = "re",
               memo: dict | None = None) -> dict | None:
    """The plan row's reuse, for a stage-survey step: {words, seconds: 0} when the run would use what is there, else
    {why} when the step is one that could, else None. Registry-only; nothing is opened. `memo` keeps one read of the
    stored walks per plan."""
    memo = {} if memo is None else memo
    try:
        if press == "survey" and content in ("", "heads", "hashes"):
            if lead != "re":
                return {"why": "Egeria's Folder Survey leads: it reads the folder for itself" if lead == "egeria"
                        else "who can read the path is not known yet"}
            key = ("walk", content == "hashes")
            if key not in memo:
                memo[key] = fresh_walk(registry, slug, need_hashes=content == "hashes")
            fw = memo[key]
            if not fw["use"]:
                return {"why": fw["why"]}
            if content == "heads":
                return {"words": f"{fw['words']} · opens only the narrative files it lists", "seconds": 0.0}
            return {"words": f"{fw['words']} · the files are not listed again", "seconds": 0.0}
        if press == "" and step_id == CHECK_STEP:
            fr = fresh_reach(registry, slug)
            return {"words": fr["words"], "seconds": 0.0} if fr["use"] else {"why": fr["why"]}
    except Exception as exc:
        # the plan says the step's own estimate, and why no stored walk is used (never a silent fall-back)
        log.warning("%s: could not tell whether a stored walk or check is used", slug, exc_info=True)
        return {"why": f"whether stored file detail or a stored check can be used could not be read ({type(exc).__name__})"}
    return None
