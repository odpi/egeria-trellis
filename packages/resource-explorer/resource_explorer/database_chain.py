"""T71-1: a database's multi-step presses on Start as ONE queued server run.

Start's quick overview of a database runs its Scouting analyses (start_summary.DATABASE_SCOUTING_STEPS) and its "Match
data classes" runs `data_class_match` (start_summary.MATCH_STEPS["db"]). Before this the page ran them in turn, each a
queued run on the workbench's per-card route, and leaving the page stopped the steps that had not started. Now the press
enqueues ONE `database_chain_run` row and the run queue runs the steps here, in turn, each with its own activity row, as
the per-card route opens it ("Running '<id>' on <slug>…") and its queued run closes it. A failed step is recorded and the
rest still run. The chain's own row says which step is running and, at its end, how many ran and which did not finish.

One chain per database at a time: a second press of the same chain answers that run; another chain on the same database
is refused with words (409).
"""
from __future__ import annotations

import json
import logging
import uuid
from datetime import UTC, datetime, timedelta

log = logging.getLogger(__name__)

RUN_KIND = "database_chain_run"
#: chain name -> its words (the chain's own activity row). Its steps: `chain_steps`.
CHAINS_WORDS = {"scouting": "Quick overview", "match": "Match data classes"}


def chain_steps(name: str) -> tuple[tuple[str, str], ...]:
    from resource_explorer.start_summary import DATABASE_SCOUTING_STEPS, MATCH_STEPS

    if name == "scouting":
        return tuple(DATABASE_SCOUTING_STEPS)
    if name == "match":
        return tuple((s["analysis_id"], s["label"]) for s in MATCH_STEPS["db"])
    raise ValueError(f"unknown database chain {name!r}: one of {', '.join(CHAINS_WORDS)}")


def _stale_cutoff() -> str:
    from resource_explorer.run_queue import HEARTBEAT_INTERVAL_SECONDS, STALE_AFTER_INTERVALS

    return (datetime.now(UTC) - timedelta(seconds=HEARTBEAT_INTERVAL_SECONDS * STALE_AFTER_INTERVALS)).isoformat()


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _open_row(registry, slug: str, name: str, by: str, m: int) -> str:
    from resource_explorer.activity_logger import _now
    from resource_explorer.registry import ActivityEntry

    db = registry.get_database(slug)
    entry_id = str(uuid.uuid4())
    what = CHAINS_WORDS[name]
    registry.write_activity(ActivityEntry(
        id=entry_id, ts=_now(), operation="analyze", intent="scouting" if name == "scouting" else "analysis",
        entity_type="database", entity_slug=slug, entity_name=(db.display_name if db else slug), entity_location="",
        status="running", summary=f"{what} · by {by or 'an unnamed caller'} · queued",
        detail=json.dumps({"press": what, "press_id": f"database-{name}", "by": by, "stage": "queued",
                           "queued_at": _now_iso(), "chain_run": {"press_id": f"database-{name}", "m": m}})))
    return entry_id


def enqueue(registry, slug: str, name: str) -> dict:
    """Queue the chain. `{status: "started", activity_id, run_id}`; the same chain in flight answers that run
    (`status: "running"`); another chain on this database is a 409 with words."""
    from fastapi import HTTPException

    from resource_explorer.run_queue import requested_by

    steps = chain_steps(name)
    by = requested_by()
    run_id = str(uuid.uuid4())
    target = {"slug": slug, "chain": name, "steps": [{"analysis_id": a, "label": label} for a, label in steps]}
    out = registry.enqueue_run_once(
        RUN_KIND, target, lock_key=RUN_KIND, same=lambda t: t.get("slug") == slug, stale_before=_stale_cutoff(),
        before_insert=lambda: _open_row(registry, slug, name, by, len(steps)), requested_by=by, run_id=run_id)
    if not out["created"]:
        existing = out["existing"]
        t = existing.get("target_decoded") or {}
        when = str(existing.get("claimed_at") or existing.get("enqueued_at") or "")[11:16]
        words = f"'{CHAINS_WORDS.get(t.get('chain'), 'A run')}' is already going on this database (since {when})."
        if t.get("chain") == name and existing.get("result_ref"):
            return {"status": "running", "slug": slug, "chain": name, "activity_id": existing["result_ref"],
                    "run_id": existing.get("id") or "", "words": words}
        raise HTTPException(status_code=409, detail=f"{words} Wait for it to finish.")
    log.info("enqueued %s %s for %s (activity %s)", RUN_KIND, name, slug, out["result_ref"])
    return {"status": "started", "slug": slug, "chain": name, "activity_id": out["result_ref"], "run_id": run_id}


