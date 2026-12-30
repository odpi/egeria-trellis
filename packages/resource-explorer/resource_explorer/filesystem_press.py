"""TR-71 T71-1: a file system's slow presses as queued runs (Survey, Measure beside, Read narrative files, Profile data
files, Match data classes).

Each press route takes an optional `queued: true` in its body. Without it the route answers exactly as it always did
(synchronously, the activity row written when it ends). With it the route checks write permission (the same check, at
enqueue), opens ONE activity row ('running', "<press> · queued"), enqueues ONE `filesystem_press_run` row and answers
`{status: "started", activity_id, run_id}` as the Analytic Library run route does. The run calls THE SAME route function
the press calls today (undecorated, so it writes no second row), as the person who pressed (`requested_by`), and writes its
outcome words on the row it was handed.

Two groups:
  * no session needed (Survey where Resource Explorer leads, Measure beside, Read narrative files): queued with no hold;
  * the person's Egeria session needed (Profile data files sends CSVs to Egeria's CSV Survey Service as them, Match data
    classes reads Egeria's data classes as them): queued ONLY when this process also consumes this kind and can hold the
    session in memory through `presser_hold` (the mechanism survey definitions use, unchanged). Otherwise `enqueue`
    returns None and the route answers as it does today, synchronously.

One press per file system at a time, and one Read narrative files across the whole of Resource Explorer (the embedding
model's lock is per process and the web and the worker are two processes; the queue serialises them).
"""
from __future__ import annotations

import json
import logging
import uuid
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone

from resource_explorer.mount_source import SourceChanged

log = logging.getLogger(__name__)

RUN_KIND = "filesystem_press_run"

#: press id (the card's `data-fs-act`) -> the press's label in the activity log.
WHAT = {"discovery-contents": "Kinds of content and layouts", "survey": "Detail every file", "measure": "Detail every file", "read-narratives": "Read narrative files",
        "profile": "Profile data files", "match-classes": "Match data classes", "suggest-terms": "Suggest glossary terms", "fingerprints": "Publish fingerprints",
        "layout-publish": "Publish layout to Egeria", "layout-compare": "Compare layout with Egeria",
        "publish": "Publish", "stage-survey": "Stage survey", "derive": "Derive", "with-prerequisites": "Steps"}
#: The presses that are a chain of steps run in turn by ONE queued run (T71-1 server chain runs, filesystem_chain.py):
#: a stage's survey and Derive. The page only follows the run's rows; leaving the page stops nothing.
#: T71-8a: "with-prerequisites" is a press with its missing prerequisites first (step_prerequisites), which stops at the
#: first step that does not finish.
CHAIN_PRESSES = frozenset({"stage-survey", "derive", "with-prerequisites"})
#: The presses that need the person's own Egeria session while they run. "layout-compare" is not one: it reads only what
#: Resource Explorer holds and walks the folder (layout_compare_run), and calls no Egeria.
NEEDS_SESSION = frozenset({"profile", "match-classes", "suggest-terms", "fingerprints", "layout-publish", "publish"})
#: A walk press's content work, said in its label: the walk that reads heads (Discovery) or hashes (Assessment).
CONTENT_WORDS = {"heads": "narrative heads", "hashes": "content hashes"}


