"""T71-6 S3b: a repository's one Publish as ONE queued server run, so leaving Curate does not stop it.

S3 gave a repository ONE Publish press, on the Describe summary line, that runs three parts in strict order (the owner's
option A, 2026-12-12): the report (POST .../publish-report), the curate commit (POST .../curate/commit), the architecture
publish (POST .../architecture/publish). The page held the order, so leaving the page stopped every part that had not
started: rule C3, "no wait at the screen", broken. Here the press enqueues ONE `repo_publish_chain` run and the run queue
runs the three parts here, in turn, calling the same functions each part's own press calls, so what is written does not
change (the commit publishes the report's snapshot again, as it did: the accepted cost of option A).

  1. report        repo_publish.publish_report, as the person who pressed (their session, held: `presser_hold`), as the
                   synchronous press writes it. The press's re-read decides it: a part of it that failed (the report row
                   "not published", a tag, the group, feedback, a documentation source) is "report not finished".
  2. contents      start_curate_commit (the commit press's own checks, record and activity row; its checks as the person),
                   then the commit run's own handler and closing words. The page sends the commit's selection, or why its
                   commit is blocked (skipped, said, the rest still runs).
  3. architecture  the plan as it stands when this part starts (as the page read it after the commit), each item authorized
                   as the person (prepare_publish), then the publish run's own handler and closing words.

A part that FAILS stops the rest, and the chain's row says which part failed and that the later ones did not run. A part
with nothing to do is skipped and said. The chain's own row carries every part's words, joined " · ", as the summary line
said them; each part also keeps its own activity row, as its own press writes it.

Where it can run: the report writes as the person, so the person's session must be held for the run, which this process
can do only when it also consumes this kind (`run_queue.consumes_kind_here`, the rule every session-needing queued press
follows). Where it cannot, `enqueue` returns None and the page runs the three parts itself, as S3 did, and says that
leaving stops it. It is never sent as the service account in the person's place.

One run per repository: a second press while one is going answers THAT run (the page follows it), never a second one. A
run lost to a restart is ended "interrupted" by the activity reconciler (every row here records its runner), never left
running and never said as finished.
"""
from __future__ import annotations

import dataclasses
import json
import logging
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

log = logging.getLogger(__name__)

RUN_KIND = "repo_publish_chain"
PRESS_ID = "repo-publish"
WHAT = "Publish"
#: The parts, in order; the chain's row counts them as its steps.
PARTS = ("report", "contents", "architecture")

#: The words when the run cannot be queued here: the page then runs the parts itself.
NOT_QUEUED_WORDS = ("runs in this page: this Resource Explorer cannot keep your Egeria session for a queued run, "
                    "so leaving the page stops the parts not yet started")


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _stale_cutoff() -> str:
    from resource_explorer.run_queue import HEARTBEAT_INTERVAL_SECONDS, STALE_AFTER_INTERVALS

    return (datetime.now(UTC) - timedelta(seconds=HEARTBEAT_INTERVAL_SECONDS * STALE_AFTER_INTERVALS)).isoformat()


def _open_row(registry, slug: str, by: str) -> str:
    from resource_explorer.activity_logger import _now
    from resource_explorer.registry import ActivityEntry

    project = registry.get(slug)
    entry_id = str(uuid.uuid4())
    registry.write_activity(ActivityEntry(
        id=entry_id, ts=_now(), operation="publish", intent="curate", entity_type="repo", entity_slug=slug,
        entity_name=(project.display_name if project else slug), entity_location=(project.github_url if project else ""),
        status="running", summary=f"{WHAT} · by {by or 'an unnamed caller'} · queued",
        detail=json.dumps({"press": WHAT, "press_id": PRESS_ID, "by": by, "stage": "queued", "queued_at": _now_iso(),
                           "chain_run": {"press_id": PRESS_ID, "m": len(PARTS)}})))
    return entry_id


def others_publish_words(existing: dict) -> str:
    """Why a Publish is refused while another person's is going: whose it is, and that this person's did not go."""
    who = existing.get("requested_by") or "someone else"
    return (f"{who}'s Publish is already going on this repository. Yours was not sent: what you chose to publish, and "
            "your own rating and notes, go only with your own Publish. Press Publish again when it has finished.")


class OthersPublish(Exception):
    """Another person's Publish is going on the repository (`others_publish_words`)."""


