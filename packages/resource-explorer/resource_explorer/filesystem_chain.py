"""T71-1: a file system's multi-step presses as ONE queued server run (a stage's survey, Derive).

Before this, the page drove the chain: it started one queued run per step, in turn, and leaving the page stopped every step
that had not started yet. Now the press enqueues ONE `filesystem_press_run` row (`filesystem_press.enqueue`, press
"stage-survey" with its stage, or "derive") whose target carries the plan's steps as they stood when pressed, and the run
queue runs them here, in turn, in the worker:

  * a "check" step calls Check again's own route function (it writes its own row, with its place in the survey);
  * a "press" step opens its own row and runs through `filesystem_press.run`, exactly as the single queued press does;
  * an "analysis" step opens its own row and runs `execute_and_record_filesystem_analysis`, as its queued run does.

Every step keeps the row it had ("<step> (<Stage> survey, step n of m)"); a failed step is recorded and the rest still run.
The chain's own row (opened at enqueue) says which step is running, and at its end how many ran and which did not finish.
The page only follows that row (`followPress`); a page you come back to finds it (`findRunningPress`).

A step that needs the person's own Egeria session (Profile data files, Match data classes) runs inside the session the
press held, as the single queued press does. Where the press could not hold it (this deployment's web process does not
consume the run queue), that step is not run and says why, in its own row: it is never sent as the service account.
"""
from __future__ import annotations

import json
import logging
from datetime import UTC

log = logging.getLogger(__name__)

#: A session step's words when the chain could not hold the person's Egeria session. It is not run: never run as the
#: service account in the person's place. The single press still runs it in the person's own request.
NO_SESSION_WORDS = ("not run: it needs your own Egeria session, which this Resource Explorer cannot keep for a queued run · "
                    "press '{label}' on its own")


def steps_of_stage(registry, slug: str, stage: str) -> list[dict]:
    """The stage survey's steps as the card shows them now (filesystem_stage_surveys.steps_for, by who leads), each
    {id, label, kind, press, content, analysis_id}. Kept in the run's target: the run does what the person was shown."""
    from resource_explorer import file_reach
    from resource_explorer.filesystem_stage_surveys import _lead, steps_for

    fork = file_reach.fork_for(registry, registry.get_filesystem(slug))
    return [{"id": s.id, "label": s.label, "kind": s.kind, "press": s.press, "content": s.content,
             "analysis_id": s.analysis_id} for s in steps_for(stage, _lead(fork))]


def steps_of_derive(registry, slug: str) -> list[dict]:
    """Derive's steps: every installed derived step, when the newest walk kept its per-file rows (the card's own rule,
    fs-survey.js `derivable`). [] when there is nothing to derive."""
    from resource_explorer.folder_survey_view import folder_survey_view
    from resource_explorer.survey_memo import SurveyMemo

    view = folder_survey_view(SurveyMemo(registry), slug)
    ext = view.get("extensions") or {}
    if not ((ext.get("rows") or {}).get("kept")):
        return []
    # Labelled by the step's id, as the page's Derive said a failure ("<id>: <why>").
    return [{"id": s["analysis_id"], "label": s["analysis_id"], "kind": "analysis", "press": "",
             "content": "", "analysis_id": s["analysis_id"]}
            for s in ((view.get("derived") or {}).get("steps") or []) if s.get("installed") and s.get("analysis_id")]


def _step_chain(stage: str, n: int, m: int) -> dict | None:
    """A step's place in its stage's survey ({stage, n, m}); None for Derive, whose steps keep their own plain rows."""
    from resource_explorer.filesystem_stage_surveys import chain_of

    return chain_of({"stage": stage, "n": n, "m": m}) if stage else None


def _stage_of_step(step: dict, stage: str) -> str:
    """The stage a chain step belongs to (T71-3): its stage survey's own stage, else the stage that holds the step."""
    from resource_explorer.filesystem_stage_surveys import stage_of_run

    return stage or stage_of_run({"press_id": step.get("press") or "", "content": step.get("content") or "",
                                  "analysis_id": step.get("analysis_id") or "", "step_id": step.get("id") or ""})