def label(target: dict) -> str:
    """The press's words on its activity entry: "Detail every file", "Detail every file with content hashes (Assessment survey, step 1 of 6)".
    No " · " inside: the entry's summary is split on it."""
    from resource_explorer.filesystem_stage_surveys import EGERIA_SURVEY_PRESS, chain_label, chain_of

    what = WHAT.get(target.get("press"), "Press")
    if target.get("press") == "survey" and target.get("egeria_survey"):
        what = EGERIA_SURVEY_PRESS
    if target.get("press") == "stage-survey":
        from resource_explorer.filesystem_stage_surveys import STAGE_LABEL

        return f"{STAGE_LABEL.get(target.get('stage') or '', 'Stage')} survey"
    if target.get("press") == "with-prerequisites":
        labels = [s.get("label") or "" for s in (target.get("steps") or []) if isinstance(s, dict)]
        return ", then ".join(labels) if labels else what
    if target.get("press") == "layout-publish" and target.get("profile_id"):
        what = f"{what} ({target['profile_id']}, {target.get('mode') or 'advisory'})"
    elif target.get("press") == "layout-compare" and target.get("profile_id"):
        what = f"{what} ({target['profile_id']})"
    content = target.get("content") or ""
    if target.get("override"):
        from resource_explorer.hash_override import LABEL

        return LABEL           # S8g C2: its own words; never a stage survey's step
    if content in CONTENT_WORDS and (target.get("press"), content) in (("survey", "heads"), ("survey", "hashes"),
                                                                       ("measure", "hashes")):
        what = f"{what} with {CONTENT_WORDS[content]}"
    chain = chain_of(target.get("chain"))
    return f"{what} {chain_label(chain['stage'], chain['n'], chain['m'])}" if chain else what
#: Only one of these runs anywhere in Resource Explorer at a time.
ONE_AT_A_TIME_ACROSS_RE = frozenset({"read-narratives"})


def _reads_narratives(t: dict) -> bool:
    """Whether a press (or a chain, by one of its steps) reads narrative files in full: one at a time across RE."""
    if t.get("press") in ONE_AT_A_TIME_ACROSS_RE:
        return True
    return any((s or {}).get("press") in ONE_AT_A_TIME_ACROSS_RE for s in (t.get("steps") or []))


def _needs_session(t: dict) -> bool:
    """Whether a press (or a chain, by one of its steps) needs the person's own Egeria session while it runs."""
    if t.get("press") in NEEDS_SESSION or t.get("attach_first"):
        return True
    return any((s or {}).get("press") in NEEDS_SESSION for s in (t.get("steps") or []))


def _hhmm(iso: str) -> str:
    return (iso or "")[11:16]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _stale_cutoff() -> str:
    """A claimed or running row silent for longer than this is stale: it does not block a new press."""
    from resource_explorer.run_queue import HEARTBEAT_INTERVAL_SECONDS, STALE_AFTER_INTERVALS

    return (datetime.now(timezone.utc) - timedelta(seconds=HEARTBEAT_INTERVAL_SECONDS * STALE_AFTER_INTERVALS)).isoformat()


#: A press queued and still unclaimed after this long is ended visibly (never left 'queued' for ever): nobody consumes the kind
#: (a process with the loop off, or none running), so the person is told, and may press again.
QUEUED_BOUND_SECONDS = 600
UNCLAIMED_WORDS = ("not started: no worker took it within 10 minutes (the run queue may be off on this host). "
                   "Nothing was done; press again, or ask whoever runs this Resource Explorer.")


def expire_unclaimed(registry, slug: str, press: str, *, now: datetime | None = None) -> int:
    """End, with words, this file system's queued rows (and, for a narrative press, any file system's narrative rows) that no
    worker claimed within QUEUED_BOUND_SECONDS. Only 'queued' rows (a claimed or running one is the reconciler's)."""
    from resource_explorer import presser_hold

    cutoff = ((now or datetime.now(timezone.utc)) - timedelta(seconds=QUEUED_BOUND_SECONDS)).isoformat()
    ended = 0
    for row in registry.list_runs(kind=RUN_KIND, state="queued", limit=200):
        try:
            t = json.loads(row.get("target") or "{}")
        except (TypeError, ValueError):
            continue
        if (row.get("enqueued_at") or "") >= cutoff:
            continue
        if t.get("slug") != slug and not (press in ONE_AT_A_TIME_ACROSS_RE and _reads_narratives(t)):
            continue
        if registry.fail_queued_run(row["id"], UNCLAIMED_WORDS):
            presser_hold.release(row["id"])
            if row.get("result_ref"):
                what = label(t)
                registry.close_activity_if_running(row["result_ref"], "error", f"{what} · {UNCLAIMED_WORDS}")
            ended += 1
    return ended