def enqueue(registry, slug: str, *, without_project: bool = False, commit: dict | None = None) -> dict | None:
    """Queue the one Publish. `{status: "started", activity_id, run_id}`; this person's run already going on the
    repository answers THAT run (`status: "running"`, its activity id), and another person's raises OthersPublish: a run
    sends only what the person who pressed it chose. None when the person's session cannot be held here (the
    caller answers "not queued" and the page runs the parts itself). Called inside the person's request, after the
    report's own access check (the route)."""
    from resource_explorer import presser_hold, run_queue
    from resource_explorer.a2a_auth import current_caller
    from resource_explorer.workflows.curate import CURATOR_ROLES

    by = run_queue.requested_by()
    caller = current_caller.get()
    token = getattr(caller, "egeria_token", None)
    if not by or not token or not run_queue.consumes_kind_here(RUN_KIND):
        return None
    run_id = str(uuid.uuid4())
    if not presser_hold.hold(run_id, by, token):
        return None
    # Claim affinity: only THIS process (which holds the session) claims the row while it is alive (non-secret).
    held_by = presser_hold.held_by_for(run_id)
    if not held_by:
        presser_hold.release(run_id)
        return None
    role = (getattr(caller, "role", "") or "").lower()
    target = {"slug": slug, "without_project": bool(without_project), "commit": commit if isinstance(commit, dict) else None,
              "presser": by, "held_by": held_by,
              # A Portal curator/admin seen at the press is carried to the checks the run makes as the person, as
              # prepare_publish carries it to the architecture run (`portal_role`); nothing else about them is.
              **({"role": role} if role in CURATOR_ROLES else {})}
    try:
        out = registry.enqueue_run_once(
            RUN_KIND, target, lock_key=RUN_KIND, same=lambda t: t.get("slug") == slug, stale_before=_stale_cutoff(),
            before_insert=lambda: _open_row(registry, slug, by), requested_by=by, run_id=run_id)
    except BaseException:
        presser_hold.release(run_id)
        raise
    if not out["created"]:
        presser_hold.release(run_id)
        existing = out["existing"]
        if (existing.get("requested_by") or "") != by:
            raise OthersPublish(others_publish_words(existing))
        when = str(existing.get("claimed_at") or existing.get("enqueued_at") or "")[11:16]
        return {"status": "running", "slug": slug, "activity_id": existing.get("result_ref") or "",
                "run_id": existing.get("id") or "",
                "words": f"a Publish is already going for this repository (since {when}): following it"}
    log.info("enqueued %s for %s (activity %s)", RUN_KIND, slug, out["result_ref"])
    return {"status": "started", "slug": slug, "activity_id": out["result_ref"], "run_id": run_id}


@contextmanager
def _as_person(target: dict, run_id: str):
    """The block runs as the person who pressed, from their held session (`presser_hold`), with the Portal role seen at
    the press. Raises PresserSignInExpired BEFORE the block when the session is not there: nothing runs, and never as
    the service account."""
    from resource_explorer import presser_hold
    from resource_explorer.a2a_auth import current_caller

    with presser_hold.pressed_run(run_id, target.get("presser") or ""), presser_hold.publishing_as_presser():
        role = target.get("role")
        reset = current_caller.set(dataclasses.replace(current_caller.get(), role=role)) if role else None
        try:
            yield
        finally:
            if reset is not None:
                current_caller.reset(reset)


def _say(registry, result_ref: str, by: str, status: str, tail: str, detail: dict) -> None:
    from resource_explorer.run_reconciler import process_identity

    registry.update_activity_status(result_ref, status, summary=f"{WHAT} · by {by or 'an unnamed caller'} · {tail}",
                                    detail=json.dumps({**detail, "_runner": process_identity()}))


def report_failures(out: dict, st: dict) -> list[str]:
    """The report part's failures, as the page's `pressFailures` (publish.js) reads them: the re-read report row, the
    viewer's feedback, and what the press says it sent."""
    f: list[str] = []
    row = (st or {}).get("row") or {}
    if row.get("word") == "not published":
        f.append(f"report not published · {row.get('first') or 'Egeria gave no sentence'}")
    for i in (((st or {}).get("goes_out") or {}).get("feedback") or []):
        if i.get("state") in ("not_sent", "not_permitted"):
            f.append(f"{'your rating' if i.get('kind') == 'rating' else 'your note'} · {i.get('word') or ''}")
    sent = (out or {}).get("sent") or {}
    findable = sent.get("findable") or {}
    if findable.get("error"):
        f.append(f"tags and group not sent · {findable['error']}")
    for i in findable.get("failed") or []:
        f.append(f"{i.get('kind')} {i.get('name')} · {i.get('word')}")
    docs = sent.get("doc_sources") or {}
    if docs.get("error"):
        f.append(f"documentation sources not sent · {docs['error']}")
    for d in docs.get("failed") or []:
        f.append(f"documentation source not sent · {d.get('error') or 'failed'}")
    if (sent.get("feedback") or {}).get("error"):
        f.append(f"your feedback not sent · {sent['feedback']['error']}")
    return f


