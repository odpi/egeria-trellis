"""The analysis-run and stage-batch workflows.

Moved verbatim out of `web/routes/projects.py` (its `_run_single_analysis_sync`
at :632 and `_run_stage_batch_background` at :837) as part of step 2b. The
route's own docstring already said the run function had been written
FastAPI-free "so it's trivially callable from a daemon thread" — this is that
observation taken to its conclusion: the same property makes it callable from
the CLI and from the run queue, and the only thing keeping it out of both was
which file it sat in.

**This is a move, not a redesign.** The ingest-vs-survey branch, the
`has_assigned_egeria_project` auto-publish gate, the three-state `published`
value, and the summary text are unchanged. The comments explaining *why* each
of those is the way it is moved with the code, because they are the reason it
must not be "simplified" on the way past.
"""
from __future__ import annotations

import functools
import json
import logging
import time
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

#: The analysis_id a stage-batch run is logged under. Not a real catalog entry —
#: a batch runs many analyses and belongs to none of them.
STAGE_BATCH_ANALYSIS_ID = "__stage_batch__"


@dataclass
class AnalysisRunResult:
    """What one analysis run concluded.

    `published` is FOUR-state, not a bool: None (never attempted — the
    resource has no assigned Egeria project, or the run produced no
    annotations), False (attempted and failed), True (attempted, drained
    inline, landed in Egeria AND read back before this call returned),
    "queued" (enqueued — the default since 2026-10-14 — or inline but not yet
    read back; the scheduler's periodic drain applies and reads it back).
    The word a person sees is not this flag: it is derived from the run's
    outbox rows (`registry.publish_proofs`, carried as `publish_proof` on the
    activity entry): "queued for publish", "published · read back", or
    "publish failed" with Egeria's words.
    Callers render the ☁ Publish button on False and None and hide it on True
    and "queued" alike (both mean "nothing for the user to retry by hand"),
    so collapsing True/False would hide the recovery path for a failure, and
    collapsing True/"queued" would tell a user work is done when it is only
    scheduled.

    `steps_seconds`/`publish_seconds`/`publish_mode` are instrumentation, not
    behaviour: added so a run's cost can be split into "thought" (the survey
    steps) vs "waited" (the synchronous Egeria drain) — see
    `RunsConfig.publish_inline`'s docstring for the measurement that made the
    split worth having. `publish_mode` is "not-attempted" (no assigned
    project, or no annotations), "inline" (drained synchronously —
    `RUNS_PUBLISH_INLINE=true` or the per-run "wait"), or "enqueued" (the
    default since 2026-10-14).
    """

    status: str  # "ok" | "error"
    summary: str = ""
    error: str = ""
    published: bool | str | None = None
    annotations: list[dict] = field(default_factory=list)
    steps_seconds: float | None = None
    publish_seconds: float | None = None
    publish_mode: str = "not-attempted"
    #: The outbox run_id this publish's annotations were enqueued under, when
    #: `published == "queued"` — empty otherwise. Carried onto the activity
    #: row (see execute_and_record_analysis) so a later drain can find that
    #: exact row again and flip `published` to True once the run's own outbox
    #: rows (and their `::links` companion) are all terminal — see
    #: registry.complete_publish_run_if_done.
    publish_run_id: str = ""
    #: The badge-table writes (project_published_annotation_types/
    #: project_published_analyses) a deferred publish has NOT yet made —
    #: carried onto the activity row so registry.complete_publish_run_
    #: if_done() can make them once the run's outbox rows verifiably land,
    #: rather than EgeriaPublisher.publish() making them at enqueue time
    #: (which flipped the ☁ Published badge before anything reached Egeria).
    #: `None` for every non-deferred/no-op path.
    pending_published_record: dict | None = None

    def to_dict(self) -> dict:
        """The exact dict shape `_run_single_analysis_sync` used to return, so
        the route wrapper and its tests keep reading the same keys."""
        out: dict = {"status": self.status, "published": self.published}
        if self.summary:
            out["summary"] = self.summary
        if self.error:
            out["error"] = self.error
        if self.annotations:
            out["annotations"] = self.annotations
        return out


@dataclass
class StageBatchResult:
    status: str  # "ok" | "error"
    stage: str
    step_keys: list[str] = field(default_factory=list)
    summary: str = ""
    errors: list[str] = field(default_factory=list)
    annotations: list[dict] = field(default_factory=list)


def resolve_analysis_plan(
    analysis_id: str, entity_type: str = "repo",
) -> tuple[bool, list[str] | None]:
    """(is_ingest, steps) for one analysis id, of ONE entity type.

    `action: "ingest"` (today only `rag_ingestion`) is not a SurveyOrchestrator
    step at all — it re-embeds content into pgvector via IncrementalIndexer.
    Resolved before the step-map lookup, the same way scheduler.py special-cases
    `action: "publish"`. Callers use the pair both to validate up front (an
    unknown id has neither) and to run.

    `entity_type` used to be unaccepted here — this always resolved against
    the repo catalog and `REPO_ANALYSIS_SOURCE_STEPS`, imported directly,
    regardless of what the caller was actually running an analysis for. A
    database/filesystem work-list batch run (`run_queue.py::_handle_analysis_run`,
    a real, already-wired feature) resolved the wrong steps this way, then
    every row in the batch failed downstream on `registry.get(slug)` — same
    shape as `_results_map_for(entity_type)` a short distance below in this
    same file, which already dispatches correctly; this follows that
    template. `get_adapter(entity_type).analysis_source_steps` is None for a
    resource type that has not declared one (filesystem, today) — treated as
    "no known source steps" rather than an error, matching the None-means-
    not-declared convention `ResourceTypeAdapter` documents for these
    provider fields.
    """
    from resource_explorer.surveyors.analysis_catalog_reader import get_analyses
    from resource_explorer.surveyors.survey_definition_executor import get_adapter

    catalog_entry = next(
        (a for a in get_analyses(entity_type, include_egeria_live=False) if a["id"] == analysis_id),
        None,
    )
    is_ingest = bool(catalog_entry and catalog_entry.get("action") == "ingest")
    # SOURCE steps: this resolves what to RUN. An analysis that owns no steps
    # (architecture_diagram) still runs its source's — off the ownership map it
    # would resolve to [] and the caller would report it undispatchable.
    source_steps_provider = get_adapter(entity_type).analysis_source_steps
    source_steps = source_steps_provider() if source_steps_provider else {}
    steps = None if is_ingest else source_steps.get(analysis_id)
    return is_ingest, steps


def resolve_stage_step_keys(stage: str) -> tuple[list[str], int]:
    """(step_keys, analysis_count) for a "Run all <Stage>" batch.

    Derived live from every local AnalysisKind catalog entry tagged this intent,
    deliberately NOT from the per-stage Egeria Survey Definitions: measured
    2026-09-03, those cover 3/3, 5/7, 8/14 and 7/10 of each stage's catalog
    entries, so pinning one under a "Run all" label would silently under-run the
    stage. Deriving it means the set stays correct as entries are added.
    """
    from resource_explorer.surveyors.analysis_catalog_reader import get_analyses
    from resource_explorer.surveyors.repo_survey_definition_adapter import (
        REPO_ANALYSIS_SOURCE_STEPS,
    )

    entries = [
        a for a in get_analyses("repo", intent=stage, include_egeria_live=False)
        if a.get("action") not in ("ingest", "publish", "profile")
    ]
    step_keys: list[str] = []
    for a in entries:
        # SOURCE steps: "Run all <Stage>" must run what each entry needs, not
        # what it owns. Identical today only because architecture_diagram's
        # source is owned by architecture_recovery, which shares its intent —
        # a coincidence, not a guarantee.
        for sk in REPO_ANALYSIS_SOURCE_STEPS.get(a["id"], []):
            if sk not in step_keys:
                step_keys.append(sk)
    return step_keys, len(entries)