def _failure_of_row(registry, entry_id: str) -> str:
    """Why a step's row says it did not finish ('' when it finished): its own error words, else its summary."""
    row = registry.get_activity(entry_id) if entry_id else None
    if not row:
        return "its activity row could not be read"
    if (row.get("status") or "").lower() in ("ok", "success", "succeeded", "done"):
        return ""
    try:
        detail = json.loads(row.get("detail") or "{}") if isinstance(row.get("detail"), str) else (row.get("detail") or {})
    except ValueError:
        detail = {}
    words = str((detail or {}).get("error") or "").strip()
    if not words:
        parts = str(row.get("summary") or "").split(" · ")
        words = " · ".join(p for p in parts[1:] if not p.startswith("by ")) or str(row.get("summary") or "")
    return words or "no reason recorded"


def _run_check(slug: str, chain: dict | None) -> str:
    """Check again as a step: its own route function, which writes its own row with its place. '' or the failure."""
    from fastapi import HTTPException

    from resource_explorer.web.routes import filesystems as r

    try:
        r.check_filesystem_reach(slug, r.ReachCheckRequest(chain=chain))
    except HTTPException as exc:
        return f"refused · {str(exc.detail)[:200]}"
    except Exception as exc:  # noqa: BLE001 -- the decorator wrote the row; the chain goes on
        return f"failed · {type(exc).__name__}: {str(exc)[:160]}"
    return ""


def _attach_first(target: dict) -> str:
    """Attach the root folder as the person who pressed, by the attach press's own route function (it writes its own row,
    and sends nothing but the folder). '' when the steps may follow, else why nothing is surveyed."""
    from fastapi import HTTPException

    from resource_explorer import presser_hold
    from resource_explorer.run_queue import current_run
    from resource_explorer.web.routes import filesystems as r

    run_id = (current_run.get() or {}).get("id") or ""
    try:
        with (presser_hold.pressed_run(run_id, target.get("presser") or ""), presser_hold.publishing_as_presser(),
              presser_hold.with_portal_role(target.get("role") or "")):
            out = r.attach_root_folder(target["slug"])
    except presser_hold.PresserSignInExpired as exc:
        return f"The root folder was not attached to Egeria: {exc}. Nothing was surveyed."
    except HTTPException as exc:
        return f"The root folder was not attached to Egeria: {str(exc.detail)[:300]}. Nothing was surveyed."
    except Exception as exc:  # noqa: BLE001 -- the press wrote its own row; the run ends here and says why
        log.warning("attaching %s before its overview failed", target["slug"], exc_info=True)
        return f"The root folder was not attached to Egeria: {type(exc).__name__}: {str(exc)[:200]}. Nothing was surveyed."
    if out.get("state") != "attached":
        why = str(out.get("why") or "")
        return f"The root folder was not confirmed in Egeria{': ' + why if why else ''}. Nothing was surveyed."
    if out.get("reach_error"):
        return f"The reach check could not run ({out['reach_error']}). Nothing was surveyed."
    reach = out.get("reach") or {}
    if reach.get("decided") and not reach.get("surveyor"):
        return f"The reach check says: {reach.get('sentence') or reach.get('state')}. Nothing was surveyed."
    return ""


#: Said at the end of a run that sent Egeria's survey and did not wait for it.
EGERIA_SENT_WORDS = "Egeria's folder survey was sent · its report is read back when it finishes"


def _run_press(registry, target: dict, step: dict, chain: dict | None, by: str, sent: list | None = None) -> str:
    """A walk or read press as a step: its own row (as the single queued press opens it), then `filesystem_press.run`.
    '' or the failure. A step that only sent a survey to Egeria did its work; its label is added to `sent`."""
    from resource_explorer import filesystem_press as fp
    from resource_explorer.filesystem_stage_surveys import EGERIA_SURVEY_PRESS

    step_target: dict = {"slug": target["slug"], "press": step["press"]}
    if step["press"] == "profile":
        step_target["in_a_chain"] = True         # it waits for Egeria's reports: the next step reads the columns
    if step.get("content"):
        step_target["content"] = step["content"]
    if step.get("profile_id"):
        step_target["profile_id"] = step["profile_id"]
    if step["press"] == "survey" and step.get("label") == EGERIA_SURVEY_PRESS:
        step_target["egeria_survey"] = True      # the step submits Egeria's survey: its entry says so, not "Detail every file"
    if chain:
        step_target["chain"] = chain
    if target.get("presser"):
        step_target["presser"] = target["presser"]
        if target.get("role"):
            step_target["role"] = target["role"]
    row = fp._open_activity(registry, target["slug"], step["press"], by, step_target)
    if step["press"] in fp.NEEDS_SESSION and not target.get("presser"):
        words = NO_SESSION_WORDS.format(label=step["label"])
        fp._close(registry, row, fp.label(step_target), by, "error", words, False, step["press"], chain,
                  step.get("content") or "")
        return words
    outcome = fp.run(step_target, row)
    if sent is not None and outcome.state == "succeeded" and (registry.get_activity(row) or {}).get("status") == "triggered":
        sent.append(step["label"])
    return "" if outcome.state == "succeeded" else (_failure_of_row(registry, row) or outcome.error or "did not finish")


