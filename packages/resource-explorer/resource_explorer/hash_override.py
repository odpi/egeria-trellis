"""S8g C2: "Go beyond the limits…": one hash pass past the walk's caps, for one run only.

The owner's gate walk (2026-12-14): on a 40 GB SMB share the hash pass's caps (2.1 GB or 300 s of hashing) covered about
5% of the bytes, so duplicates were mostly "not compared", and there was no way to choose more for one run.

The rules, as the owner set them:
  * **One run only.** Never a standing setting: the override rides on the one queued run's target, and the next walk is
    capped by the environment's budget again unless someone chooses again.
  * **The real cost, said before it starts, with one confirm**:
    - what will be read: the files and bytes the newest pass did not hash for want of budget, from its stored rows;
    - an estimate from this file system's measured hashing rate, or "not measured; could take hours";
    - that it reads from the source (over the network, for a network mount) and writes nothing.
  * **A hard ceiling** an administrator sets (`RE_OVERRIDE_MAX_GB`, `RE_OVERRIDE_MAX_HOURS`, in the environment or .env,
    as the other RE_ settings are): the run never reads past it, and a pass whose bytes to read are above it is refused.
  * **It runs in the background queue** (filesystem_press), its progress on its activity row (which Resource Explorer
    Home shows while it runs). **Cancel at any time** (`cancel`): hashing stops, the walk still stores its rows, and what
    was hashed is kept.
  * **It continues where the cap stopped.** A file the newest pass hashed, unchanged since by size and modification
    time, keeps that hash and is not read again (walk_extensions.build_row's `prior`), so a capped run plus "continue",
    or a cancelled run plus another, costs no more than one full run.
  * **Who:** the owner of an investigation holding the file system, or an RE admin or curator (resource_rights, the
    rule P1's press uses). Others see the cap, and the offer without the press.
  * **Never overridden:** a file with a secret-looking name is still not read; a permission refusal stays one; the
    per-file hash limit stays (it is not a run's budget); the Profile step's own read cap is not touched.
  * **Its own activity row** records who chose it, the cost shown and the ceiling.
"""
from __future__ import annotations

import json
import logging
import os
from datetime import UTC, datetime

log = logging.getLogger(__name__)

MAX_GB_ENV = "RE_OVERRIDE_MAX_GB"
MAX_HOURS_ENV = "RE_OVERRIDE_MAX_HOURS"
#: Defaults when an administrator has set none: provisional, until the owner sets them.
MAX_GB_DEFAULT = 100.0
MAX_HOURS_DEFAULT = 8.0

ACTION = "go beyond the hashing limits"
LABEL = "Content hashes beyond the limits"
#: The setting a cancel is recorded under, per activity row: "<who>".
CANCEL_KEY = "hash_override_cancel:"
#: How often a running pass looks for a cancel, and says its progress (seconds).
CHECK_EVERY_SECONDS = 2.0
NOT_MEASURED_WORDS = "not measured here yet; could take hours"


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if raw:
        try:
            v = float(raw)
            if v > 0:
                return v
        except ValueError:
            pass
        log.warning("%s=%r is not a positive number; using the default %s", name, raw, default)
    return default


def ceiling() -> dict:
    """The administrator's ceiling: {max_bytes, max_seconds, words, set_in}."""
    from resource_explorer.byte_format import format_bytes

    gb = _env_float(MAX_GB_ENV, MAX_GB_DEFAULT)
    hours = _env_float(MAX_HOURS_ENV, MAX_HOURS_DEFAULT)
    set_in = [n for n in (MAX_GB_ENV, MAX_HOURS_ENV) if os.environ.get(n, "").strip()]
    return {"max_bytes": int(gb * 10 ** 9), "max_seconds": hours * 3600.0,
            "words": f"at most {format_bytes(int(gb * 10 ** 9))} or {_hours_words(hours * 3600.0)} of hashing",
            "set_in": (f"set by the administrator ({', '.join(set_in)})" if set_in
                       else f"the default; an administrator sets it with {MAX_GB_ENV} and {MAX_HOURS_ENV}")}


def _hours_words(seconds: float) -> str:
    if seconds < 90:
        return "under 2 minutes"
    if seconds < 3600:
        return f"about {round(seconds / 60):,} minutes"
    h = seconds / 3600.0
    return f"about {h:.1f} hours".replace(".0 hours", " hours")


def _newest_pass(registry, slug: str) -> tuple[dict | None, list[dict]]:
    run = registry.newest_filesystem_hash_pass(slug)
    if run is None:
        return None, []
    return run, registry.list_filesystem_walk_files(slug, run["run_id"])