def in_flight_words(existing: dict, slug: str, press: str) -> str:
    """Why a press is refused: what already runs, since when, for whom. Plain words, no ids."""
    t = existing.get("target_decoded") or {}
    what = label({k: v for k, v in t.items() if k != "chain"}) if t.get("press") in WHAT else "A press"
    state = existing.get("state") or "queued"
    when = _hhmm(existing.get("claimed_at") if state != "queued" and existing.get("claimed_at") else existing.get("enqueued_at") or "")
    verb = "queued" if state == "queued" else "running"
    if t.get("slug") == slug:
        return f"'{what}' is already {verb} on this file system (since {when}). Wait for it to finish."
    return (f"Another file system's narrative files are being read ('{what}' on {t.get('slug')}, since {when}); "
            "only one is read at a time. Press again when it has finished.")


def others_publish_words(existing: dict) -> str:
    """Why a Publish is refused while another person's is going: whose it is, and that this person's did not go."""
    who = existing.get("requested_by") or "someone else"
    return (f"{who}'s Publish is already going on this file system. Yours was not sent: your own rating and notes go only "
            "with your own Publish. Press Publish again when it has finished.")


def _open_activity(registry, slug: str, press: str, by: str, target: dict | None = None) -> str:
    """The press's one activity row, opened 'running' ("queued"); the run writes its end on this same row."""
    from resource_explorer.activity_logger import _now
    from resource_explorer.registry import ActivityEntry

    fs = registry.get_filesystem(slug)
    entry_id = str(uuid.uuid4())
    what = label(target or {"press": press})
    registry.write_activity(ActivityEntry(
        id=entry_id, ts=_now(), operation="publish" if press == "publish" else "discover",
        intent="enrichment" if press == "publish" else "discovery", entity_type="filesystem", entity_slug=slug,
        entity_name=fs.display_name if fs else slug, entity_location="", status="running",
        summary=f"{what} · by {by or 'an unnamed caller'} · queued",
        detail=json.dumps({"press": what, "press_id": press, "by": by, "stage": "queued", "queued_at": _now_iso(),
                           **({"content": (target or {}).get("content")} if (target or {}).get("content") else {}),
                           # S8g C2: who chose to go beyond the limits, the cost they were shown, and the ceiling
                           **({"override": {k: (target or {})["override"].get(k) for k in
                                            ("by", "chosen_at", "files", "bytes", "cost_shown", "ceiling")}}
                              if (target or {}).get("override") else {}),
                           **({"chain": (target or {}).get("chain")} if (target or {}).get("chain") else {}),
                           **({"chain_run": chain_run_of(target)} if press in CHAIN_PRESSES else {})})))
    return entry_id


def chain_run_of(target: dict | None, n: int = 0, step: str = "") -> dict:
    """A chain run's place, on its own activity row: {stage, m} and, once a step runs, {n, step}. Its own key, never
    `chain` (that is a single step's place in a stage survey, which the stage card reads)."""
    t = target or {}
    out: dict = {"press_id": t.get("press") or "", "stage": t.get("stage") or "", "m": len(t.get("steps") or [])}
    if n:
        out.update(n=n, step=step)
    return out