#: How long the wait for Egeria's Folder Survey report lasts, and how often it reads back meanwhile.
AWAIT_EGERIA_SECONDS = 30 * 60
AWAIT_EGERIA_POLL_SECONDS = 15


def _await_egeria(registry, slug: str, step: dict, *, clock=None, sleep=None, refresh=None) -> str:
    """Wait for the Egeria Folder Survey the step before submitted: read back what is in flight (as the card's refresh
    does) until a report newer than the profile's latest publish is stored. "" when it is; otherwise the words why not:
    the survey ended with no such report, or it had not finished in AWAIT_EGERIA_SECONDS (it goes on in Egeria, and
    Compare can be pressed when it has). `clock`, `sleep` and `refresh` are for tests."""
    import time

    from resource_explorer import native_survey_run as nsr
    from resource_explorer import step_prerequisites as sp

    clock = clock or time.monotonic
    sleep = sleep or time.sleep
    profile_id = step.get("profile_id") or ""

    def _refresh() -> bool:
        """Read back what is in flight; whether anything still is."""
        from resource_explorer.web.routes.native_surveys import _port, _technology_type

        rows = nsr.native_survey_rows(registry, "filesystem", slug, _technology_type("filesystem"))
        if not any(r.get("in_flight") for r in rows):
            return False
        with nsr.port_session(_port()) as port:
            nsr.refresh_resource(registry, port, "filesystem", slug)
        return any(r.get("in_flight") for r in nsr.native_survey_rows(registry, "filesystem", slug,
                                                                       _technology_type("filesystem")))

    refresh = refresh or _refresh
    deadline = clock() + AWAIT_EGERIA_SECONDS
    while True:
        if sp.egeria_surveyed_since_publish(registry, slug, profile_id=profile_id):
            return ""
        in_flight = refresh()
        if sp.egeria_surveyed_since_publish(registry, slug, profile_id=profile_id):
            return ""
        if not in_flight:
            return ("Egeria's folder survey ended without a report newer than the layout's publish: see Egeria's own "
                    "surveys on this card")
        if clock() >= deadline:
            return (f"Egeria's folder survey had not finished after {AWAIT_EGERIA_SECONDS // 60} minutes: it goes on in "
                    "Egeria · press Compare when it has")
        sleep(AWAIT_EGERIA_POLL_SECONDS)


def _run_analysis(registry, slug: str, step: dict, chain: dict | None) -> str:
    """A derived step: its own row (as its run route opens it), validated as that route validates, then run here."""
    from resource_explorer.activity_logger import log_analysis_run
    from resource_explorer.filesystem_stage_surveys import chain_label
    from resource_explorer.run_reconciler import process_identity
    from resource_explorer.surveyors import survey_step_host
    from resource_explorer.workflows.analysis import (
        execute_and_record_filesystem_analysis,
        filesystem_library_step_key,
    )

    aid = step["analysis_id"]
    fs = registry.get_filesystem(slug)
    tail = f" {chain_label(chain['stage'], chain['n'], chain['m'])}" if chain else ""
    row = log_analysis_run(registry, "filesystem", slug, fs.display_name if fs else slug, "running",
                           f"Running '{aid}' on {slug}…{tail}", aid, published=None, runner=process_identity(),
                           **({"extra": {"chain": chain}} if chain else {}))
    key = filesystem_library_step_key(aid)
    missing = ("is not a file system analysis this run can start" if not key
               else survey_step_host.library_step_missing_reason(key, "filesystem"))
    if missing:
        words = f"'{aid}' {missing}" if not key else str(missing)
        registry.update_activity_status(row, "error", summary=f"{words}{tail}", detail=json.dumps(
            {"analysis_id": aid, "published": None, "error": words, **({"chain": chain} if chain else {})}))
        return words
    result = execute_and_record_filesystem_analysis(slug, aid, row, registry=registry, chain=chain)
    return "" if result.status == "ok" else (result.error or _failure_of_row(registry, row))