def run_analysis(
    slug: str,
    analysis_id: str,
    *,
    is_ingest: bool | None = None,
    steps: list[str] | None = None,
    registry=None,
    publish: str | None = None,
) -> AnalysisRunResult:
    """Run one analysis's mapped survey step(s) and, where the resource is
    assigned to an Egeria project, auto-publish what it produced.

    `publish` is the per-RUN choice (project owner, 2026-09-13): `"wait"`
    drains the Egeria publish inline before this returns (today's default
    behaviour); `"background"` enqueues it and returns in ~seconds, with
    `published` coming back `"queued"` rather than `True`. `None` (the
    default — and what every caller that predates this choice still passes)
    defers to `RunsConfig.publish_inline`, so nothing that does not ask for
    the choice sees any change in behaviour.

    Never raises for an analysis-level failure — that comes back as
    `status="error"` — only for something genuinely unexpected, which the caller
    catches and records. Same split `_run_survey_definition_background` makes.
    """
    from resource_explorer.registry import ProjectRegistry

    if is_ingest is None or (steps is None and not is_ingest):
        resolved_ingest, resolved_steps = resolve_analysis_plan(analysis_id)
        is_ingest = resolved_ingest if is_ingest is None else is_ingest
        steps = resolved_steps if steps is None else steps

    registry = registry or ProjectRegistry()
    project = registry.get(slug)
    if not project:
        # Can't happen when a route checked synchronously first — but this now
        # also runs from a queue worker minutes after the enqueue, so "the
        # world has not moved" is a weaker assumption than it was.
        return AnalysisRunResult(status="error", error=f"Project '{slug}' not found")

    if is_ingest:
        from resource_explorer.ingestion.incremental import IncrementalIndexer
        from resource_explorer.query_cache import QueryCache

        IncrementalIndexer().refresh(project)
        QueryCache().invalidate_project(slug)
        return AnalysisRunResult(
            status="ok", summary="Re-ingested into pgvector.", published=None,
        )

    from resource_explorer.surveyors.survey_orchestrator import SurveyOrchestrator

    # Timed separately from publish below so a run's cost can be split into
    # "thought" (the survey steps) vs "waited" (the synchronous Egeria drain,
    # when RunsConfig.publish_inline leaves it inline) — see that flag's
    # docstring for the 2026-09-13 measurement that made the split worth
    # having. Recorded even on the error return just below: the steps DID run.
    steps_start = time.perf_counter()
    result = SurveyOrchestrator(registry).run(slug, steps=steps)
    steps_seconds = time.perf_counter() - steps_start
    if result.errors:
        return AnalysisRunResult(
            status="error", error="; ".join(result.errors), steps_seconds=steps_seconds,
        )
    summary = f"{len(result.annotations)} annotation(s)."

    # Auto-publish, gated the same way survey_definition_executor.py's Survey
    # Definition path is (has_assigned_egeria_project): an Assessment/Analysis
    # "Run →" against an assigned resource reaches Egeria without a separate
    # manual Publish click. Scoped to exactly the steps that just ran (this
    # `result`, not a fresh full survey), same as the manual Publish button's
    # own `steps` scoping — so last-published attribution
    # (get_last_published_annotation_types) stays accurate to what actually ran.
    # Publish failure must not turn an otherwise-successful survey into a
    # reported error: the findings are real and stored either way.
    published = None
    publish_seconds = None
    publish_mode = "not-attempted"
    publish_run_id = ""
    pending_published_record = None
    refusal = ""
    if result.annotations and registry.has_assigned_egeria_project("repo", slug):
        # Brief Z2: the person who asked for this run must be allowed to publish the repository (re-checked here,
        # right before the write; the findings are kept either way).
        from resource_explorer.workflows.curate import person_write_refusal

        refusal = person_write_refusal(registry, "repo", slug)
        if refusal:
            publish_mode = "not-permitted"
            summary = summary.rstrip(".") + f"; not published: {refusal}."
    if result.annotations and not refusal and registry.has_assigned_egeria_project("repo", slug):
        from resource_explorer.config import get_config

        # The per-run choice, threaded through from the route: "wait"/
        # "background" override RunsConfig.publish_inline for this run only;
        # not asked (None) falls back to the config default, which is what
        # every pre-existing caller still does.
        if publish == "background":
            defer_drain = True
        elif publish == "wait":
            defer_drain = False
        else:
            defer_drain = not get_config().runs.publish_inline
        publish_mode = "enqueued" if defer_drain else "inline"
        publish_start = time.perf_counter()
        from resource_explorer.private_publish import PrivateAwaitsOwner, record_waiting

        try:
            from resource_explorer.surveyors.egeria_publisher import EgeriaPublisher

            # Already off any FastAPI event loop here — this function runs in a
            # worker thread, never on the loop. No asyncio.to_thread: pyegeria's
            # synchronous methods drive their own event loop internally, which
            # is what made the OLD synchronous route (this call wrapped in
            # asyncio.to_thread from inside a running loop) raise "this event
            # loop is already running" and fail auto-publish on every
            # Egeria-bound project reached through this route, softly, into
            # `summary`, with the run still reporting ok.
            publisher = EgeriaPublisher(registry=registry)
            publisher.publish(result, defer_drain=defer_drain)
            # `is True`, not truthy: a test double patching EgeriaPublisher
            # wholesale (several do, across this file and
            # test_analysis_run_auto_publish.py) has no `publish_deferred`
            # attribute of its own, and a bare Mock auto-vivifies one that is
            # truthy by default — `if publisher.publish_deferred:` would have
            # silently turned every one of those tests' expected `published
            # is True` into "queued". The real attribute is only ever the
            # literal bool `True`/`False` (set in egeria_publisher.py's
            # __init__), so this is exact for it and safe for a loose mock.
            if publisher.publish_deferred is True:
                # Enqueued, not applied. "queued" is a THIRD state, not True
                # — the annotations are durable but have not landed in Egeria
                # yet, and every reader of `published` must be able to tell
                # the difference (see config.py's RunsConfig.publish_inline
                # docstring for the measurement, and this run-in-background
                # design for the per-run choice that can now also cause it).
                published = "queued"
                run_id = getattr(publisher, "publish_run_id", "")
                publish_run_id = run_id if isinstance(run_id, str) else ""
                pending_published_record = getattr(publisher, "pending_published_record", None)
                summary = summary.rstrip(".") + (
                    f"; {len(result.annotations)} Egeria write(s) queued for "
                    "publish — next drain ≤ 15 min."
                )
            else:
                # Inline, and its read-back proof landed before publish() returned (the publisher reports
                # `publish_deferred` otherwise, whichever branch ran).
                published = True
                run_id = getattr(publisher, "publish_run_id", "")
                publish_run_id = run_id if isinstance(run_id, str) else ""
        except PrivateAwaitsOwner as exc:
            # Waiting, not failed (2026-10-13 review): only the private investigation's owner can publish it.
            # Nothing was written, so `published` stays None ("not attempted"), and the wait is recorded once.
            publish_mode = "awaits-owner"
            summary = summary.rstrip(".") + f"; {exc}."
            record_waiting(registry, exc, run_key=f"{analysis_id} · {result.surveyed_at.isoformat()}",
                           source="analysis")
        except Exception as exc:
            published = False
            summary += f" (⚠ auto-publish to Egeria failed: {exc})"
            log.warning("Auto-publish failed for %s/%s: %s", slug, analysis_id, exc)
        finally:
            publish_seconds = time.perf_counter() - publish_start

    # Carried out of here so the caller can write them onto the activity entry.
    # Without this the RFA drawer never saw a single annotation from an
    # Analyses-card run — see registry.update_activity_status() for the
    # measurement.
    from resource_explorer.surveyors.survey_report import summarise_annotations

    # Belt and braces with summarise_annotations' own skip: a run that produced
    # and stored real findings must never be reported as failed because the
    # sentence describing it could not be built.
    try:
        ann_summary = summarise_annotations(result.annotations)
    except Exception as exc:
        log.warning("Could not summarise annotations for %s/%s: %s", slug, analysis_id, exc)
        ann_summary = []

    return AnalysisRunResult(
        status="ok", summary=summary, published=published, annotations=ann_summary,
        steps_seconds=steps_seconds, publish_seconds=publish_seconds,
        publish_mode=publish_mode, publish_run_id=publish_run_id,
        pending_published_record=pending_published_record,
    )


def run_stage_batch(
    slug: str, stage: str, step_keys: list[str], *, registry=None,
) -> StageBatchResult:
    """Run every step of one Funnel stage as a single orchestrator call.

    Uses the adapter's `_run_batch`, the same primitive
    survey_definition_executor.py uses to run a multi-step Survey Definition in
    one SurveyOrchestrator.run() — this just derives its step_keys from the
    catalog's intent tags instead of from an authored Survey Definition, so it
    cannot drift out of sync as analyses are added to a stage.
    """
    from resource_explorer.registry import ProjectRegistry
    from resource_explorer.surveyors.repo_survey_definition_adapter import _run_batch
    from resource_explorer.surveyors.survey_report import summarise_annotations

    registry = registry or ProjectRegistry()
    project = registry.get(slug)
    result = _run_batch(project, registry, step_keys)
    ann_summary = summarise_annotations(result["annotations"])
    errors = result.get("errors") or []
    # An error only makes the whole batch an error when NOTHING was produced —
    # a 12-step batch where one step failed still wrote 11 steps' findings.
    status = "error" if errors and not result["annotations"] else "ok"
    n = len(step_keys)
    summary = f"Ran all {n} {stage} step(s)" + (f" — {len(errors)} error(s)" if errors else "")
    return StageBatchResult(
        status=status, stage=stage, step_keys=list(step_keys), summary=summary,
        errors=errors, annotations=ann_summary,
    )


# ── recording onto the activity entry ────────────────────────────────────────
#
# The route used to do this inline in its background thread. It lives here so
# the queue worker records a run in EXACTLY the same shape a route-spawned
# thread did — the frontend polls GET /api/activity/{id} and reads the run's
# result out of that entry's `detail`, and that contract must not depend on
# which process ran the work.


def execute_and_record_analysis(slug: str, analysis_id: str, activity_id: str,
                                *, registry=None, publish: str | None = None,
                                entity_type: str = "repo",
                                ) -> AnalysisRunResult:
    """Run one analysis and write its terminal status onto `activity_id`.

    `publish` ("wait" | "background" | None) is the per-run choice, carried
    here from the run queue's `target` dict (see run_queue.py's
    `_handle_analysis_run`) — passed straight through to `run_analysis`.

    `entity_type` defaults to "repo" for every caller that predates it —
    thread through the `target` dict's own `entity_type` (see
    `WorkLists.enqueue_batch`) for a database/filesystem batch run, so
    `resolve_analysis_plan` below resolves that resource type's steps rather
    than always the repo's.
    """
    from resource_explorer.registry import ProjectRegistry

    registry = registry or ProjectRegistry()
    is_ingest, steps = resolve_analysis_plan(analysis_id, entity_type)
    try:
        result = run_analysis(
            slug, analysis_id, is_ingest=is_ingest, steps=steps, registry=None,
            publish=publish,
        )
    except Exception as exc:  # pragma: no cover — genuinely unexpected
        log.exception("Analysis run crashed for %s/%s", slug, analysis_id)
        registry.update_activity_status(
            activity_id, "error", summary=f"'{analysis_id}' run crashed: {exc}",
            detail=json.dumps({"analysis_id": analysis_id, "published": None,
                               "error": str(exc)}),
        )
        return AnalysisRunResult(status="error", error=str(exc))

    summary = result.summary or result.error or ""
    detail = {
        "analysis_id": analysis_id,
        "published": result.published,
        "steps_seconds": result.steps_seconds,
        "publish_seconds": result.publish_seconds,
        "publish_mode": result.publish_mode,
    }
    if result.status == "error":
        detail["error"] = result.error or summary
    else:
        detail["message"] = summary
    # Carried so registry.complete_publish_run_if_done() can make the badge-
    # table writes (project_published_annotation_types/_analyses) at the
    # point the run's outbox rows actually land, instead of EgeriaPublisher.
    # publish() making them at enqueue time — see that method's own comment.
    # Only present when queued; a run that never deferred has nothing to
    # apply later.
    if result.published == "queued" and result.pending_published_record:
        detail["pending_published_record"] = result.pending_published_record
    # publish_run_id whenever the run published through the outbox: the entry's publish word is derived from that
    # run's proof rows (registry.publish_proofs), and registry.complete_publish_run_if_done reads it off this exact
    # row to flip `published` from "queued" once the run is read back.
    publish_run_id = result.publish_run_id if result.published in ("queued", True) else ""
    registry.update_activity_status(
        activity_id, result.status, summary=summary, detail=json.dumps(detail),
        annotations=result.annotations or None, publish_run_id=publish_run_id,
    )
    if result.status == "ok":
        _refresh_board_summaries_after_run(registry, entity_type, slug, analysis_id)
    return result


def execute_and_record_stage_batch(slug: str, stage: str, step_keys: list[str],
                                   activity_id: str, *, registry=None) -> StageBatchResult:
    """Run a stage batch and write its terminal status onto `activity_id`."""
    from resource_explorer.registry import ProjectRegistry

    registry = registry or ProjectRegistry()
    try:
        result = run_stage_batch(slug, stage, step_keys, registry=registry)
    except Exception as exc:  # pragma: no cover — genuinely unexpected
        log.exception("Stage-batch run crashed for %s/%s", slug, stage)
        registry.update_activity_status(
            activity_id, "error", summary=f"Run all {stage} crashed: {exc}",
            detail=json.dumps({"stage": stage, "step_keys": step_keys, "error": str(exc)}),
        )
        return StageBatchResult(status="error", stage=stage, step_keys=list(step_keys),
                                errors=[str(exc)])

    registry.update_activity_status(
        activity_id, result.status, summary=result.summary,
        detail=json.dumps({"stage": stage, "step_keys": step_keys, "errors": result.errors}),
        annotations=result.annotations,
    )
    return result


@dataclass
class DatabaseAnalysisRunResult:
    """What one database per-card analysis run concluded.

    Deliberately its own (smaller) dataclass rather than a reuse of
    `AnalysisRunResult` above: that one's `published`/`steps_seconds`/
    `publish_mode`/`publish_run_id` fields all describe repo's auto-publish-
    on-run behaviour (`run_analysis`'s `has_assigned_egeria_project("repo",
    slug)` gate), which a database analysis run does not have — publishing a
    database survey to Egeria stays its own explicit `POST /{slug}/publish`
    action (`web/routes/databases.py`), unchanged by this. Reusing the repo
    dataclass would either carry fields that are always `None`/`"not-
    attempted"` for every database row, or invite a future edit to wire up
    auto-publish for database runs by copying repo's gate verbatim — which
    would be wrong, since it is a genuinely different, deliberate design
    choice, not a gap.
    """

    status: str  # "ok" | "error"
    summary: str = ""
    error: str = ""
    annotations: list[dict] = field(default_factory=list)


