"""What one card's Survey again or Match would run, what it costs and whether the person looking may start it.

Read for each resource when a person opens the group press on Home (`GET /api/start/{kind}/{slug}/press`), before anything
starts. Registry reads, plus the access check the run routes make. A time is said only when it was measured; a cost that
could not be read is said as that. Nothing here starts anything."""
from __future__ import annotations

import json
import logging
from datetime import datetime

from resource_explorer import repo_read_again, start_summary
from resource_explorer.filesystem_stage_surveys import (
    NOT_MEASURED_YET,
    _minutes_words,
    ask_threshold_seconds,
)

log = logging.getLogger(__name__)

#: The two presses a group may start (project owner, 2026-12-21). Publish and the rest stay one at a time.
GROUP_STATES = (start_summary.SURVEY_AGAIN, start_summary.MATCH)

UNTIMED_WORDS = "how long it takes is not measured yet"
COST_UNREAD_WORDS = "what it takes could not be read"
RIGHTS_UNREAD_WORDS = "Whether you may start a survey could not be checked."
#: How many finished runs of a kind are looked through for this resource's own.
_RUNS_READ = 500


def _last_run_seconds(registry, kind: str, slug: str, **same) -> float | None:
    """How long this resource's newest finished run of this kind took, or None when it has none that was timed."""
    for row in registry.list_runs(kind=kind, state="succeeded", limit=_RUNS_READ):
        try:
            target = json.loads(row.get("target") or "{}")
            if target.get("slug") != slug or any(target.get(k) != v for k, v in same.items()):
                continue
            took = (datetime.fromisoformat(row["finished_at"]) - datetime.fromisoformat(row["started_at"])).total_seconds()
        except (KeyError, TypeError, ValueError):
            continue
        if took >= 0:
            return took
    return None


def _timed(seconds: float | None) -> dict:
    return {"seconds": seconds,
            "words": NOT_MEASURED_YET if seconds is None else f"{_minutes_words(seconds)}, as its last run here"}


def _filesystem(registry, slug: str, b: dict) -> dict:
    from resource_explorer import file_reach
    from resource_explorer import filesystem_stage_surveys as stage

    fs = registry.get_filesystem(slug)
    files = fs.file_count or None
    if b["state"] == start_summary.MATCH:
        if b.get("prerequisites"):
            # The missing steps run first. Their time is in the words, not split out, so it is not added to a total.
            return {"seconds": None, "words": f"{b['words']}. {b.get('reads') or ''}".strip()}
        step = next(s for steps in stage.STEPS.values() for s in steps if s.press == "match-classes")
        got = stage.estimate(registry, slug, step, files)
        return {"seconds": got["seconds"], "words": got["words"]}
    plan = stage.plan(registry, slug, file_reach.fork_for(registry, fs), files=files)
    row = next(s for s in plan["stages"] if s["stage"] == "scouting")
    return {**row["estimate"], "ask": row["ask"], "ask_why": row.get("ask_why", "")}


def _cost(registry, kind: str, slug: str, b: dict) -> dict:
    if kind == "filesystem":
        return _filesystem(registry, slug, b)
    if kind == "db":
        return _timed(_last_run_seconds(registry, "database_chain_run", slug,
                                        chain="match" if b["state"] == start_summary.MATCH else "scouting"))
    if b.get("run") == repo_read_again.RUN:
        got = repo_read_again.plan(registry, slug)
        return {"seconds": got["seconds"], "words": got["words"]}
    return _timed(_last_run_seconds(registry, "scouting_scan", slug))


def press(registry, kind: str, slug: str, card: dict, *, start_refusal) -> dict:
    """{state, run, prerequisites, may, why, words, seconds, ask}. `may` False says why this one is left out: nothing to
    start any more, a run already going, or the person may not. `ask`: it takes long enough that its own press asks
    first, so it is not chosen for the person."""
    b = card["button"]
    out = {"state": b["state"], "run": b.get("run"), "prerequisites": bool(b.get("prerequisites")), "may": False,
           "why": "", "words": "", "seconds": None, "ask": False}
    if card["in_flight"]:
        return {**out, "why": "A run is already going."}
    if b["state"] not in GROUP_STATES or not b.get("run"):
        return {**out, "why": b.get("why") or "It no longer needs this."}
    if not b["enabled"]:
        return {**out, "why": b.get("why") or "It cannot be started here."}
    try:
        refused = start_refusal(start_summary.ENTITY_TYPE[kind], slug)
    except Exception:  # not known is not allowed
        log.warning("%s %s: who may start a survey could not be read", kind, slug, exc_info=True)
        refused = RIGHTS_UNREAD_WORDS
    if refused:
        return {**out, "why": refused}
    try:
        cost = _cost(registry, kind, slug, b)
    except Exception:  # said on its line; the person decides
        log.warning("%s %s: what the press costs could not be read", kind, slug, exc_info=True)
        cost = {"seconds": None, "words": COST_UNREAD_WORDS, "ask": True}
    seconds = cost["seconds"]
    ask = bool(cost.get("ask") or (seconds is not None and seconds > ask_threshold_seconds(kind)))
    words = (UNTIMED_WORDS if cost["words"] == NOT_MEASURED_YET else cost["words"]) + (f" · {cost['ask_why']}" if cost.get("ask_why") else "")
    return {**out, "may": True, "words": words, "seconds": seconds, "ask": ask}