def _reused_row(registry, slug: str, what: str, words: str, by: str, chain: dict | None) -> None:
    """A step that used what was already there (T71 S8f): its own row, as any step has, saying what it used. No cost row:
    a step that ran nothing is not a measurement of the step."""
    from resource_explorer.activity_logger import log_press
    from resource_explorer.filesystem_stage_surveys import chain_label

    fs = registry.get_filesystem(slug)
    label = f"{what} {chain_label(chain['stage'], chain['n'], chain['m'])}" if chain else what
    log_press(registry, "filesystem", slug, fs.display_name if fs else slug, what=label, outcome=words, by=by or "",
              status="ok", publish=False, detail={"chain": chain, "reused": True} if chain else {"reused": True})


def _reuse(registry, target: dict, step: dict, chain: dict | None, by: str, not_re_led: str) -> tuple[bool, str]:
    """(done, why not): T71 S8f, a stage survey's walk or check step that uses the fresh stored walk or check instead of
    running. (True, "") when the step is done that way; (False, why) when it runs as before ("" for a step that never
    could). `not_re_led` is why Resource Explorer does not walk here ("" when it does). A step pressed on its own
    (`target["step"]`) is not answered with what is already there: it runs (walk_reuse.runs_anew_alone)."""
    from resource_explorer import walk_reuse as wr
    from resource_explorer.filesystem_press import label as press_label

    slug = target["slug"]
    if target.get("step") and target["step"] == step.get("id") and wr.runs_anew_alone(step["id"]):
        return False, ""
    if step.get("kind") == "check":
        fr = wr.fresh_reach(registry, slug)
        if not fr["use"]:
            return False, fr["why"]
        _reused_row(registry, slug, "Check again", fr["words"], by, chain)
        return True, ""
    content = step.get("content") or ""
    if step.get("kind") != "press" or step.get("press") != "survey" or content not in ("", "heads", "hashes"):
        return False, ""
    if not_re_led:
        return False, not_re_led
    fw = wr.fresh_walk(registry, slug, need_hashes=content == "hashes")
    if not fw["use"]:
        return False, fw["why"]
    what = press_label({"press": "survey", **({"content": content} if content else {})})
    if content == "heads":
        try:
            got = wr.heads_from_walk(registry, slug, fw["run"])
        except wr.HeadsNeedAWalk as exc:
            return False, str(exc)
        from resource_explorer.filesystem_stage_surveys import store_price

        store_price(registry, slug)
        _reused_row(registry, slug, what, f"{fw['words']} · {got['words']}", by, chain)
        return True, ""
    _reused_row(registry, slug, what, f"{fw['words']} · the files are not listed again", by, chain)
    return True, ""


def _say(registry, result_ref: str, what: str, by: str, status: str, summary_tail: str, detail: dict) -> None:
    from resource_explorer.run_reconciler import process_identity

    registry.update_activity_status(result_ref, status, summary=f"{what} · by {by or 'an unnamed caller'} · {summary_tail}",
                                    detail=json.dumps({**detail, "_runner": process_identity()}))


def done_words(m: int, failed: int) -> str:
    """The chain's end, as the card said it: "6 steps run · 1 did not finish"."""
    return f"{m} step{'' if m == 1 else 's'} run" + (f" · {failed} did not finish" if failed else "")