def run_database_analysis(slug: str, analysis_id: str, *, registry=None,
                          credentials: dict | None = None) -> DatabaseAnalysisRunResult:
    """Run one database per-card analysis's mapped step(s) — the database
    equivalent of `run_analysis` above.

    Two local shapes, mirroring `web/routes/databases.py`'s
    `run_single_database_analysis` (which now only validates synchronously
    and enqueues; this is what actually runs, from the run queue worker):

    * `db_derived` (Phase 1 slice 9) — zero-fetch, reads stored rows only,
      needs no credentials. `run_db_derived` persists nothing itself (it
      never has — see its own module docstring); this function's only new
      behaviour versus the old inline route is recording the run onto the
      activity entry.
    * Everything in `DATABASE_SURVEYOR_STEP_MAP` — needs the database's
      stored credentials and actually opens a connection via
      `run_database_survey`.

    Never raises for an analysis-level failure — that comes back as
    `status="error"`, exactly like `run_analysis` — only for something
    genuinely unexpected, which the caller (`execute_and_record_database_
    analysis` below) catches and records.

    `credentials` (`{"user", "password"}`) is a credential typed for THIS run only (brief section
    8, owner-approved 2026-10-07): it replaces the stored one, and it is never written anywhere by
    this function. Only the in-process override path passes it; the run queue never does.
    """
    from resource_explorer.registry import ProjectRegistry
    from resource_explorer.surveyors.database.database_surveyor import (
        DATABASE_REGISTRY_STEP_ANALYSES,
        DATABASE_SURVEYOR_STEP_MAP,
        database_library_step_key,
        run_database_survey,
    )
    from resource_explorer.surveyors.database.db_derived import (
        DB_DERIVED_ANALYSES,
        run_db_derived,
    )

    registry = registry or ProjectRegistry()
    db = registry.get_database(slug)
    if not db:
        # Can't happen when the route checked synchronously first — but this
        # now also runs from a queue worker after the enqueue, so "the world
        # has not moved" is a weaker assumption than it was, same reasoning
        # as run_analysis's own re-check above.
        return DatabaseAnalysisRunResult(status="error", error=f"Database '{slug}' not found")

    from resource_explorer.surveyors.survey_report import summarise_annotations

    if analysis_id in DB_DERIVED_ANALYSES:
        try:
            derived_result = run_db_derived(registry, slug)
        except Exception as exc:
            return DatabaseAnalysisRunResult(status="error", error=str(exc))
        check = (derived_result.get("derived") or {}).get(analysis_id) or {}
        annotations = derived_result.get("annotations") or []
        try:
            ann_summary = summarise_annotations(annotations)
        except Exception as exc:  # a display-summary failure must not fail a real result
            log.warning("Could not summarise db_derived annotations for %s/%s: %s", slug, analysis_id, exc)
            ann_summary = []
        return DatabaseAnalysisRunResult(
            status="ok",
            summary=(
                f"{len(annotations)} annotation(s) derived from stored rows (no fetch). "
                f"{analysis_id}: {check.get('state', 'unknown')}."
            ),
            annotations=ann_summary,
        )

    library_key = database_library_step_key(analysis_id)
    if library_key:
        return _run_database_library_step(registry, slug, analysis_id, library_key)

    if analysis_id in DATABASE_REGISTRY_STEP_ANALYSES:
        # Each registry step in order, through the executor (prerequisites, step_runs); the first that does not
        # run stops the rest, since each reads what the one before stored. `run_synthetic_step` has no stored-
        # credential fallback, so the credential is passed here: this run's when one was typed, else the stored one.
        # An analysis that opens no connection (glossary terms) needs none.
        from resource_explorer.surveyors.database.database_surveyor import database_analysis_needs_credentials

        if (database_analysis_needs_credentials(analysis_id) and credentials is None
                and (not db.db_user or not db.db_password)):
            return DatabaseAnalysisRunResult(
                status="error",
                error="No stored database credentials — register the database with "
                      "db_user/db_password, or run a full survey with credentials, first.",
            )
        login = credentials or {"user": db.db_user, "password": db.db_password}
        step_kwargs = {"db_user": login.get("user", ""), "db_pwd": login.get("password", ""),
                       "credential_scope": "this run" if credentials else ""}
        summaries = []
        for step_key in DATABASE_REGISTRY_STEP_ANALYSES[analysis_id]:
            result = _run_database_library_step(registry, slug, analysis_id, step_key, **step_kwargs)
            if result.status != "ok":
                return result
            summaries.append(f"{step_key}: {result.summary}")
        return DatabaseAnalysisRunResult(status="ok", summary=" · ".join(summaries))

    if analysis_id not in DATABASE_SURVEYOR_STEP_MAP:
        return DatabaseAnalysisRunResult(
            status="error",
            error=f"Analysis '{analysis_id}' has no local survey step(s) mapped.",
        )

    if credentials is None and (not db.db_user or not db.db_password):
        return DatabaseAnalysisRunResult(
            status="error",
            error="No stored database credentials — register the database with "
                  "db_user/db_password, or run a full survey with credentials, first.",
        )

    steps = DATABASE_SURVEYOR_STEP_MAP[analysis_id]
    try:
        result = run_database_survey(
            slug,
            credentials=credentials or {"user": db.db_user, "password": db.db_password},
            registry=registry, steps=steps,
        )
    except Exception as exc:
        return DatabaseAnalysisRunResult(status="error", error=str(exc))

    non_fatal = result.get("errors") or []
    annotations = result.get("annotations") or []
    try:
        ann_summary = summarise_annotations(annotations)
    except Exception as exc:
        log.warning("Could not summarise database annotations for %s/%s: %s", slug, analysis_id, exc)
        ann_summary = []
    return DatabaseAnalysisRunResult(
        status="ok",
        summary=f"{len(annotations)} annotation(s)." + (
            f" ({len(non_fatal)} non-fatal error(s))" if non_fatal else ""
        ),
        annotations=ann_summary,
    )


def _run_database_library_step(registry, slug: str, analysis_id: str, step_key: str,
                               **runner_kwargs) -> DatabaseAnalysisRunResult:
    """A database's library or registry step: `_run_library_step` for entity type "database"."""
    return _run_library_step(registry, "database", slug, analysis_id, step_key, **runner_kwargs)


def _run_library_step(registry, entity_type: str, slug: str, analysis_id: str, step_key: str,
                      **runner_kwargs) -> DatabaseAnalysisRunResult:
    """Run ONE Analytic Library step (or one of the adapter's own registry steps, for
    `DATABASE_REGISTRY_STEP_ANALYSES`) for a database, through the executor that runs one inside a survey.
    A library step is given no credential; a registry step that opens a connection is given one in `runner_kwargs`
    (`db_user`, `db_pwd`, `credential_scope`) by its caller.

    `run_synthetic_step` is that path (the engine host's too): cost observed, `step_runs` row written, the run
    recorded as a survey activity row, the result in `step_annotations`. In this process, on RE's own engine.
    The step opens no connection and gets no password (`credential_tier: none`), so none is read or passed.

    A per-card run stores its result and does not publish (database publishing stays its own explicit action):
    the executor's publisher is a recorder that declines, so the step's output is counted and nothing is sent to
    Egeria. A step whose package is not installed fails with `StepNotInstalled`'s words; a step that did not run
    is an error with the executor's own reason, never an ok."""
    from resource_explorer.surveyors.survey_definition_executor import NothingToPublish, SurveyDefinitionExecutor

    outputs: list = []

    def _count_and_decline(entity, step_outputs, surveyed_at, registry):
        outputs.extend(step_outputs)
        raise NothingToPublish("a per-card run stores its result; it does not publish")

    try:
        ran = SurveyDefinitionExecutor(registry).run_synthetic_step(
            entity_type=entity_type, slug=slug, re_analysis_step=step_key, executes_at="resource-explorer",
            engine_override="resource-explorer", publisher=_count_and_decline,
            display_name=f"{analysis_id} (per-card run)", **runner_kwargs)
    except Exception as exc:
        return DatabaseAnalysisRunResult(status="error", error=str(exc))

    report = next((r for r in ran.get("steps") or [] if r.get("re_analysis_step") == step_key), {})
    if report.get("status") != "ok":
        why = "; ".join(str(e) for e in ran.get("errors") or []) or str(report.get("detail") or "") \
            or f"step status {report.get('status') or 'unknown'}"
        return DatabaseAnalysisRunResult(status="error", error=f"{step_key} did not run on {slug}: {why}")
    count = sum(int(o.get("annotation_count") or 0) for o in outputs if isinstance(o, dict))
    return DatabaseAnalysisRunResult(status="ok", summary=f"{count} annotation(s).")


def execute_and_record_database_analysis(slug: str, analysis_id: str, activity_id: str,
                                          *, registry=None) -> DatabaseAnalysisRunResult:
    """Run one database analysis and write its terminal status onto
    `activity_id` — the database equivalent of `execute_and_record_analysis`
    above, called from the run queue's `database_analysis_run` handler
    (run_queue.py::_handle_database_analysis_run)."""
    from resource_explorer.registry import ProjectRegistry

    registry = registry or ProjectRegistry()
    try:
        result = run_database_analysis(slug, analysis_id, registry=registry)
    except Exception as exc:  # pragma: no cover — genuinely unexpected
        log.exception("Database analysis run crashed for %s/%s", slug, analysis_id)
        registry.update_activity_status(
            activity_id, "error", summary=f"'{analysis_id}' run crashed: {exc}",
            detail=json.dumps({"analysis_id": analysis_id, "published": None, "error": str(exc)}),
        )
        return DatabaseAnalysisRunResult(status="error", error=str(exc))

    detail = {"analysis_id": analysis_id, "published": None}
    if result.status == "error":
        detail["error"] = result.error or result.summary
    else:
        detail["message"] = result.summary
    registry.update_activity_status(
        activity_id, result.status, summary=result.summary or result.error or "",
        detail=json.dumps(detail), annotations=result.annotations or None,
    )
    if result.status == "ok":
        _refresh_board_summaries_after_run(registry, "database", slug, analysis_id)
    return result


def execute_named_login_database_analysis(slug: str, analysis_id: str, activity_id: str, login_id: str, person: str,
                                          *, registry=None) -> DatabaseAnalysisRunResult:
    """One queued database analysis with a named login. The queue row carried only the login's id; whether `person`, who asked,
    may use it is decided again here, and when they may not, the run ends saying so. Never the shared login instead."""
    from resource_explorer.database_logins import LoginRefused, resolve
    from resource_explorer.registry import ProjectRegistry

    registry = registry or ProjectRegistry()
    try:
        db = registry.get_database(slug, allow_unreadable=True)
        if db is None:
            raise LoginRefused(404, f"Database '{slug}' not found")
        login = resolve(registry, db, login_id, person)
    except LoginRefused as exc:
        msg = f"Not run: {exc}"
        registry.update_activity_status(activity_id, "error", summary=msg, detail=json.dumps(
            {"analysis_id": analysis_id, "published": None, "error": msg}))
        return DatabaseAnalysisRunResult(status="error", error=msg)
    return execute_override_database_analysis(slug, analysis_id, activity_id, login.user, login.password, registry=registry,
                                              login=login)


def filesystem_library_step_key(analysis_id: str) -> str:
    """The Analytic Library step a file system's analysis id runs, or "" when it names none. Only steps
    `survey_step_host.attach` put beside filesystem_inventory (installed or catalogued and missing): the folder survey,
    the walk extensions and file_profiles have their own presses and routes."""
    from resource_explorer.surveyors import survey_step_host
    from resource_explorer.surveyors.filesystem.survey_definition_adapter import FILESYSTEM_ANALYSIS_STEP_MAP

    steps = FILESYSTEM_ANALYSIS_STEP_MAP.get(analysis_id) or []
    attached = survey_step_host.attached_user_steps("filesystem") | set(survey_step_host.missing_library_steps("filesystem"))
    return steps[0] if len(steps) == 1 and steps[0] in attached else ""