def enqueue(registry, slug: str, press: str, *, publish: bool = False, content: str = "",
            chain: dict | None = None, extra: dict | None = None) -> dict | None:
    """Queue one press. Returns the route's answer, or None when this press cannot be queued HERE (it needs the person's
    Egeria session and this process cannot hold it): the caller then answers exactly as it always did. Raises
    `HTTPException(409)` with the in-flight words when the press (or, for narratives, any narrative read) is in flight.

    A chain (CHAIN_PRESSES: a stage's survey, Derive) is ALWAYS queued, never None: it must outlive the page. Where one of
    its steps needs the person's session it is held as for a single press when this process can; where it cannot, the
    chain is queued without it and that step says so when its turn comes (filesystem_chain), the rest still running. A
    second press of the SAME chain while it is in flight answers that run (`status: "running"`, its activity id) rather
    than starting another, and so does the same person's second Publish. Another person's Publish is the 409, naming whose
    is running: a Publish sends the presser's own rating and notes, so theirs would not be in it. Anything else in flight
    on the file system is the 409, as for any press."""
    from fastapi import HTTPException

    from resource_explorer import presser_hold, run_queue
    from resource_explorer.a2a_auth import current_caller
    from resource_explorer.workflows.curate import CURATOR_ROLES

    if press not in WHAT:
        raise ValueError(f"unknown file system press {press!r}")
    by = run_queue.requested_by()
    expire_unclaimed(registry, slug, press)
    run_id = str(uuid.uuid4())
    from resource_explorer.filesystem_stage_surveys import chain_of

    target: dict = {"slug": slug, "press": press}
    if publish:
        target["publish"] = True
    if content:
        target["content"] = content
    if chain_of(chain):
        target["chain"] = chain_of(chain)
    for k, v in (extra or {}).items():
        target.setdefault(k, v)            # a press's own request fields (a layout publish's profile and mode)
    held = False
    is_chain = press in CHAIN_PRESSES
    if _needs_session(target):
        caller = current_caller.get()
        token = getattr(caller, "egeria_token", None)
        if by and run_queue.consumes_kind_here(RUN_KIND):
            held = presser_hold.hold(run_id, by, token)
        # Claim affinity: only THIS process (which holds the session) may claim the row while it is alive (non-secret;
        # `registry.claim_next_run` skips a row whose `held_by` is not the claiming process: registry.py, `claimable_by`).
        held_by = presser_hold.held_by_for(run_id) if held else None
        if held and not held_by:
            presser_hold.release(run_id)
            held = False
        if held:
            target["presser"] = by
            target["held_by"] = held_by
            role = (getattr(caller, "role", "") or "").lower()
            if role in CURATOR_ROLES:
                target["role"] = role        # seen at the press, for the checks the run makes as this person
        elif not is_chain or target.get("attach_first"):
            return None                          # an attach cannot be left out of the run: the page does it first instead
        else:
            target["session"] = "not held"          # its session steps say so when their turn comes

    def same(t: dict) -> bool:
        return t.get("slug") == slug or (_reads_narratives(target) and _reads_narratives(t))

    try:
        out = registry.enqueue_run_once(
            RUN_KIND, target, lock_key=RUN_KIND, same=same, stale_before=_stale_cutoff(),
            before_insert=lambda: _open_activity(registry, slug, press, by, target), requested_by=by, run_id=run_id)
    except BaseException:
        if held:
            presser_hold.release(run_id)
        raise
    if not out["created"]:
        if held:
            presser_hold.release(run_id)
        existing = out["existing"]
        t = existing.get("target_decoded") or {}
        if (press == "publish" and t.get("slug") == slug and t.get("press") == press
                and (existing.get("requested_by") or "") != by):
            raise HTTPException(status_code=409, detail=others_publish_words(existing))
        if (target.get("attach_first") and t.get("slug") == slug and t.get("press") == press
                and t.get("stage") == target.get("stage") and not t.get("attach_first")):
            raise HTTPException(status_code=409, detail=(
                "A Scouting survey is already going on this file system, and it does not attach the folder to Egeria. "
                "Nothing was attached. Press again when it has finished."))
        if ((is_chain or press == "publish") and t.get("slug") == slug and t.get("press") == press
                and (t.get("stage") or "") == (target.get("stage") or "") and existing.get("result_ref")):
            # The same chain, or Publish, is already going: the press shows that run, never a second one.
            return {"status": "running", "slug": slug, "press": press, "activity_id": existing["result_ref"],
                    "run_id": existing.get("id") or "", "words": in_flight_words(existing, slug, press)}
        raise HTTPException(status_code=409, detail=in_flight_words(existing, slug, press))
    log.info("enqueued %s %s for %s (activity %s)", RUN_KIND, press, slug, out["result_ref"])
    return {"status": "started", "slug": slug, "press": press, "activity_id": out["result_ref"], "run_id": run_id}