def run_chain(target: dict, result_ref: str):
    """The run-queue handler for a chain press: each step in turn, here; a failed step never stops the rest, except in a
    chain that runs a press after its missing prerequisites (`stop_on_fail`, T71-8a), which stops at the first."""
    from datetime import datetime

    from resource_explorer import filesystem_press as fp
    from resource_explorer.registry import ProjectRegistry
    from resource_explorer.run_queue import RunOutcome, requested_by

    registry = ProjectRegistry()
    by = requested_by()
    slug = target["slug"]
    stage = target.get("stage") or ""
    steps = [s for s in (target.get("steps") or []) if isinstance(s, dict)]
    m = len(steps)
    what = fp.label(target)
    base = {"press": what, "press_id": target["press"], "by": by}
    failed: list[str] = []
    sent: list[str] = []   # the steps that sent a survey to Egeria, whose report is not read back yet
    failed_stage = ""   # S8g B2: the stage of the first step that did not finish, where the card's link opens
    not_run = ""
    if target.get("attach_first"):
        _say(registry, result_ref, what, by, "running", "attaching the root folder to Egeria",
             {**base, "stage": "started", "started_at": fp._now_iso(), "chain_run": fp.chain_run_of(target)})
        if why := _attach_first(target):
            _say(registry, result_ref, what, by, "error", why,
                 {**base, "stage": "finished", "finished_at": datetime.now(UTC).isoformat(timespec="seconds"),
                  "chain_run": fp.chain_run_of(target), "stopped": True, "failed": [why], "failed_stage": stage, "error": why})
            return RunOutcome(state="failed", error=why[:2000])
        # Who surveys (Egeria or Resource Explorer) is known only now that the folder was attached and checked.
        steps = steps_of_stage(registry, slug, stage)
        target = {**target, "steps": steps}
        m = len(steps)
    not_re_led = "Egeria's Folder Survey leads: it reads the folder for itself"
    if target["press"] == "stage-survey":
        from resource_explorer import file_reach

        try:
            fs = registry.get_filesystem(slug)
            if fs is not None and file_reach.fork_for(registry, fs).surveyor == file_reach.SURVEYOR_RE:
                not_re_led = ""
        except Exception as exc:
            # not known: every step runs as before, and the chain's row says why (never a silent fall-back)
            log.warning("%s: who leads could not be read; no stored walk is used", slug, exc_info=True)
            not_re_led = f"who can read the path could not be read ({type(exc).__name__})"
    for n, step in enumerate(steps, start=1):
        label = step.get("label") or step.get("id") or f"step {n}"
        _say(registry, result_ref, what, by, "running", f"step {n} of {m}: {label}",
             {**base, "stage": "started", "started_at": fp._now_iso(), "chain_run": fp.chain_run_of(target, n, label),
              **({"failed": failed} if failed else {})})
        chain = _step_chain(stage, n, m)
        try:
            # T71 S8f: a stage survey's walk or check uses a fresh stored one (walk_reuse); otherwise it runs as before,
            # and the chain's row says why it runs.
            reused, why_not = (_reuse(registry, target, step, chain, by, not_re_led) if target["press"] == "stage-survey"
                               else (False, ""))
            if reused:
                continue
            if why_not:
                _say(registry, result_ref, what, by, "running", f"step {n} of {m}: {label} · {why_not}",
                     {**base, "stage": "started", "started_at": fp._now_iso(),
                      "chain_run": fp.chain_run_of(target, n, label), **({"failed": failed} if failed else {})})
            if step.get("kind") == "check":
                why = _run_check(slug, chain)
            elif step.get("kind") == "analysis":
                why = _run_analysis(registry, slug, step, chain)
            elif step.get("kind") == "await-egeria":
                why = _await_egeria(registry, slug, step)
                sent.clear()   # the wait has read it back, or its own words say how it ended
            elif step.get("kind") == "press" and step.get("press") in fp.WHAT and step["press"] not in fp.CHAIN_PRESSES:
                why = _run_press(registry, target, step, chain, by, sent)
            else:
                why = f"not a step this chain can run ({step.get('kind')!r})"
        except Exception as exc:
            log.exception("chain %s on %s: step %s failed", target["press"], slug, label)
            why = f"failed · {type(exc).__name__}: {str(exc)[:160]}"
        if why:
            failed.append(f"{label}: {why}")
            failed_stage = failed_stage or _stage_of_step(step, stage)
            if target.get("stop_on_fail"):
                # T71-8a: a prerequisite that did not finish stops the rest; the step after it would only be refused.
                later = [s.get("label") or s.get("id") or "a step" for s in steps[n:]]
                not_run = f"{', '.join(later)}: not run, because {label} did not finish" if later else ""
                m = n
                break
    words = done_words(m, len(failed))
    if not_run:
        failed.append(not_run)
    if sent:
        words += f" · {EGERIA_SENT_WORDS}"
    status = "error" if failed else "ok"
    _say(registry, result_ref, what, by, status, words + (f" · {' · '.join(failed)}" if failed else ""),
         {**base, "stage": "finished", "finished_at": datetime.now(UTC).isoformat(timespec="seconds"),
          "chain_run": fp.chain_run_of(target), "steps_run": m, "failed": failed,
          **({"failed_stage": failed_stage} if failed_stage else {}),
          **({"error": " · ".join(failed)} if failed else {})})
    return RunOutcome(state="failed" if failed else "succeeded", error=" · ".join(failed)[:2000])