def _say(registry, result_ref: str, what: str, by: str, status: str, tail: str, detail: dict) -> None:
    from resource_explorer.run_reconciler import process_identity

    registry.update_activity_status(result_ref, status, summary=f"{what} · by {by or 'an unnamed caller'} · {tail}",
                                    detail=json.dumps({**detail, "_runner": process_identity()}))


def _run_step(registry, slug: str, analysis_id: str) -> str:
    """One step as the per-card route starts it and its queued run ends it: '' or why it did not finish."""
    from resource_explorer.activity_logger import log_analysis_run, pressed_on
    from resource_explorer.run_reconciler import process_identity
    from resource_explorer.surveyors.database.database_surveyor import (
        database_analysis_has_runner,
        database_analysis_needs_credentials,
    )
    from resource_explorer.workflows.analysis import execute_and_record_database_analysis

    db = registry.get_database(slug)
    if not db:
        return f"Database '{slug}' not found"
    row = log_analysis_run(registry, "database", slug, db.display_name, "running",
                           f"Running '{analysis_id}' on {slug}…", analysis_id, published=None, runner=process_identity())
    why = ""
    if not database_analysis_has_runner(analysis_id):
        why = f"Analysis '{analysis_id}' has no local survey step(s) mapped"
    elif database_analysis_needs_credentials(analysis_id) and (not db.db_user or not db.db_password):
        why = ("No stored database credentials — register the database with db_user/db_password, "
               "or run a full survey with credentials, first.")
    if why:
        registry.update_activity_status(row, "error", summary=why, detail=json.dumps(
            {"analysis_id": analysis_id, "published": None, "error": why}))
        return why
    with pressed_on("Resource Explorer Home"):
        result = execute_and_record_database_analysis(slug, analysis_id, row, registry=registry)
    return "" if result.status == "ok" else (result.error or result.summary or "did not finish")


def run_chain(target: dict, result_ref: str):
    """The run-queue handler: each step in turn, here; a failed step never stops the rest."""
    from resource_explorer.filesystem_chain import done_words
    from resource_explorer.registry import ProjectRegistry
    from resource_explorer.run_queue import RunOutcome, requested_by

    registry = ProjectRegistry()
    by = requested_by()
    name = target.get("chain") or ""
    what = CHAINS_WORDS.get(name, "Run")
    steps = [s for s in (target.get("steps") or []) if isinstance(s, dict) and s.get("analysis_id")]
    m = len(steps)
    base = {"press": what, "press_id": f"database-{name}", "by": by}
    failed: list[str] = []
    for n, step in enumerate(steps, start=1):
        label = step.get("label") or step["analysis_id"]
        _say(registry, result_ref, what, by, "running", f"step {n} of {m}: {label}",
             {**base, "stage": "started", "started_at": _now_iso(),
              "chain_run": {"press_id": f"database-{name}", "m": m, "n": n, "step": label},
              **({"failed": failed} if failed else {})})
        try:
            why = _run_step(registry, target["slug"], step["analysis_id"])
        except Exception as exc:
            log.exception("database chain %s on %s: step %s failed", name, target["slug"], label)
            why = f"failed · {type(exc).__name__}: {str(exc)[:160]}"
        if why:
            failed.append(f"{label}: {why}")
    words = done_words(m, len(failed))
    _say(registry, result_ref, what, by, "error" if failed else "ok", words + (f" · {' · '.join(failed)}" if failed else ""),
         {**base, "stage": "finished", "finished_at": _now_iso(), "chain_run": {"press_id": f"database-{name}", "m": m},
          "steps_run": m, "failed": failed, **({"error": " · ".join(failed)} if failed else {})})
    return RunOutcome(state="failed" if failed else "succeeded", error=" · ".join(failed)[:2000])