def _route_function(press: str):
    from resource_explorer.web.routes import filesystems as r

    return {"survey": r.run_filesystem_folder_survey, "measure": r.run_filesystem_walk_extensions,
            "read-narratives": r.run_filesystem_narrative_docs, "profile": r.run_filesystem_file_profiles,
            "match-classes": r.run_filesystem_class_match, "suggest-terms": r.run_filesystem_glossary_terms, "fingerprints": r.publish_filesystem_fingerprints,
            "layout-publish": r.queued_layout_publish, "layout-compare": r.queued_layout_compare,
            "discovery-contents": r.run_filesystem_discovery_contents, "publish": r.attach_root_folder}[press]


def _request_for(press: str, target: dict):
    """The request body the route would have received without `queued`."""
    from resource_explorer.web.routes import filesystems as r

    if press == "survey":
        return r.FolderSurveyRequest(publish=bool(target.get("publish")), content=target.get("content") or "")
    if press == "measure":
        return r.WalkExtensionsRequest(publish=bool(target.get("publish")), content=target.get("content") or "heads")
    if press == "profile" and target.get("in_a_chain"):
        return r.ProfileInAChain()
    if press == "layout-publish":
        return r.LayoutPublishBody(profile_id=target.get("profile_id") or "", mode=target.get("mode") or "advisory")
    if press == "layout-compare":
        return r.LayoutCompareBody(profile_id=target.get("profile_id") or "")
    if press == "publish":
        return r.AttachRootRequest(send_saved_items=True)
    return None


#: The running press's progress line, set by `run` around the press: `say_progress(words)` puts the words on the run's
#: activity row ("<press> · by <who> · <words>"), so the card's following line shows how far a long press has got.
_progress: ContextVar = ContextVar("filesystem_press_progress", default=None)


def say_progress(words: str) -> None:
    sink = _progress.get()
    if sink is not None:
        try:
            sink(words)
        except Exception:  # progress is best effort; the press goes on
            log.debug("progress line not written", exc_info=True)


def _close(registry, entry_id: str, what: str, by: str, status: str, words: str, publish: bool, press: str,
           chain: dict | None = None, content: str = "", sent: dict | None = None) -> None:
    # `content` (heads, hashes) is kept so the row names its step, and so its stage (stage_of_run, S8g B2).
    registry.update_activity_status(
        entry_id, status, summary=f"{what} · by {by or 'an unnamed caller'} · {words}",
        detail=json.dumps({"press": what, "press_id": press, "by": by, "stage": "finished", "finished_at": _now_iso(),
                           **({"content": content} if content else {}), **(sent or {}),
                           **({"chain": chain} if chain else {}), **({"error": words} if status != "ok" else {})}))