def run_filesystem_analysis(slug: str, analysis_id: str, *, registry=None) -> DatabaseAnalysisRunResult:
    """Run ONE file system analysis that is an Analytic Library step (Files build step 6: fs_change_rates,
    fs_duplicates, fs_activity, fs_permissions; step 7's fs_layout_signals): zero-fetch derivations over the walk's kept per-file rows, so no
    file is opened and no credential is read. Through the same executor a survey uses (`_run_library_step`): cost
    observed, `step_runs` row written, the result in `step_annotations`; stored, not published. Never raises for an
    analysis-level failure."""
    from resource_explorer.registry import ProjectRegistry

    registry = registry or ProjectRegistry()
    if not registry.filesystem_exists(slug):
        return DatabaseAnalysisRunResult(status="error", error=f"FileSystem '{slug}' not found")
    step_key = filesystem_library_step_key(analysis_id)
    if not step_key:
        return DatabaseAnalysisRunResult(
            status="error", error=f"Analysis '{analysis_id}' is not an Analytic Library step for file systems")
    return _run_library_step(registry, "filesystem", slug, analysis_id, step_key)


def _executor_of_step(registry, slug: str, step_key: str) -> dict:
    """{"executor": ...} from the step's latest `step_runs` row (who actually ran it: `local` or `prefect`), or {}
    when no row is there. Never a guess: an absent executor stays absent."""
    if not step_key:
        return {}
    try:
        rows = registry.query_step_runs(slug=slug, step_key=step_key, entity_type="filesystem", limit=1)
    except Exception:  # noqa: BLE001 — a missing fact must not fail the run's own record
        return {}
    executor = (rows[0] if rows else {}).get("executor") or ""
    return {"executor": executor} if executor else {}


def execute_and_record_filesystem_analysis(slug: str, analysis_id: str, activity_id: str,
                                           *, registry=None, chain: dict | None = None) -> DatabaseAnalysisRunResult:
    """Run one file system analysis and write its terminal status onto `activity_id`, from the run queue's
    `filesystem_analysis_run` handler (the file-system twin of `execute_and_record_database_analysis`). A step of a stage
    survey (`chain` {stage, n, m}) keeps "(<Stage> survey, step n of m)" on its entry when it ends."""
    from resource_explorer.filesystem_stage_surveys import chain_label, chain_of
    from resource_explorer.registry import ProjectRegistry

    registry = registry or ProjectRegistry()
    chain = chain_of(chain)
    tail = f" {chain_label(chain['stage'], chain['n'], chain['m'])}" if chain else ""
    started = time.monotonic()
    try:
        result = run_filesystem_analysis(slug, analysis_id, registry=registry)
    except Exception as exc:  # pragma: no cover — genuinely unexpected
        log.exception("File system analysis run crashed for %s/%s", slug, analysis_id)
        registry.update_activity_status(
            activity_id, "error", summary=f"'{analysis_id}' run crashed: {exc}{tail}",
            detail=json.dumps({"analysis_id": analysis_id, "published": None, "error": str(exc),
                               "duration_s": round(time.monotonic() - started, 3), **({"chain": chain} if chain else {})}))
        return DatabaseAnalysisRunResult(status="error", error=str(exc))
    detail = {"analysis_id": analysis_id, "published": None, "duration_s": round(time.monotonic() - started, 3),
              **_executor_of_step(registry, slug, filesystem_library_step_key(analysis_id))}
    if result.status == "error":
        detail["error"] = result.error or result.summary
    else:
        detail["message"] = result.summary
    if chain:
        detail["chain"] = chain
    registry.update_activity_status(
        activity_id, result.status, summary=(result.summary or result.error or "") + tail,
        detail=json.dumps(detail), annotations=result.annotations or None)
    if result.status == "ok":
        _refresh_board_summaries_after_run(registry, "filesystem", slug, analysis_id)
    return result


def run_open_data_analysis(slug: str, analysis_id: str, *, registry=None, activity_id: str = "",
                           transport_factory=None) -> DatabaseAnalysisRunResult:
    """Run ONE analysis on ONE open data dataset (TR-54 B1), through its registered runner (`open_data.analyses`). Stores one
    result per (dataset slug, analysis_id) in `step_annotations` (entity type `open_data`), never publishes, and writes no
    Egeria element. An unknown or unbuilt analysis, or a missing dataset, is an error in words: never an ok. A runner's own
    exception propagates to `execute_and_record_open_data_analysis`, which ends the activity in error."""
    import uuid
    from datetime import datetime, timezone

    from resource_explorer.open_data import analyses
    from resource_explorer.open_data.store import OpenDataStore
    from resource_explorer.registry import ProjectRegistry
    from resource_explorer.run_queue import requested_by

    registry = registry or ProjectRegistry()
    dataset = OpenDataStore(registry).get_dataset(slug)
    if not dataset:
        return DatabaseAnalysisRunResult(status="error", error=f"Open data '{slug}' not found")
    why = analyses.refusal(analysis_id)
    if why:
        return DatabaseAnalysisRunResult(status="error", error=why)
    ctx = analyses.RunContext(registry=registry, store=OpenDataStore(registry), dataset=dataset,
                              requested_by=requested_by(), transport_factory=transport_factory)
    result = analyses.runner_for(analysis_id).run(ctx)
    measured_at = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    record = analyses.annotation_record(analysis_id, dataset, result, measured_at)
    registry.record_step_annotations("open_data", slug, analysis_id, run=activity_id or str(uuid.uuid4()),
                                     measured_at=measured_at, annotations=[record])
    return DatabaseAnalysisRunResult(status="ok", summary=result.summary, annotations=[record])


def execute_and_record_open_data_analysis(slug: str, analysis_id: str, activity_id: str,
                                          *, registry=None, transport_factory=None) -> DatabaseAnalysisRunResult:
    """Run one open data analysis and write its terminal status onto `activity_id`, from the run queue's
    `open_data_analysis_run` handler (the open-data twin of `execute_and_record_filesystem_analysis`). Never publishes:
    `published` is None in the Activity detail."""
    from resource_explorer.registry import ProjectRegistry

    registry = registry or ProjectRegistry()
    started = time.monotonic()
    try:
        result = run_open_data_analysis(slug, analysis_id, registry=registry, activity_id=activity_id,
                                        transport_factory=transport_factory)
    except Exception as exc:
        log.exception("Open data analysis run crashed for %s/%s", slug, analysis_id)
        registry.update_activity_status(
            activity_id, "error", summary=f"'{analysis_id}' run failed: {exc}",
            detail=json.dumps({"analysis_id": analysis_id, "published": None, "error": str(exc),
                               "duration_s": round(time.monotonic() - started, 3)}))
        return DatabaseAnalysisRunResult(status="error", error=str(exc))
    detail = {"analysis_id": analysis_id, "published": None, "duration_s": round(time.monotonic() - started, 3)}
    if result.status == "error":
        detail["error"] = result.error or result.summary
    else:
        detail["message"] = result.summary
    registry.update_activity_status(
        activity_id, result.status, summary=result.summary or result.error or "",
        detail=json.dumps(detail), annotations=result.annotations or None)
    return result


#: The word an override row shows for a credential typed for one run, and the row's own statement
#: that the run is not retried (the credential lives in session memory and dies with the session).
OVERRIDE_SCOPE = "this run"
NOT_RETRIED_WORDS = "not retried · credential was for this run only"


def execute_override_database_analysis(slug: str, analysis_id: str, activity_id: str,
                                       user: str, password: str, *, registry=None, login=None
                                       ) -> DatabaseAnalysisRunResult:
    """One database analysis run with a credential typed for this run only (brief section 8).

    **In-process, on RE's own engine; never the run queue and never Prefect.** The queue persists
    its payload in the registry and Prefect keeps flow parameters, and an override password may be
    neither. So this runs where the request was received (`start_in_process`), holds the password in
    memory for the call, and drops it: scrubbed from every string stored (summary, detail,
    annotations summary), kept out of log lines by `redacting_logs`, never returned. The activity
    row names the user it ran as and says it is not retried; it never carries the password.

    `login`: the named login (`database_logins.Login`) `user` and `password` came from, for a queued run made with one.
    """
    from resource_explorer.database_logins import recorded_as
    from resource_explorer.registry import ProjectRegistry
    from resource_explorer.secret_redaction import redacting_logs, scrub

    registry = registry or ProjectRegistry()
    ran_as = login.ran_as() if login else {"user": user, "scope": OVERRIDE_SCOPE}
    said = {"ran_as": ran_as} if login else {"ran_as": ran_as, "not_retried": NOT_RETRIED_WORDS}
    with redacting_logs(password), recorded_as(ran_as):
        try:
            result = run_database_analysis(
                slug, analysis_id, registry=registry,
                credentials={"user": user, "password": password})
        except Exception as exc:
            # No traceback: its frames and message are the override's to leak.
            msg = scrub(str(exc), password)
            log.error("Database analysis override run crashed for %s/%s: %s", slug, analysis_id, msg)
            registry.update_activity_status(
                activity_id, "error", summary=f"'{analysis_id}' run crashed: {msg}",
                detail=json.dumps({"analysis_id": analysis_id, "published": None, "error": msg, **said}),
            )
            return DatabaseAnalysisRunResult(status="error", error=msg)
    detail = {"analysis_id": analysis_id, "published": None, **said}
    clean = DatabaseAnalysisRunResult(
        status=result.status, summary=scrub(result.summary, password),
        error=scrub(result.error, password), annotations=scrub(result.annotations, password))
    if clean.status == "error":
        detail["error"] = clean.error or clean.summary
    else:
        detail["message"] = clean.summary
    registry.update_activity_status(
        activity_id, clean.status, summary=clean.summary or clean.error or "",
        detail=json.dumps(detail), annotations=clean.annotations or None,
    )
    if clean.status == "ok":
        _refresh_board_summaries_after_run(registry, "database", slug, analysis_id)
    return clean