def _measured_rate(registry, slug: str) -> float | None:
    """Bytes per second this file system's newest measured hash pass read (S8g D6 records hashing time alone)."""
    for row in registry.list_filesystem_surveys(slug):
        h = ((row.get("survey_data") or {}).get("walk_extensions") or {}).get("hashing") or {}
        secs, got = h.get("seconds_hashing"), h.get("bytes_read_for_hashes")
        if isinstance(secs, (int, float)) and isinstance(got, (int, float)) and secs > 0 and got > 0:
            return float(got) / float(secs)
    return None


def _lead_press(registry, slug: str) -> str | None:
    """The press that walks with hashes here: "survey" where Resource Explorer leads, "measure" beside Egeria's survey;
    None where neither walks this file system (remote, or nobody can read it)."""
    from resource_explorer import file_reach

    fs = registry.get_filesystem(slug)
    if fs is None or str(getattr(fs, "protocol", "local") or "local") != "local":
        return None
    fork = file_reach.fork_for(registry, fs)
    if fork.state in (file_reach.EGERIA, file_reach.EXPECTED):
        return "measure"
    if fork.state == file_reach.REMOTE:
        return None
    return "survey" if fork.surveyor == file_reach.SURVEYOR_RE else None


def running(registry, slug: str) -> dict | None:
    """The override pass running (or queued) on this file system: {activity_id, words}, else None."""
    from resource_explorer.filesystem_press import RUN_KIND

    for r in registry.list_runs(kind=RUN_KIND):
        if (r.get("state") or "") not in ("queued", "claimed", "running"):
            continue
        try:
            t = json.loads(r.get("target") or "{}")
        except ValueError:
            continue
        if t.get("slug") == slug and t.get("override") and r.get("result_ref"):
            row = registry.get_activity(r["result_ref"]) or {}
            return {"activity_id": r["result_ref"], "words": str(row.get("summary") or "").split(" · ", 2)[-1]}
    return None


def offer(registry, slug: str, identity=None) -> dict:
    """What the press would do here, for the page: {offered, why_not, files, bytes, estimate, source, ceiling, can_press,
    refusal, confirm, running}. `offered` False when nothing is capped (or no pass can run here); `can_press` False with
    `refusal` (and `refusal_kind`: "rights" or "ceiling") when this caller may not, or the bytes are above the ceiling.
    Rights are asked only when something is offered: an offer that is not made refuses nobody."""
    from resource_explorer import resource_rights
    from resource_explorer.byte_format import format_bytes
    from resource_explorer.filesystem_stage_surveys import on_network_mount
    from resource_explorer.surveyors.filesystem import walk_extensions as we

    out: dict = {"offered": False, "why_not": "", "can_press": False, "refusal": "", "running": None}
    # A later walk that did not hash does not end the offer: the newest pass that hashed is what it continues.
    run = registry.newest_filesystem_hash_pass(slug)
    if run is None:
        out["why_not"] = ("no hash pass has been stopped by its limits" if registry.list_filesystem_walk_runs(slug)
                          else "no file detail yet")
        return out
    # Summed by the database: the page asks this on load, and a large tree's per-file rows are many
    files, to_read = registry.filesystem_walk_state_totals(slug, run["run_id"], we.OVER_BUDGET)
    if not files:
        out["why_not"] = "the newest hash pass was not stopped by its limits"
        return out
    press = _lead_press(registry, slug)
    if press is None:
        out["why_not"] = "the files cannot be detailed here (a remote source, or a path nobody can read)"
        return out
    ceil = ceiling()
    rate = _measured_rate(registry, slug)
    if rate:
        secs = to_read / rate
        est = (f"{_hours_words(secs)} at this file system's measured rate"
               + (f"; it stops at the ceiling's {_hours_words(ceil['max_seconds'])} of hashing, and can be continued"
                  if secs > ceil["max_seconds"] else ""))
    else:
        est = NOT_MEASURED_WORDS
    network = on_network_mount(registry, slug)
    source = (f"reads from the source over {network}; writes nothing" if network
              else "reads from the source; writes nothing")
    out.update(offered=True, press=press, files=files, bytes=to_read, estimate=est, source=source,
               ceiling=ceil["words"], ceiling_set_in=ceil["set_in"], running=running(registry, slug))
    out["what"] = f"hashes {files:,} file{'s' if files != 1 else ''} ({format_bytes(to_read)}) the last pass did not"
    out["confirm"] = (f"One run only: {out['what']}. Time: {est}. It {source}. Files already hashed are not read again; "
                      f"files with secret-looking names are still skipped. Ceiling: {ceil['words']} "
                      f"({ceil['set_in']}). You can cancel it at any time and keep what is done.")
    refusal = resource_rights.refusal(registry, "filesystem", slug, identity, action=ACTION, every=False)
    if refusal:
        out.update(refusal=refusal, refusal_kind="rights")
    elif to_read > ceil["max_bytes"]:
        out.update(refusal=(f"{format_bytes(to_read)} to read is above the ceiling of "
                            f"{format_bytes(ceil['max_bytes'])} ({ceil['set_in']})"), refusal_kind="ceiling")
    else:
        out["can_press"] = True
    return out