def _report(registry, target: dict, run_id: str) -> dict:
    """Part 1. {state, word, gate?, failures?}"""
    from resource_explorer import presser_hold, repo_publish

    slug, presser = target["slug"], target.get("presser") or ""
    try:
        with _as_person(target, run_id):
            out = repo_publish.publish_report(registry, slug, presser, without_project=bool(target.get("without_project")))
    except presser_hold.PresserSignInExpired:
        return {"state": "failed", "word": "report not sent · your sign-in expired · press Publish again"}
    except repo_publish.AlreadyRunning:
        return {"state": "failed", "word": "a report publish is already running"}
    except Exception as exc:
        log.exception("%s on %s: the report failed", RUN_KIND, slug)
        return {"state": "failed", "word": f"report not published · {type(exc).__name__}: {str(exc)[:160]}"}
    if out.get("gate") == "context_required":
        # The tags, group and feedback still went (the gate stops the report only); the page draws the project choice.
        return {"state": "failed", "word": "report needs a project", "gate": "context_required"}
    if out.get("gate") == "no_survey":
        return {"state": "failed", "word": "no survey kept · no report"}
    try:
        st = repo_publish.publish_state(registry, slug, viewer=presser)
    except Exception as exc:  # noqa: BLE001
        return {"state": "failed", "word": f"report sent · its state not read · {type(exc).__name__}"}
    failures = report_failures(out, st)
    if failures:
        return {"state": "failed", "word": "report not finished", "failures": failures}
    return {"state": "done", "word": "report sent"}


def _run_inline(registry, kind: str, handler, run_target: dict, activity_id: str):
    """Run another kind's own handler here, in turn, on the row its press opened, and close that row with that kind's
    own words, as the queue would: the same writes and the same row as its own press makes."""
    from resource_explorer import run_queue
    from resource_explorer.run_reconciler import process_identity

    registry.set_activity_runner(activity_id, process_identity())
    try:
        outcome = handler(run_target, activity_id)
    except Exception as exc:
        log.exception("%s: inline %s failed", RUN_KIND, kind)
        outcome = run_queue.RunOutcome(state="failed", error=f"{type(exc).__name__}: {str(exc)[:300]}")
    run_queue._close_activity(registry, activity_id, kind, run_target, outcome)
    return outcome


def _contents(registry, target: dict, run_id: str) -> dict:
    """Part 2: the curate commit, from the selection the page sent."""
    from fastapi import HTTPException

    from resource_explorer import presser_hold, run_queue
    from resource_explorer.web.routes.projects import CurateSelection, start_curate_commit

    c = target.get("commit")
    if not isinstance(c, dict):
        return {"state": "skipped", "word": "contents not read yet"}
    if "skip" in c:
        why = str(c.get("skip") or "").strip()
        return {"state": "skipped", "word": f"contents skipped{f' · {why}' if why else ''}"}
    body = CurateSelection(confirm=list(c.get("confirm") or []), data_files=False,
                           resurvey_stale=bool(c.get("resurvey_stale")))
    try:
        with _as_person(target, run_id):
            rec, activity_id, _project = start_curate_commit(registry, target["slug"], body, target.get("presser") or "")
    except presser_hold.PresserSignInExpired:
        return {"state": "failed", "word": "contents not finished · your sign-in expired · press Publish again"}
    except HTTPException as exc:
        # The commit press's own words for a refusal (curate.js runCommit).
        why = ("not permitted · sign in to publish" if exc.status_code == 401
               else f"not permitted · {exc.detail}" if exc.status_code in (403, 409) else f"not published: {exc.detail}")
        return {"state": "failed", "word": f"contents not finished · {why}"}
    run_target = {"slug": target["slug"], "curation_id": rec["id"]}
    outcome = _run_inline(registry, "curate_commit", run_queue._handle_curate_commit, run_target, activity_id)
    if outcome.state != "succeeded":
        return {"state": "failed", "word": "contents not finished", "curation_id": rec["id"]}
    return {"state": "done", "word": "contents published", "curation_id": rec["id"]}