def run(target: dict, result_ref: str):
    """The run-queue handler: call the press's own route function, as the requester, and say how it came out on the row."""
    import time
    from contextlib import nullcontext

    from fastapi import HTTPException

    from resource_explorer import presser_hold
    from resource_explorer.registry import ProjectRegistry
    from resource_explorer.run_queue import RunOutcome, current_run, requested_by

    if target.get("press") in CHAIN_PRESSES:
        from resource_explorer import filesystem_chain

        return filesystem_chain.run_chain(target, result_ref)
    from resource_explorer.run_reconciler import process_identity

    slug, press = target["slug"], target["press"]
    what = label(target)
    chain = target.get("chain")
    registry = ProjectRegistry()
    by = requested_by()
    run_id = (current_run.get() or {}).get("id") or ""
    registry.update_activity_status(
        result_ref, "running", summary=f"{what} · by {by or 'an unnamed caller'} · started {_hhmm(_now_iso())}",
        detail=json.dumps({"press": what, "press_id": press, "by": by, "stage": "started", "started_at": _now_iso(),
                           # who runs it (the claim stamped it; this write keeps it), so a run lost to a restart is
                           # found and said ("Interrupted") by the activity reconciler, never left 'running'
                           "_runner": process_identity(), **({"chain": chain} if chain else {}),
                           **({"content": target["content"]} if target.get("content") else {})}))
    fn = _route_function(press)
    meta = getattr(fn, "press_meta", None)
    outcome_of = meta[1] if meta else None
    publish = bool(meta[2]) if meta else False
    pressed = presser_hold.pressed_run(run_id, target.get("presser") or "") if press in NEEDS_SESSION else nullcontext()
    try:
        with pressed:
            # The session-needing presses run INSIDE the person's held session; a run claimed where it is not held
            # raises PresserSignInExpired before anything is sent (the existing sign-in-expired words).
            with (presser_hold.publishing_as_presser() if press in NEEDS_SESSION else nullcontext(),
                  presser_hold.with_portal_role(target.get("role") or "")):
                inner = getattr(fn, "__wrapped__", fn)
                req = _request_for(press, target)
                started = time.monotonic()
                token = _progress.set(lambda words: registry.update_activity_status(
                    result_ref, "running", summary=f"{what} · by {by or 'an unnamed caller'} · {words}"))
                over = None
                if target.get("override"):
                    # S8g C2: this run only, past the caps (never past the ceiling); continues and can be cancelled
                    from resource_explorer import hash_override
                    from resource_explorer.surveyors.filesystem.walk_extensions import HASH_OVERRIDE

                    over = HASH_OVERRIDE.set(hash_override.build(registry, slug, target["override"], result_ref))
                try:
                    result = inner(slug, req) if req is not None else inner(slug)
                finally:
                    _progress.reset(token)
                    if over is not None:
                        HASH_OVERRIDE.reset(over)
                        hash_override.finished(registry, result_ref)
                seconds = time.monotonic() - started
    except presser_hold.PresserSignInExpired as exc:
        words = f"not done · {exc}"
        _close(registry, result_ref, what, by, "error", words, publish, press, chain, target.get("content") or "")
        return RunOutcome(state="failed", error=str(exc))
    except HTTPException as exc:
        words = f"refused · {str(exc.detail)[:200]}"
        _close(registry, result_ref, what, by, "error", words, publish, press, chain, target.get("content") or "")
        return RunOutcome(state="failed", error=str(exc.detail)[:200])
    except SourceChanged as exc:
        words = f"refused · {exc}"           # the path now comes from another source: nothing was read
        _close(registry, result_ref, what, by, "error", words, publish, press, chain, target.get("content") or "")
        return RunOutcome(state="failed", error=str(exc))
    except Exception as exc:  # noqa: BLE001 -- said in words on the row; the run is failed, not lost
        log.exception("%s %s on %s failed", RUN_KIND, press, slug)
        words = f"failed · {type(exc).__name__}: {str(exc)[:160]}"
        _close(registry, result_ref, what, by, "error", words, publish, press, chain, target.get("content") or "")
        return RunOutcome(state="failed", error=words)
    from resource_explorer.web.routes.filesystems import record_press_cost

    record_press_cost(slug, press, seconds, result, content=target.get("content") or "")
    try:
        said = outcome_of(result) if outcome_of else "done"
    except Exception:  # noqa: BLE001 -- the words are best effort, as in the route's own decorator
        said = "done"
    status, words = said if isinstance(said, tuple) else ("ok", said)
    # What a Publish sent and what did not go: the page reads it from this row, whoever is looking when it ends.
    sent = {k: result[k] for k in ("sent_state", "sent_words", "sent_failures")
            if press == "publish" and isinstance(result, dict) and k in result}
    _close(registry, result_ref, what, by, status, words, publish, press, chain, target.get("content") or "", sent)
    # "triggered": Egeria's survey was sent, which is all this press does; its report is read back when it finishes.
    done = status in ("ok", "triggered")
    return RunOutcome(state="succeeded" if done else "failed", error="" if done else str(words))