def _humanise_age(seconds: float) -> str:
    """"3 minutes ago" / "2 hours ago" / "6 days ago" — coarse on purpose. The
    first version printed minutes at every scale and produced "1827 minutes
    ago", which is a number a reader has to do arithmetic on before it means
    anything."""
    if seconds < 60:
        return "less than a minute ago"
    if seconds < 3600:
        n, unit = int(seconds // 60), "minute"
    elif seconds < 86400:
        n, unit = int(seconds // 3600), "hour"
    else:
        n, unit = int(seconds // 86400), "day"
    return f"{n} {unit}{'s' if n != 1 else ''} ago"


@dataclass(frozen=True)
class Freshness:
    """Whether an analysis's data is recent enough that running it again would
    buy nothing.

    Deliberately a verdict PLUS its evidence, not a bare bool: a Run that
    declines to run has to be able to say why, and say it about the analysis
    that actually produced the data. `via` is the id whose run supplied the
    freshness — for a derived analysis that is its SOURCE, so
    `architecture_diagram` reports being fresh because `architecture_recovery`
    ran, rather than claiming a run of its own it never had.
    """

    fresh: bool
    #: "never-run" / "stale" / "fresh" — three states, because "we have no idea
    #: when this last ran" and "it ran, a while ago" are different reasons to
    #: proceed and only one of them is a measurement.
    state: str
    age_seconds: float | None
    last_run_at: str
    via: str

    def reason(self, analysis_id: str) -> str:
        """One sentence a caller can hand straight to a user."""
        if self.state == "never-run":
            return f"'{analysis_id}' has no recorded run, so it will run now."
        ago = _humanise_age(self.age_seconds or 0)
        source = "" if self.via == analysis_id else f" (via '{self.via}')"
        if self.fresh:
            return f"'{analysis_id}' has data from {ago}{source}."
        return f"'{analysis_id}' last produced data {ago}{source}."


@dataclass(frozen=True)
class RunCost:
    """What a re-run of an analysis would cost, and how we know.

    The designer's ruling on the freshness gate (FUNNEL-COST rulings,
    2026-09-13): "a gate that only says 'too fresh' reads as an obstacle; one
    that names the price reads as the system being careful with your money."
    So the skip carries the price — and, because a declared figure sitting
    where a measured one is expected is the failure the whole measurement
    spec exists to prevent, it carries the BASIS too. Three, not two:

    * ``measured`` — median wall time of this analysis's succeeded ``runs``
      rows (finished − started; never enqueued, which measures queue depth);
    * ``declared`` — no succeeded run to measure, so the catalog's
      ``run_time`` word (fast / minutes / async) stands in, labelled as such;
    * ``unknown`` — neither: not in the catalog and never run.

    Medians, never means: one sixteen-minute Egeria survey would otherwise
    carry the figure for every run of that analysis.

    **The split (designer's ruling, 2026-09-13):** "the wall clock belongs
    where someone is deciding — the cost preview and the freshness price —
    and ALWAYS SPLIT, never as one figure." Measured 2026-09-13: a run of
    `language_file_classification` took steps 0.06s, publish 92.3s (53
    writes, 1.5s median) — a single figure mixes 0.06s of analysis with ~80s
    of publishing, and publish scales with annotation COUNT, not with tier.
    `steps_seconds`/`publish_seconds` are the medians of that split across the
    same rows `seconds` above is drawn from (`split_runs` says how many); they
    are `None` until at least one activity row carries the instrumentation
    (added when `execute_and_record_analysis` started writing it), and the
    sentence falls back to the unsplit figure until then — a fabricated split
    would be worse than none.
    """

    seconds: float | None
    basis: str
    runs: int
    declared: str
    #: Whose runs supplied the figure. For a derived analysis that is its
    #: SOURCE — `architecture_diagram` costs what `architecture_recovery`
    #: costs, because that is what a re-run actually executes.
    via: str
    steps_seconds: float | None = None
    publish_seconds: float | None = None
    #: How many activity_log rows carried the split — the "median of N runs"
    #: in the split sentence, which can differ from `runs` (drawn from a
    #: different table, `runs`, and only some activity rows predate the
    #: instrumentation).
    split_runs: int = 0

    def sentence(self) -> str:
        if self.basis == "measured" and self.seconds is not None:
            n = f"median of {self.runs} run{'s' if self.runs != 1 else ''}"
            if self.steps_seconds is not None and self.publish_seconds is not None:
                # The two halves and the total must come from the SAME rows,
                # or the sentence carries numbers that disagree — the first
                # draft said "0.1s to run and 1m 32s to publish; about 2m 36s
                # in all", because "in all" was the `runs`-table median over
                # five runs (three of them before the platform redeploy) while
                # the split came from the one instrumented row. So the total
                # here is the sum of the split, and `seconds` (the whole-run
                # median, still what the button costs on average) stays in
                # the payload for callers that want it, not in this sentence.
                sn = f"median of {self.split_runs} run{'s' if self.split_runs != 1 else ''}"
                total = self.steps_seconds + self.publish_seconds
                # "about 1m 32s to publish — about 1m 32s in all" states one
                # figure twice when the run half rounds away, and a total that
                # restates its larger half verbatim reads as a bug in the
                # sentence (designer, 2026-09-13). Rule: the total names its
                # dominant half instead of repeating it, once that half is
                # more than nine tenths of the whole.
                if total > 0 and max(self.steps_seconds, self.publish_seconds) > 0.9 * total:
                    dominant = "publishing" if self.publish_seconds >= self.steps_seconds else "running"
                    tail = (f"{_humanise_duration(total)} in all, nearly all of it "
                            f"{dominant} ({sn}).")
                else:
                    tail = f"about {_humanise_duration(total)} in all ({sn})."
                return (
                    f"A re-run takes about {_humanise_split_seconds(self.steps_seconds)} "
                    f"to run and about {_humanise_split_seconds(self.publish_seconds)} "
                    f"to publish — {tail}"
                )
            return f"A re-run costs about {_humanise_duration(self.seconds)} ({n})."
        if self.basis == "declared" and self.declared:
            return (f"A re-run is declared '{self.declared}' in the catalog — "
                    f"not yet measured.")
        return "What a re-run would cost is not known — never measured, not declared."


def _humanise_duration(seconds: float) -> str:
    if seconds < 60:
        return f"{max(1, round(seconds))}s"
    m, s = divmod(round(seconds), 60)
    return f"{m}m {s:02d}s"


def _humanise_split_seconds(seconds: float) -> str:
    """Like `_humanise_duration`, but a sub-second figure keeps one decimal
    instead of rounding up to "1s" — a 0.06s step rounded that way would read
    as sixteen times its real cost, exactly the distortion the split exists
    to remove."""
    if seconds < 1:
        return f"{seconds:.1f}s"
    return _humanise_duration(seconds)


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    mid = len(ordered) // 2
    return (ordered[mid] if len(ordered) % 2
            else (ordered[mid - 1] + ordered[mid]) / 2)


def estimate_run_cost(registry, analysis_id: str, *, resource_type: str = "repo",
                      sample: int = 500) -> RunCost:
    """How long a re-run of `analysis_id` takes, from the queue's own record.

    Reads succeeded ``runs`` rows for the analysis and — for a derived
    analysis — for its sources, since those are the steps a re-run executes.
    Falls back to the catalog's declared ``run_time`` and says so; never
    presents a declared word as a measurement.
    """
    from datetime import datetime

    from resource_explorer.surveyors.analysis_catalog_reader import get_analyses
    from resource_explorer.surveyors.repo_survey_definition_adapter import (
        repo_analysis_derived_sources,
    )

    candidates = [analysis_id, *repo_analysis_derived_sources(analysis_id)]
    durations: dict[str, list[float]] = {aid: [] for aid in candidates}
    # No broad except here: if the queue or the catalog cannot be read, the
    # skip fails loudly rather than reporting a price of "unknown" that looks
    # like a measurement of absence. Same registry the route already depends on.
    rows = registry.list_runs(kind="analysis_run", state="succeeded", limit=sample)
    for row in rows:
        try:
            target = json.loads(row.get("target") or "{}")
        except ValueError:
            continue
        aid = target.get("analysis_id")
        if aid not in durations:
            continue
        t0, t1 = row.get("started_at") or "", row.get("finished_at") or ""
        if not t0 or not t1:
            continue
        try:
            secs = (datetime.fromisoformat(t1) - datetime.fromisoformat(t0)).total_seconds()
        except ValueError:
            continue
        if secs >= 0:
            durations[aid].append(secs)

    # The analysis's own runs first; a derived analysis with no runs of its
    # own costs what its source costs.
    for aid in candidates:
        if durations[aid]:
            steps_seconds = publish_seconds = None
            split_runs = 0
            split_rows = registry.analysis_run_activity_seconds([aid]).get(aid, [])
            if split_rows:
                split_runs = len(split_rows)
                steps_vals = [s for s, _ in split_rows if s is not None]
                publish_vals = [p for _, p in split_rows if p is not None]
                if steps_vals:
                    steps_seconds = _median(steps_vals)
                if publish_vals:
                    publish_seconds = _median(publish_vals)
            return RunCost(_median(durations[aid]), "measured", len(durations[aid]),
                           _declared_run_time(analysis_id, resource_type, get_analyses), aid,
                           steps_seconds=steps_seconds, publish_seconds=publish_seconds,
                           split_runs=split_runs)

    declared = _declared_run_time(analysis_id, resource_type, get_analyses)
    return RunCost(None, "declared" if declared else "unknown", 0, declared, analysis_id)


def _declared_run_time(analysis_id: str, resource_type: str, get_analyses) -> str:
    for entry in get_analyses(resource_type, include_egeria_live=False):
        if entry.get("id") == analysis_id:
            return str(entry.get("run_time") or "")
    return ""


def assess_freshness(registry, entity_type: str, slug: str, analysis_id: str,
                     max_age_seconds: int | None = None) -> Freshness:
    """Is `analysis_id`'s data newer than the freshness threshold?

    Reads `get_analysis_last_run`, which since 2026-09-09 credits a derived
    analysis's run to the source whose steps it actually ran — this function
    depends on that fix and would otherwise report the recovery stale moments
    after a diagram run had rewritten its data.

    Considers the analysis's SOURCES as well as itself, in the other direction:
    `architecture_diagram` derives from `architecture_recovery`'s steps, so a
    recent run of the recovery makes the diagram's data current even though the
    diagram itself has never been run. Takes the most recent of the two.

    A run recorded as `error` does NOT count as freshness — its data is the old
    data, and refusing to re-run after a failure is the one behaviour nobody
    would want.
    """
    from datetime import UTC, datetime

    from resource_explorer.config import get_config
    from resource_explorer.surveyors.repo_survey_definition_adapter import (
        repo_analysis_derived_sources,
    )

    if max_age_seconds is None:
        max_age_seconds = get_config().runs.freshness_seconds

    runs = registry.get_analysis_last_run(entity_type, slug)
    candidates = [analysis_id, *repo_analysis_derived_sources(analysis_id)]

    best_ts, best_via = None, analysis_id
    for aid in candidates:
        row = runs.get(aid) or {}
        if row.get("last_run_status") == "error":
            continue
        raw = row.get("last_run_at") or ""
        if not raw:
            continue
        try:
            ts = datetime.fromisoformat(str(raw))
        except ValueError:
            continue
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=UTC)
        if best_ts is None or ts > best_ts:
            best_ts, best_via = ts, aid

    if best_ts is None:
        return Freshness(False, "never-run", None, "", analysis_id)

    age = (datetime.now(UTC) - best_ts).total_seconds()
    # A negative age means a clock skew or a future-dated row; treat it as stale
    # rather than as infinitely fresh, so a bad timestamp can never wedge an
    # analysis into never running again.
    fresh = 0 <= age < max_age_seconds
    return Freshness(fresh, "fresh" if fresh else "stale", age,
                     best_ts.isoformat(), best_via)


def build_analysis_last_activity(registry, entity_type: str, slug: str) -> dict[str, dict]:
    """{analysis_id: {last_run_at, last_run_status, last_published_at, ...}}
    for every local analysis_catalog entry of `entity_type` against `slug` —
    generalized out of `projects.py`'s `GET /{slug}/analyses/last-activity`
    (repo-only route, added first) so database and filesystem get the same
    per-analysis "Last run"/"Published" badge data their own Analyses cards
    were missing entirely (docs/Backlog.md: in classic, a survey visibly ran
    — 200 OK, confirmed via network tab — and every per-analysis card still
    showed no run/result indicator, because `_loadAnalysisCatalogPanel()`
    only ever fetched this for `resourceType === 'repo'`).

    `last_run_*` is real, attributed data for every entity_type now that
    `ProjectRegistry.get_analysis_last_run()` is generalized (see its
    docstring and `database/survey_definition_adapter.py`'s
    `DATABASE_SURVEYOR_STEP_MAP`).

    `last_published_at`/`last_published_scope` are NOT yet real data for
    database/filesystem: `record_published_annotation_types()`/
    `record_published_analyses()` — the tables this reads — are written only
    from `EgeriaPublisher` on the repo publish path (`surveyors/
    egeria_publisher.py`); `EgeriaDatabaseSurveyor.publish_step_annotations`
    and the filesystem equivalent never call them. So for database/
    filesystem this always returns empty publish fields today — an honest
    "not established", not a wrong "never published" — until that publish
    path is wired up too (logged as a follow-up in docs/Backlog.md rather
    than guessed at here; building the two-tier recorded/shared fallback the
    repo endpoint uses on top of data that plain doesn't exist yet would be
    exactly the "Never run"/"Published today" contradiction this endpoint
    exists to avoid, aimed at the wrong field).

    `publish_stale` is likewise always False for non-repo entity_types today:
    nothing writes a `f"{entity_type}_publish"` Egeria linkage row for
    database/filesystem (`get_egeria_linkage` has no such writer outside the
    repo path), so there is no staleness signal to report — never a lie,
    since a card only shows the flag alongside a real `last_published_at`,
    which is itself always empty here.
    """
    from resource_explorer.surveyors.analysis_catalog_reader import get_analyses

    last_run = registry.get_analysis_last_run(entity_type, slug)
    unattributed = last_run.pop("__unattributed_surveys__", {}).get("count", 0)
    published_by_type = registry.get_last_published_annotation_types(slug)
    published_by_analysis = registry.get_last_published_analyses(slug)
    publish_linkage = registry.get_egeria_linkage(f"{entity_type}_publish", slug) or {}
    publish_stale = publish_linkage.get("status") == "stale"
    publish_uncatalogued = publish_linkage.get("status") == "uncatalogued"

    from resource_explorer.catalogue_commit import _ts, egeria_reset_at_or_none, publish_fields
    reset_at = egeria_reset_at_or_none(registry, slug)  # None: publish_fields says it could not check

    result: dict[str, dict] = {}
    for a in get_analyses(entity_type, include_egeria_live=False):
        run = last_run.get(a["id"], {})
        recorded = published_by_analysis.get(a["id"])
        own_types = a.get("annotation_types") or []
        shared = [t for t in own_types if t in published_by_type]
        if recorded:
            pub_at, pub_scope = recorded, "analysis"
        elif shared:
            pub_at, pub_scope = max((published_by_type[t] for t in shared), key=_ts), entity_type
        else:
            pub_at, pub_scope = "", ""
        result[a["id"]] = {
            "last_run_at": run.get("last_run_at", ""),
            "last_run_status": run.get("last_run_status", ""),
            "last_run_basis": ("measured" if run.get("last_run_at")
                               else "not_established" if unattributed else "never_run"),
            "unattributed_surveys": unattributed,
            "last_run_via": run.get("last_run_via", ""),
            "last_run_derived_from": run.get("last_run_derived_from", ""),
            "last_run_partial": run.get("last_run_partial", False),
            "last_publish_proof": run.get("last_publish_proof"),
            "last_published_at": pub_at,
            "last_published_scope": pub_scope,
            **publish_fields(registry, slug, pub_at, reset_at),
            "publish_stale": bool(pub_at) and publish_stale,
            "publish_uncatalogued": publish_uncatalogued,
        }
    result["__auto_publishes__"] = {
        "auto_publishes": registry.has_assigned_egeria_project(entity_type, slug),
    }
    return result


def _results_map_for(entity_type: str):
    """(results_map, headline_map) for `entity_type` — the three per-type
    constants `build_survey_results` reads results/headlines from.

    Copies, not the module's dicts (F50): `survey_step_host.attach` adds the
    Analytic Library steps' readers to those dicts, and a catalog read inside
    the loop over them (or another thread's refresh) could do so mid-iteration
    — "dictionary changed size during iteration" under `pytest -n 4`. A caller
    only reads them, so a snapshot taken here is the same answer."""
    if entity_type == "database":
        from resource_explorer.surveyors.database.survey_definition_adapter import (
            DATABASE_ANALYSIS_HEADLINE_MAP,
            DATABASE_ANALYSIS_RESULTS_MAP,
        )
        return dict(DATABASE_ANALYSIS_RESULTS_MAP), dict(DATABASE_ANALYSIS_HEADLINE_MAP)
    if entity_type == "filesystem":
        from resource_explorer.surveyors.filesystem.survey_definition_adapter import (
            FILESYSTEM_ANALYSIS_HEADLINE_MAP,
            FILESYSTEM_ANALYSIS_RESULTS_MAP,
        )
        return dict(FILESYSTEM_ANALYSIS_RESULTS_MAP), dict(FILESYSTEM_ANALYSIS_HEADLINE_MAP)
    from resource_explorer.surveyors.repo_survey_definition_adapter import (
        REPO_ANALYSIS_HEADLINE_MAP,
        REPO_ANALYSIS_RESULTS_MAP,
    )
    return dict(REPO_ANALYSIS_RESULTS_MAP), dict(REPO_ANALYSIS_HEADLINE_MAP)


def list_survey_result_boards(registry, entity_type: str, slug: str, stage: str = "") -> dict:
    """The By-analysis contents board's cheap half: [{id, title, description,
    analysis_ids}] for `entity_type`/`stage` — catalog metadata ONLY, no
    results/headline reader is called. Exists so the /next By-analysis pane
    (`app.js`'s `loadByAnalysisPane`) can paint its table-of-contents and
    fire one fetch per board (`build_survey_results(..., board_id=...)`
    below) instead of waiting on `build_survey_results`' full sweep, which
    `build_survey_results`'s own docstring already measured at 109s on one
    repo's Analysis stage — see BRIEF-BY-ANALYSIS-PANEL-USABILITY.md's
    "Progressive render" section, added 2026-09-28 for exactly this.

    Same id/title/description shape `build_survey_results` returns per
    board, minus `analyses`/`has_results`/timestamps — a caller that wants
    those already has `build_survey_results(..., board_id=this board's id)`
    to fetch them one board at a time.
    """
    if entity_type == "repo":
        from resource_explorer.surveyors.repo_survey_definition_adapter import (
            SURVEY_RESULT_DASHBOARDS,
            get_dashboard_stages,
        )

        boards = []
        for dashboard in SURVEY_RESULT_DASHBOARDS.values():
            stages = get_dashboard_stages(dashboard.analysis_ids)
            if stage and stage not in stages:
                continue
            boards.append({
                "id": dashboard.id,
                "title": dashboard.title,
                "description": dashboard.description,
                "analysis_ids": list(dashboard.analysis_ids),
                "stages": stages,
            })
        return {"slug": slug, "stage": stage, "boards": boards}

    from resource_explorer.surveyors.analysis_catalog_reader import get_analyses

    results_map, _headline_map = _results_map_for(entity_type)
    catalog_by_id = {a["id"]: a for a in get_analyses(entity_type, include_egeria_live=False)}
    boards = []
    for analysis_id in results_map:
        entry = catalog_by_id.get(analysis_id)
        this_stage = ((entry or {}).get("intent") or "").strip().lower()
        if stage and stage != this_stage:
            continue
        boards.append({
            "id": analysis_id,
            "title": (entry or {}).get("name") or analysis_id.replace("_", " ").title(),
            "description": (entry or {}).get("description") or "",
            "analysis_ids": [analysis_id],
            "stages": [this_stage] if this_stage else [],
        })
    return {"slug": slug, "stage": stage, "boards": boards}


def build_survey_results(
    registry, entity_type: str, slug: str, stage: str = "", include_empty: bool = False,
    board_id: str = "",
) -> dict:
    """Tier 2 — the Survey Results ("By analysis") dashboards for any
    entity_type, generalized out of `projects.py`'s `_survey_results_sync`
    (repo-only route, added first; see docs/Backlog.md's "By analysis" was
    repo-only entry) the same way `build_analysis_last_activity` above
    generalized the analyses/last-activity route.

    For `entity_type == "repo"` this reproduces the original route exactly —
    same curated `SURVEY_RESULT_DASHBOARDS` groupings, same stage/perspective/
    publish-state derivation.

    Database and filesystem have no such curated groupings (`docs/survey-
    results-dashboard-plan.md`'s dashboard design was written for repo only,
    and building repo's kind of multi-analysis, themed dashboard for the
    other two entity_types is real design work, not a generalization of this
    function). So for those two entity_types, this SYNTHESIZES one dashboard
    per analysis_id that has an entry in the type's own *_ANALYSIS_RESULTS_MAP
    — literally "by analysis", which is what the pane is named and what the
    frontend gate (`paneNeedsRepoBackend` in app.js) has been describing this
    gap as. Every other field (has_results, last_published_at, publish_stale,
    last_surveyed_at) is computed the same way the repo branch computes it,
    just scoped to that one analysis_id's own annotation_types instead of a
    dashboard's union.

    **The read-cost fix (2026-09-28, BOARD-SUMMARY-READ-COST-IMPLEMENTED.md):** when `board_id` is
    **given, this first tries
    `registry.get_board_summary` — a single-row read of what a writer
    (`_refresh_board_summaries_after_run` below, called from
    `execute_and_record_analysis`/`execute_and_record_database_analysis` at
    run completion) already computed and persisted. That summary is used as-
    is when it exists and is at least as new as the most recent recorded run
    that can change the board (`_analyses_that_change`); otherwise
    this falls through to the expensive per-call recompute below exactly as
    before PR #346/this change. Whenever board_id is given and this DOES
    recompute (summary missing, stale, or entity_type/board_id combination
    this reader has never seen written), the freshly-built dashboard dict is
    persisted before returning, so the next read of the same board is fast —
    a form of self-healing that needs no separate backfill step. Measured
    before this fix: `db_classification` 25.8s, `db_relationship_graph`
    12.2s, `db_fingerprint` 10.4s, per call, on adventureworks discovery
    boards — see the IMPLEMENTED doc for the full before/after table.
    """
    if board_id:
        fast = _read_board_summary_if_fresh(registry, entity_type, slug, board_id, stage, include_empty)
        if fast is not None:
            # The persisted summary was written before any reset; the marker is read NOW, every time.
            _status = (registry.get_egeria_linkage(f"{entity_type}_publish", slug) or {}).get("status")
            # So was its survey time, and a survey that did not touch this board has still happened since.
            _getter = {"repo": registry.get, "database": registry.get_database}.get(entity_type)
            _entity = _getter(slug) if _getter else None
            for _board in fast.get("dashboards") or []:
                _board.update(_reset_fields(registry, slug, _board.get("last_published_at", "")))
                # the persisted copy's publish flags are corrected the same way: from the linkage row, now
                _board["publish_stale"] = bool(_board.get("last_published_at")) and _status == "stale"
                _board["publish_uncatalogued"] = _status == "uncatalogued"
                if _entity is not None:
                    _board["last_surveyed_at"] = getattr(_entity, "last_surveyed_at", "") or ""
                _stamp_own_run(registry, entity_type, slug, _board)
                _stamp_result_state(registry, entity_type, slug, _board)
            return fast
    # Which run the results about to be read belong to. Working a board out can take a minute: a run that starts and ends
    # meanwhile must not lend its time to the results from before it.
    run_before = _board_run(registry, entity_type, slug, board_id) if board_id else ("", False)

    from resource_explorer.catalogue_commit import _ts
    from resource_explorer.surveyors.analysis_catalog_reader import get_analyses

    results_map, headline_map = _results_map_for(entity_type)
    published_by_type = registry.get_last_published_annotation_types(slug)
    _publish_status = (registry.get_egeria_linkage(f"{entity_type}_publish", slug) or {}).get("status")
    publish_stale = _publish_status == "stale"
    publish_uncatalogued = _publish_status == "uncatalogued"
    last_surveyed_at = ""
    getter = {
        "repo": registry.get, "database": registry.get_database, "filesystem": registry.get_filesystem,
    }.get(entity_type)
    entity = getter(slug) if getter else None
    if entity is not None:
        last_surveyed_at = getattr(entity, "last_surveyed_at", "") or ""

    dashboards: list[dict] = []

    if entity_type == "repo":
        from resource_explorer.surveyors.repo_survey_definition_adapter import (
            SURVEY_RESULT_DASHBOARDS,
            get_dashboard_annotation_types,
            get_dashboard_perspectives,
            get_dashboard_stages,
        )

        for dashboard in SURVEY_RESULT_DASHBOARDS.values():
            if board_id and dashboard.id != board_id:
                continue
            stages = get_dashboard_stages(dashboard.analysis_ids)
            if stage and stage not in stages:
                continue
            analyses = _read_analyses(registry, slug, dashboard.analysis_ids, results_map, headline_map)
            has_results = any(_results_have_data(a["results"]) for a in analyses)
            if not has_results and not include_empty:
                continue
            dashboard_types = get_dashboard_annotation_types(dashboard.analysis_ids)
            last_published_at = max(
                (published_by_type[t] for t in dashboard_types if t in published_by_type),
                key=_ts, default="",
            )
            dashboards.append({
                "id": dashboard.id,
                "title": dashboard.title,
                "description": dashboard.description,
                "render": dashboard.render,
                "custom_renderer": dashboard.custom_renderer,
                "perspectives": get_dashboard_perspectives(dashboard.analysis_ids),
                "stages": stages,
                "has_results": has_results,
                "analyses": analyses,
                "last_published_at": last_published_at,
                **_reset_fields(registry, slug, last_published_at),
                "publish_stale": bool(last_published_at) and publish_stale,
                "publish_uncatalogued": publish_uncatalogued,
                "last_surveyed_at": last_surveyed_at,
            })
        for _d in dashboards:
            _stamp_own_run(registry, entity_type, slug, _d)
            _stamp_result_state(registry, entity_type, slug, _d)
        if board_id and dashboards:
            _persist_board_summary(registry, entity_type, slug, board_id, dashboards[0], run_before)
        return {"slug": slug, "stage": stage, "dashboards": dashboards}

    # database / filesystem: one synthesized dashboard per analysis_id that
    # this entity_type actually has a results reader for.
    #
    # **Stage filter runs BEFORE `_read_analyses` (2026-09-28, the second
    # half of the read-cost fix).** `_read_analyses` is the expensive call —
    # it invokes this analysis_id's `results_reader`/`headline_reader`, the
    # same readers this whole change exists to stop paying for repeatedly.
    # Harmless when `board_id` scopes the loop to one analysis_id (the
    # common case, one iteration either way), but for a stage-wide call with
    # no board_id (`GET .../survey-results?stage=discovery`, no board_id —
    # e.g. a legacy/non-progressive caller, or the pre-#346 pane) the OLD
    # order paid the full read cost for EVERY analysis_id in `results_map`,
    # including every other stage's, before checking whether this one's
    # stage even matched — reading (and discarding) every OTHER stage's
    # boards' full cost for a call that only wanted one stage's.
    catalog_by_id = {a["id"]: a for a in get_analyses(entity_type, include_egeria_live=False)}
    step_logins: dict | None = None                     # read once for all the boards, and only when one has results
    for analysis_id in results_map:
        if board_id and analysis_id != board_id:
            continue
        entry = catalog_by_id.get(analysis_id)
        this_stage = ((entry or {}).get("intent") or "").strip().lower()
        if stage and stage != this_stage:
            continue
        analyses = _read_analyses(registry, slug, [analysis_id], results_map, headline_map)
        has_results = any(_results_have_data(a["results"]) for a in analyses)
        if not has_results and not include_empty:
            continue
        annotation_types = (entry or {}).get("annotation_types") or []
        last_published_at = max(
            (published_by_type[t] for t in annotation_types if t in published_by_type),
            key=_ts, default="",
        )
        dashboards.append({
            "id": analysis_id,
            "title": (entry or {}).get("name") or analysis_id.replace("_", " ").title(),
            "description": (entry or {}).get("description") or "",
            "render": "custom",
            "custom_renderer": "",
            "perspectives": [],
            "stages": [this_stage] if this_stage else [],
            "has_results": has_results,
            "analyses": analyses,
            "last_published_at": last_published_at,
            **_reset_fields(registry, slug, last_published_at),
            "publish_stale": bool(last_published_at) and publish_stale,
            "publish_uncatalogued": publish_uncatalogued,
            "last_surveyed_at": last_surveyed_at,
        })
        # Kept with the stored board: it names the login of THESE results, not of a later run they do not hold. Only there when
        # it was not the stored login.
        if has_results and entity_type == "database":
            step_logins = registry.last_step_logins(entity_type, slug) if step_logins is None else step_logins
            if login := _made_with(registry, entity_type, slug, [analysis_id], step_logins):
                dashboards[-1]["made_with"] = login
    # An analysis in the catalog with a step but no results reader has no board above. Asked for by id, it answers
    # with a board that says so (`no_results_view`), not with nothing: the pane read a missing board as an error.
    if board_id and include_empty and board_id not in results_map and board_id in catalog_by_id:
        entry = catalog_by_id[board_id]
        this_stage = ((entry or {}).get("intent") or "").strip().lower()
        if not stage or stage == this_stage:
            dashboards.append({
                "id": board_id,
                "title": entry.get("name") or board_id.replace("_", " ").title(),
                "description": entry.get("description") or "",
                "render": "custom", "custom_renderer": "", "perspectives": [],
                "stages": [this_stage] if this_stage else [],
                "has_results": False, "no_results_view": True, "analyses": [],
                "last_published_at": "", **_reset_fields(registry, slug, ""),
                "publish_stale": False, "publish_uncatalogued": publish_uncatalogued,
                "last_surveyed_at": last_surveyed_at,
            })
    for _d in dashboards:
        _stamp_own_run(registry, entity_type, slug, _d)
        _stamp_result_state(registry, entity_type, slug, _d)
    if board_id and dashboards and not dashboards[0].get("no_results_view"):
        _persist_board_summary(registry, entity_type, slug, board_id, dashboards[0], run_before)
    return {"slug": slug, "stage": stage, "dashboards": dashboards}


def _board_analysis_ids(entity_type: str, board_id: str) -> list[str]:
    """The analysis_id(s) a board_id's freshness should be judged against —
    just `[board_id]` for database/filesystem (1:1), or a repo dashboard's
    own `analysis_ids` when `board_id` names one of `SURVEY_RESULT_
    DASHBOARDS`. `[]` when `board_id` names neither (caller falls back to
    the expensive recompute, which will itself return no dashboard for an
    unknown id — same as today)."""
    if entity_type == "repo":
        from resource_explorer.surveyors.repo_survey_definition_adapter import SURVEY_RESULT_DASHBOARDS

        dashboard = SURVEY_RESULT_DASHBOARDS.get(board_id)
        return list(dashboard.analysis_ids) if dashboard else []
    return [board_id]


def _scans_behind(analysis_ids: list[str]) -> set[str]:
    """The steps whose scan of the database is behind these analyses' results: their own, or, for one that works its answer
    out from what is stored, the scan it reads."""
    from resource_explorer.registry import _analysis_step_map
    from resource_explorer.surveyors.database.survey_definition_adapter import STEPS_THAT_READ_STORED_RESULTS

    if "grant_change" in analysis_ids:
        return {"postgres_operations"}                  # worked out from the grants, which another scan reads
    return {STEPS_THAT_READ_STORED_RESULTS.get(s, s) for a in analysis_ids for s in _analysis_step_map("database").get(a, [])}


def _analyses_that_change(entity_type: str, board_id: str) -> list[str]:
    """The analyses whose run can change what this board says: its own, and for a database every one that runs a scan behind
    it. One scan fills several boards, so a Schema Inventory run also brings new row counts."""
    own = _board_analysis_ids(entity_type, board_id)
    if entity_type != "database" or not own:
        return own
    from resource_explorer.registry import _analysis_step_map

    scans = _scans_behind(own)
    return own + [a for a, steps in _analysis_step_map(entity_type).items() if a not in own and scans.intersection(steps)]


def _latest_run_at(registry, entity_type: str, slug: str, analysis_ids: list[str]) -> str:
    """The newest `last_run_at` (ISO, lexically comparable) any of these
    analysis_ids has recorded — `""` when none of them has ever run."""
    last_run = registry.get_analysis_last_run(entity_type, slug)
    return max(
        (last_run.get(aid, {}).get("last_run_at") or "" for aid in analysis_ids),
        default="",
    )


def _made_with(registry, entity_type: str, slug: str, analysis_ids: list[str], logins: dict | None = None) -> dict | None:
    """The login a database's result was made with, when it was not the stored one that everyone uses: `Login.ran_as()`, or
    {user, scope} for one typed for a single run. It is the login of the newest finished run of a step behind the result,
    however that run was started. A result worked out from what is stored has the login of the scan it was worked out from.
    `logins`: `registry.last_step_logins`, when the caller has read it already."""
    if entity_type != "database":
        return None
    behind = _scans_behind(analysis_ids)
    logins = registry.last_step_logins(entity_type, slug) if logins is None else logins
    found = [logins[s] for s in behind if s in logins]
    return max(found, key=lambda at_login: at_login[0])[1] if found else None


def _stamp_own_run(registry, entity_type: str, slug: str, board: dict) -> None:
    """`board["last_run_at"]`: when THIS board's own analysis_id(s) last ran
    (the attributed activity time), "" when none did. `last_surveyed_at` on
    the same board is the whole resource's survey time and says nothing about
    this card; the header must not present it as the card's own run."""
    try:
        ids = _board_analysis_ids(entity_type, board.get("id", "")) or [board.get("id", "")]
        board["last_run_at"] = _latest_run_at(registry, entity_type, slug, [i for i in ids if i])
    except Exception:
        board["last_run_at"] = ""


#: The result states a board carries (`result_state`), each derived from stored proof rows (activity_log's recorded
#: step list, step_runs, a section-coverage row, the result rows themselves), never from which branch the code took.
#: `survey_unattributed` is a sixth the design did not list: a survey whose row records no step list cannot say
#: whether this analysis's step ran, and "not requested" or "ran, no rows" would each be a guess.
RESULT_STATES = ("has_results", "not_requested", "ran_no_rows", "predates_storage", "never_surveyed",
                 "no_results_view", "survey_unattributed")

#: When an analysis's local result store began. A survey that executed the step before this left verdicts only in
#: Egeria annotations, so "no rows" then says nothing about the step. Only analyses whose store start is known.
#: database_column_matches: PR #759 merged 2026-10-19 21:04 -0500.
_COLUMN_MATCH_STORE_START = "2026-10-20T02:04:52+00:00"
RESULT_STORE_STARTS: dict[str, str] = {
    "data_class_match": _COLUMN_MATCH_STORE_START,
    "reference_data_match": _COLUMN_MATCH_STORE_START,
}

#: Analyses whose step writes a section-coverage row on every completed run, even when it has no rows: that row is
#: the proof the step ran, so an empty result is "ran, no rows" and not "never run".
RESULT_COVERAGE_SECTIONS: dict[str, str] = {
    "data_class_match": "column_matches",
    "reference_data_match": "column_matches",
}

#: A recorded step whose status is one of these did not execute.
_STEP_NOT_EXECUTED = frozenset({
    "skipped_by_design", "skipped", "unknown_step", "not_executed_no_egeria_handler", "unrecognized_engine",
})


def _parse_ts(value):
    from datetime import datetime, timezone
    try:
        d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _latest_survey_record(registry, entity_type: str, slug: str) -> dict | None:
    """The newest `survey` activity row of a whole survey: {"ts", "steps"}. One analysis run on its own also leaves a
    `survey` row, and so does each Publish on Curate; neither is the resource's last survey (read as one, it made every
    other analysis "not in the last survey"). `steps` is the set of step keys that EXECUTED, read from the
    row's own recorded list, else from the step_runs snapshot that ended at it; None when neither names any (the
    survey is on record, its steps are not)."""
    with registry._conn() as conn:
        # A survey that was not run (`survey_refusal`) started no step, so it is not the latest survey.
        row = conn.execute(
            "SELECT ts, detail FROM activity_log WHERE entity_type = ? AND entity_slug = ? "
            "AND operation = 'survey' AND COALESCE(intent, '') <> 'curate' "
            "AND COALESCE(detail, '') NOT LIKE ? AND COALESCE(detail, '') NOT LIKE ? "
            "ORDER BY ts DESC LIMIT 1",
            (entity_type, slug, '{"not_run": %', '{"survey_definition_ref": "synthetic::%')).fetchone()
    if row is None:
        return None
    try:
        detail = json.loads(row["detail"] or "{}")
    except (TypeError, ValueError):
        detail = {}
    listed = (detail.get("steps") or []) if isinstance(detail, dict) else []
    keys = {
        s.get("re_analysis_step") or str(s.get("step") or "").rsplit("::", 1)[-1]
        for s in listed if isinstance(s, dict) and (s.get("status") or "") not in _STEP_NOT_EXECUTED
    }
    if listed:
        return {"ts": row["ts"], "steps": keys}
    end = _parse_ts(row["ts"])
    runs = registry._step_run_times(entity_type, slug)
    for _, t in runs:
        start = _parse_ts(t)
        if end is not None and start is not None and 0 <= (end - start).total_seconds() <= 7200:
            return {"ts": row["ts"], "steps": {k for k, tt in runs if tt == t}}
    return {"ts": row["ts"], "steps": None}


def _coverage_proof(registry, entity_type: str, slug: str, section: str) -> str:
    """Newest `surveyed_at` of a coverage row for `section`, "" when none was ever written."""
    try:
        table, slug_column = registry._coverage_table(entity_type)
        with registry._conn() as conn:
            row = conn.execute(
                f"SELECT MAX(surveyed_at) AS at FROM {table} WHERE {slug_column} = ? AND section = ?",
                (slug, section)).fetchone()
        return (dict(row).get("at") if row else "") or ""
    except Exception:
        return ""


def derive_result_state(registry, entity_type: str, slug: str, board: dict) -> str:
    """One of RESULT_STATES for a board, from proof rows. See RESULT_STATES."""
    if board.get("no_results_view"):
        return "no_results_view"
    if board.get("has_results"):
        return "has_results"
    from resource_explorer.registry import _analysis_step_map

    ids = [i for i in (_board_analysis_ids(entity_type, board.get("id", "")) or [board.get("id", "")]) if i]
    own_run = board.get("last_run_at") or ""
    survey = _latest_survey_record(registry, entity_type, slug)
    if not (board.get("last_surveyed_at") or survey or own_run):
        return "never_surveyed"

    def _predates(when) -> bool:
        starts = [RESULT_STORE_STARTS.get(i) for i in ids]
        t = _parse_ts(when)
        return bool(starts) and all(starts) and t is not None and t < _parse_ts(min(starts))

    # A section-coverage row is written whenever the step completes, even with no rows.
    sections = {RESULT_COVERAGE_SECTIONS[i] for i in ids if i in RESULT_COVERAGE_SECTIONS}
    for section in sections:
        at = _coverage_proof(registry, entity_type, slug, section)
        if at:
            return "ran_no_rows"

    smap = _analysis_step_map(entity_type)
    owned = {k for i in ids for k in smap.get(i, [])}
    survey_ts = _parse_ts(survey["ts"]) if survey else None
    in_survey = None
    if survey and survey["steps"] is not None and owned:
        in_survey = bool(owned & survey["steps"])
    own_t = _parse_ts(own_run) if own_run else None
    own_after = own_t is not None and (survey_ts is None or own_t > survey_ts)
    if in_survey or own_after:
        return "predates_storage" if _predates(survey["ts"] if in_survey else own_run) else "ran_no_rows"
    if in_survey is False:
        return "not_requested"
    return "survey_unattributed"


def _stamp_result_state(registry, entity_type: str, slug: str, board: dict) -> None:
    """`board["result_state"]`, derived NOW from proof rows (also on a persisted summary, like `_reset_fields`)."""
    try:
        board["result_state"] = derive_result_state(registry, entity_type, slug, board)
    except Exception:
        log.exception("result_state for %s/%s/%s", entity_type, slug, board.get("id"))
        board["result_state"] = "survey_unattributed"


def _reset_fields(registry, slug: str, published_at: str) -> dict:
    """`published_state` / `egeria_reset_at` for a board, from the `egeria_reset` marker (see
    catalogue_commit.publish_fields). Read at answer time, so a persisted board summary written before a
    reset is corrected on the way out."""
    from resource_explorer.catalogue_commit import publish_fields
    return publish_fields(registry, slug, published_at)


#: Entity types whose boards are never served from `board_summary`. A stored board is judged only against the runs of its
#: own analysis, but a file system's answers also change with a later walk, with narrative heads read on their own, and
#: with a new version's words, none of which is such a run: "0 narrative file heads read in 0 folders" stayed on the page,
#: through reloads, after the reader had stopped saying it. These readers open stored rows only, as the Questions tab
#: does on every read, so the board is worked out when it is asked for.
READ_LIVE = frozenset({"filesystem"})
#: The key a stored board carries beside its own: which version of the readers wrote its words (`_readers_version`).
WORDS_FROM = "_words_from"


@functools.lru_cache(maxsize=1)
def _readers_version() -> str:
    """A short hash of the code and catalog that turn stored results into a board's words. A database's or repository's
    readers can take tens of seconds, so their boards are kept; one kept by other code is worked out again on its next
    read, once, never shown in an older version's words. (`backfill-board-summaries` does that ahead of a visitor.)"""
    import hashlib
    from pathlib import Path

    here = Path(__file__).resolve()
    root = here.parent.parent
    files = [here, root / "configdata" / "analysis_catalog.yaml", *sorted((root / "surveyors").rglob("*.py"))]
    h = hashlib.sha256()
    for f in files:
        h.update(str(f.relative_to(root)).encode() + b"\0" + f.read_bytes() + b"\0")
    return h.hexdigest()[:16]


def _read_board_summary_if_fresh(
    registry, entity_type: str, slug: str, board_id: str, stage: str, include_empty: bool,
) -> dict | None:
    """The fast path: a persisted `board_summary` row, used as-is when it's
    at least as new as the latest recorded run that can change it (`_analyses_that_change`) —
    `None` when there is nothing persisted, it's stale, or `board_id` isn't
    one this reader recognises (any of which means "fall through to the
    expensive recompute", exactly as if this function did not exist).

    Applies the SAME stage/include_empty filtering the expensive path would
    have — a fast answer that skipped those checks would disagree with the
    slow one about what to return, which is the one thing a read-cost-only
    change must never do (see this function's caller's docstring).
    """
    if entity_type in READ_LIVE:
        return None
    analysis_ids = _analyses_that_change(entity_type, board_id)
    if not analysis_ids:
        return None
    persisted = registry.get_board_summary(entity_type, slug, board_id)
    if persisted is None:
        return None
    # A blank `source_run_at` is a summary from before any recorded run: used until there is one, stale after.
    if (persisted["source_run_at"] or "") < _latest_run_at(registry, entity_type, slug, analysis_ids):
        return None  # stale — a newer run exists than this summary reflects
    board = persisted["summary"]
    if not isinstance(board, dict) or board.get("id") != board_id:
        return None  # malformed/mismatched row — recompute rather than trust it
    if board.pop(WORDS_FROM, "") != _readers_version():
        return None  # another version's words
    if stage and stage not in (board.get("stages") or []):
        return {"slug": slug, "stage": stage, "dashboards": []}
    if not board.get("has_results") and not include_empty:
        return {"slug": slug, "stage": stage, "dashboards": []}
    return {"slug": slug, "stage": stage, "dashboards": [board]}


_RUN_GOING = frozenset({"running", "queued", "pending", "claimed", "submitted"})


def _board_run(registry, entity_type: str, slug: str, board_id: str) -> tuple[str, bool]:
    """(when the newest run that can change the board started, whether such a run is going now)."""
    last_run = registry.get_analysis_last_run(entity_type, slug)
    runs = [last_run.get(a, {}) for a in _analyses_that_change(entity_type, board_id) or [board_id]]
    return (max((r.get("last_run_at") or "" for r in runs), default=""),
            any((r.get("last_run_status") or "").lower() in _RUN_GOING for r in runs))


def _persist_board_summary(registry, entity_type: str, slug: str, board_id: str, board: dict,
                           run_before: tuple[str, bool]) -> None:
    """Write `board` (one dashboard dict, exactly as returned to a caller)
    as this board's fast-read row. Never raises — a persist failure must not
    turn a successful read into an error; the next read just falls back to
    recomputing again, same as if this had never been called."""
    if entity_type in READ_LIVE:
        return
    try:
        # A run's time is when it STARTED. While one is going the results are still the earlier ones: kept under its time
        # they would pass for its own when it ends. Kept under the time from before they were read, they are stale once
        # a newer run is on record.
        source_run_at, going = run_before
        if going:
            return
        registry.write_board_summary(entity_type, slug, board_id, {**board, WORDS_FROM: _readers_version()},
                                     source_run_at=source_run_at)
    except Exception:
        log.warning(
            "board_summary persist failed for %s/%s/%s", entity_type, slug, board_id, exc_info=True,
        )


def _refresh_board_summaries_after_run(registry, entity_type: str, slug: str, analysis_id: str) -> None:
    """Recompute-and-persist the board_summary row(s) this analysis_id's run
    just made stale, right at run completion — the writer half of the
    read-cost fix (registry.write_board_summary's docstring has the full
    design). Called from `execute_and_record_analysis`/`execute_and_record_
    database_analysis` after a successful run.

    Deliberately reuses `build_survey_results(..., board_id=...)` itself
    rather than a second, parallel "compute a board summary" implementation
    — that function already persists whatever it computes whenever
    `board_id` is given (see its own docstring), so this is "ask for this
    board's fresh answer, once, right now, while the reads that just wrote
    it are warm" rather than a new write path that could drift out of sync
    with what a read actually returns.

    Never raises — see `_persist_board_summary`'s own docstring for why a
    summary that fails to refresh is never worse than one that was never
    written; this wraps the whole thing in the same spirit for the
    dashboard-lookup step, which `_persist_board_summary` alone doesn't
    cover (e.g. `SURVEY_RESULT_DASHBOARDS` import failing).
    """
    try:
        if entity_type == "repo":
            from resource_explorer.surveyors.repo_survey_definition_adapter import SURVEY_RESULT_DASHBOARDS

            board_ids = [d.id for d in SURVEY_RESULT_DASHBOARDS.values() if analysis_id in d.analysis_ids]
        else:
            board_ids = [analysis_id]
        for board_id in board_ids:
            build_survey_results(registry, entity_type, slug, stage="", include_empty=True, board_id=board_id)
    except Exception:
        log.warning(
            "board_summary refresh failed for %s/%s/%s", entity_type, slug, analysis_id, exc_info=True,
        )


def _read_analyses(registry, slug: str, analysis_ids: list[str], results_map: dict, headline_map: dict) -> list[dict]:
    """[{analysis_id, results, headline}] for a dashboard's analysis_ids —
    same fail-soft shape as the original repo-only loop: a reader that
    raises degrades to None rather than breaking the whole dashboard."""
    analyses = []
    for analysis_id in analysis_ids:
        entry = results_map.get(analysis_id)
        results = None
        if entry:
            results_reader, _ = entry
            try:
                results = results_reader(registry, slug)
            except Exception:
                results = None
        headline_reader = headline_map.get(analysis_id)
        headline = None
        if headline_reader:
            try:
                headline = headline_reader(registry, slug)
            except Exception:
                headline = None
        analyses.append({"analysis_id": analysis_id, "results": results, "headline": headline})
    return analyses


def _results_have_data(results) -> bool:
    """The exact same "truthy but not shaped-empty" test the original
    repo-only `_survey_results_sync` used (`workflows.scouting.
    results_have_data` — see that function's docstring for the full
    reasoning on why plain truthiness over-counts)."""
    from resource_explorer.workflows.scouting import results_have_data
    return results_have_data(results)