def _cancelled_by(registry, activity_id: str):
    """A should_stop for the walk: who cancelled this run, or ''. Reads the setting at most every CHECK_EVERY_SECONDS."""
    import time

    state = {"at": 0.0, "who": ""}

    def check() -> str:
        now = time.monotonic()
        if not state["who"] and now - state["at"] >= CHECK_EVERY_SECONDS:
            state["at"] = now
            try:
                state["who"] = registry.get_setting(CANCEL_KEY + activity_id, "") or ""
            except Exception:  # a cancel that cannot be read is said on the row; the pass goes on
                log.warning("could not read the cancel of %s", activity_id, exc_info=True)
                state["who"] = ""
        return state["who"]

    return check


def _progress(total_files: int, total_bytes: int):
    """An on_progress for the walk: the run's activity line, at most every CHECK_EVERY_SECONDS."""
    import time

    from resource_explorer.byte_format import format_bytes
    from resource_explorer.filesystem_press import say_progress

    state = {"at": 0.0}

    def tell(budget) -> None:
        now = time.monotonic()
        if now - state["at"] < CHECK_EVERY_SECONDS:
            return
        state["at"] = now
        say_progress(f"hashing beyond the limits: {budget.hashed + budget.reused:,} of {total_files:,} files, "
                     f"{format_bytes(budget.bytes_used)} read of {format_bytes(total_bytes)}")

    return tell


def build(registry, slug: str, override: dict, activity_id: str):
    """The walk's HashOverride for a queued override run (filesystem_press.run): the run's own budget, the newest pass's
    hashes to keep, its cancel and its progress."""
    from resource_explorer.surveyors.filesystem import walk_extensions as we

    _run, rows = _newest_pass(registry, slug)
    prior = {r["file_path"]: (int(r.get("size_bytes") or 0), r.get("modified_at"), r["content_hash"])
             for r in rows if r.get("hash_state") == we.HASHED and r.get("content_hash")}
    return we.HashOverride(max_bytes=int(override["max_bytes"]), max_seconds=float(override["max_seconds"]),
                           prior=prior, should_stop=_cancelled_by(registry, activity_id),
                           on_progress=_progress(int(override.get("files") or 0), int(override.get("bytes") or 0)))


def finished(registry, activity_id: str) -> None:
    """The run is over, however it ended: its cancel has been used or is too late, so it is not kept."""
    try:
        registry.delete_setting(CANCEL_KEY + activity_id)
    except Exception:  # the run's own outcome matters more than a leftover setting
        log.warning("could not clear the cancel of %s", activity_id, exc_info=True)


def start(registry, slug: str, identity, by: str) -> dict:
    """Queue the one override run, as the press answers (filesystem_press.enqueue). Raises HTTPException 403 (not this
    caller's), 409 (nothing to do, above the ceiling, or a press already in flight)."""
    from fastapi import HTTPException

    from resource_explorer import filesystem_press as fp
    from resource_explorer import resource_rights

    # Rights first: a caller who may not (or anyone signed out) is refused before anything else is said or queued
    refusal = resource_rights.refusal(registry, "filesystem", slug, identity, action=ACTION, every=False)
    if refusal:
        raise HTTPException(status_code=403, detail=refusal)
    o = offer(registry, slug, identity)
    if not o["offered"]:
        raise HTTPException(status_code=409, detail=f"Nothing to go beyond: {o['why_not']}.")
    if not o["can_press"]:
        raise HTTPException(status_code=409, detail=o["refusal"])
    ceil = ceiling()
    override = {"max_bytes": ceil["max_bytes"], "max_seconds": ceil["max_seconds"], "by": by,
                "chosen_at": datetime.now(UTC).isoformat(timespec="seconds"), "files": o["files"], "bytes": o["bytes"],
                "cost_shown": o["confirm"], "ceiling": f"{ceil['words']} ({ceil['set_in']})"}
    return fp.enqueue(registry, slug, o["press"], content="hashes", extra={"override": override})


def cancel(registry, slug: str, identity, by: str) -> dict:
    """Ask the running override pass to stop: hashing stops at its next file, the walk stores its rows, and what was
    hashed is kept. The same rule as starting it. Raises 403/409 with words."""
    from fastapi import HTTPException

    from resource_explorer import resource_rights

    refusal = resource_rights.refusal(registry, "filesystem", slug, identity, action="cancel it", every=False)
    if refusal:
        raise HTTPException(status_code=403, detail=refusal)
    r = running(registry, slug)
    if r is None:
        raise HTTPException(status_code=409, detail="No pass beyond the limits is running on this file system.")
    registry.set_setting(CANCEL_KEY + r["activity_id"], by or "an unnamed caller")
    return {"status": "cancelling", "activity_id": r["activity_id"],
            "words": "cancelling: hashing stops at the next file; what is done is kept"}