def _architecture(registry, target: dict, run_id: str) -> dict:
    """Part 3: the accepted components and blueprints, as the plan lists them when this part starts."""
    from resource_explorer import presser_hold, run_queue
    from resource_explorer.architecture_publish import (
        FAILED,
        PublishAlreadyRunning,
        last_results,
        prepare_publish,
        publish_plan,
    )
    from resource_explorer.workflows.curate import CurationDenied

    slug = target["slug"]
    try:
        plan = publish_plan(registry, slug)
    except Exception as exc:  # noqa: BLE001
        return {"state": "failed", "word": f"architecture not read · {type(exc).__name__}: {str(exc)[:160]}"}
    n = len(plan["components"]["to_write"]) + len(plan["blueprints"]["to_write"])
    if not n:
        return {"state": "skipped", "word": "architecture: nothing accepted waiting"}
    try:
        with _as_person(target, run_id):
            from resource_explorer.web.routes.curate import _authorize_publish_item
            from resource_explorer.zone_access import EgeriaAccessReader

            reader = EgeriaAccessReader(cache_elements=True)
            prep = prepare_publish(registry, registry.get(slug), plan, in_chain=True,
                                   authorize=lambda kind, key: _authorize_publish_item(registry, slug, kind, key,
                                                                                       reader=reader))
    except presser_hold.PresserSignInExpired:
        return {"state": "failed", "word": "architecture not published · your sign-in expired · press Publish again"}
    except PublishAlreadyRunning:
        return {"state": "failed", "word": "architecture: a publish is already running"}
    except CurationDenied as exc:
        return {"state": "failed", "word": f"architecture not permitted · {exc}"}
    except Exception as exc:  # noqa: BLE001
        return {"state": "failed", "word": f"architecture not published · {type(exc).__name__}: {str(exc)[:160]}"}
    if prep["target"] is None:
        return {"state": "skipped", "word": "architecture: nothing accepted waiting"}
    _run_inline(registry, "publish_architecture", run_queue._handle_publish_architecture, prep["target"],
                prep["activity_id"])
    # The word follows the re-read results, as the page's did, never the press.
    try:
        after = last_results(registry, slug)
    except Exception:  # noqa: BLE001
        return {"state": "failed", "word": "architecture sent · its results not read"}
    bad = [r for r in (after or {}).get("items") or [] if r.get("status") in (FAILED, "not_permitted")]
    if bad or (after or {}).get("missing"):
        return {"state": "failed", "word": f"architecture: {len(bad) or 'some'} not written"}
    return {"state": "done", "word": f"architecture: {n} written"}


PART_FNS = {"report": _report, "contents": _contents, "architecture": _architecture}


def run_chain(target: dict, result_ref: str):
    """The run-queue handler: the three parts in strict order, here. A failed part stops the rest."""
    from resource_explorer.registry import ProjectRegistry
    from resource_explorer.run_queue import RunOutcome, current_run, requested_by

    registry = ProjectRegistry()
    by = requested_by()
    run_id = (current_run.get() or {}).get("id") or ""
    m = len(PARTS)
    base = {"press": WHAT, "press_id": PRESS_ID, "by": by}
    said: list[str] = []
    parts: dict[str, dict] = {}
    failed_part = ""
    for n, part in enumerate(PARTS, start=1):
        _say(registry, result_ref, by, "running", " · ".join([*said, f"{part} publishing…"]),
             {**base, "stage": "started", "started_at": _now_iso(), "parts": parts,
              "chain_run": {"press_id": PRESS_ID, "m": m, "n": n, "step": part}})
        try:
            got = PART_FNS[part](registry, target, run_id)
        except Exception as exc:
            log.exception("%s on %s: part %s raised", RUN_KIND, target.get("slug"), part)
            got = {"state": "failed", "word": f"{part} failed · {type(exc).__name__}: {str(exc)[:160]}"}
        parts[part] = got
        said.append(got["word"])
        if got["state"] == "failed":
            failed_part = part
            later = PARTS[n:]
            if later:
                said.append(f"{' and '.join(later)} not run")
            break
    words = " · ".join(said)
    detail = {**base, "stage": "finished", "finished_at": _now_iso(), "parts": parts, "words": words,
              "chain_run": {"press_id": PRESS_ID, "m": m},
              **({"failed_part": failed_part, "error": words} if failed_part else {}),
              **({"report_gate": parts["report"]["gate"]} if parts.get("report", {}).get("gate") else {})}
    _say(registry, result_ref, by, "error" if failed_part else "ok", words, detail)
    return RunOutcome(state="failed" if failed_part else "succeeded", error=words[:2000] if failed_part else "")
