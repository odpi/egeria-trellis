"""
Survey Definition adapter for filesystems.

Registers a ResourceTypeAdapter (entity_type="filesystem") with
resource_explorer.surveyors.survey_definition_executor, wiring the
"filesystem_inventory" re_analysis_step to the existing LocalFileSystemSurveyor,
and publishing results via EgeriaFileSystemSurveyor.publish_step_annotations (the
narrow publish path — does not auto-catalog the filesystem root or its files).

A step tagged executes_at="egeria" is handled separately, via
other_engine_handlers (added 2026-08-24, closing survey_definition_executor.py's
Egeria-trigger stub for this resource type — see EgeriaFileSystemSurveyor.
trigger_survey_by_guid's own docstring for the live-confirmed process/target
names and the one real caveat: not yet exercised end-to-end, since this
environment has no cataloged filesystem to test against). As of the async
result-retrieval build, this now also waits for the triggered engine action
to reach a terminal status and reads back its real result — see
egeria_async_survey_result.py, shared with the database adapter's identical
function above it, and
EGERIA-ASYNC-RESULT-RETRIEVAL-IMPLEMENTED.md.

A step tagged executes_at="egeria-adaptive" is a third, separate
other_engine_handlers entry: the folded-in run_hybrid_filesystem_survey
strategy (always local-scan-first, then best-effort publish) — see
`_run_egeria_adaptive` below and docs/design-notes/
EXECUTION-MODES-HYBRID-CLARIFICATION.md.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from resource_explorer.byte_format import format_bytes
from resource_explorer.surveyors.survey_definition_executor import (
    PUBLISH_NOT_CHOSEN,
    PUBLISHED,
    ResourceTypeAdapter,
    register_adapter,
)

log = logging.getLogger(__name__)


class FolderSurveyNotRunHere(RuntimeError):
    """The folder-survey step was asked where Resource Explorer's walk does not lead; the words say why."""


class EgeriaDoesTheFolderSurvey(FolderSurveyNotRunHere):
    """Egeria's own Folder Survey leads on this file system: the listing is Egeria's step, not one that failed here."""


#: A survey's step entry and its one-line summary when the listing is Egeria's step.
EGERIA_DOES_THIS_WORDS = ("Egeria does this step: its Folder Survey lists this file system. "
                          "Run it from the file system's folder survey card")
EGERIA_DOES_THIS_SHORT = "done by Egeria"


def _inventory_step(fs_entity, registry, **kwargs) -> dict:
    """The survey's inventory step. Where Egeria's Folder Survey leads there is nothing for Resource Explorer to do: the
    step is declined with a sentence saying so and the survey goes on, with no error. Any other refusal is an error."""
    try:
        return _run_filesystem_inventory(fs_entity, registry, **kwargs)
    except EgeriaDoesTheFolderSurvey:
        return {"skipped_by_design": EGERIA_DOES_THIS_WORDS, "skipped_word": EGERIA_DOES_THIS_SHORT}


def _run_filesystem_inventory(fs_entity, registry, fork=None, content_work=None, **_) -> dict:
    """The file system's folder survey, led by whoever can read the path (Files step 2).

    The stored reachability state decides who leads (the probe launches nothing in Egeria):

    * Egeria is expected to read (or has been shown to read) the canonical mount: Egeria's Folder Survey leads, run
      from the survey card. This step measures NOTHING Egeria lists as its own, and REFUSES
      (`EgeriaDoesTheFolderSurvey`), exactly as the folder-survey route does; it never succeeds empty. In a survey,
      `_inventory_step` turns that refusal into "Egeria does this step", which is not an error.
    * Resource Explorer leads (only it can read the path, Egeria's mounts are unknown, or Egeria failed to read it): the walk runs here, names sizes and times
      only (no file is opened), and PERSISTS the result. Whether it may be PUBLISHED as "Egeria could not reach the
      path" is decided at publish, from the stored probe row (`_publish`).

    Persisting here rather than only as a side effect of a successful Egeria publish. Previously this returned the
    inventory and stored nothing: the only `add_filesystem_survey` call on this path lived inside
    `_publish_step_annotations`, which raises when the filesystem has no Egeria asset yet, and
    `SurveyDefinitionExecutor` catches that into `errors`. A freshly-walked inventory was then discarded, with
    `last_surveyed_at` never touched. The local route (`web/routes/filesystems.py`) has always persisted unconditionally
    before any Egeria involvement; a survey is evidence about the resource whether or not Egeria ever hears about it.

    Best-effort on the write: a persistence failure must not discard the inventory from the step output too, so it is
    reported and the data still flows to the caller.
    """
    from resource_explorer import file_reach
    from resource_explorer.surveyors.filesystem.local_filesystem_surveyor import LocalFileSystemSurveyor

    if fork is None:
        # The stored state (the mounted-prefix check runs only if there is no row): this step launches nothing in Egeria.
        try:
            fork = file_reach.ensure_checked(fs_entity.slug, registry)
        except Exception:  # noqa: BLE001
            log.warning("%s: the reachability state could not be read", fs_entity.slug, exc_info=True)
            fork = file_reach.ForkState()
    if fork.surveyor != file_reach.SURVEYOR_RE:
        # Same refusal as the folder-survey route, never an empty success: this step is Resource Explorer's walk, and
        # it says why it did not run.
        if fork.state in (file_reach.EGERIA, file_reach.EXPECTED):
            raise EgeriaDoesTheFolderSurvey(
                f"{fork.sentence} · Egeria's Folder Survey leads; run it from the file system's folder survey card. "
                "Resource Explorer measures none of what that survey lists here")
        raise FolderSurveyNotRunHere(file_reach.refusal_words(fork, for_egeria_lead=False))

    from resource_explorer.surveyors.filesystem import walk_extensions as we

    from resource_explorer import reach_mechanisms

    reader = None
    if reach_mechanisms.is_remote(fs_entity):
        # Outcome 3: the same walk through the file system's reach mechanism (S3: list by prefix, no byte read but the
        # narrative files' capped reads). A refusal of the root is the step's error, in the source's redacted words.
        from resource_explorer.surveyors.filesystem.remote_filesystem_surveyor import RemoteFileSystemSurveyor

        try:
            remote = RemoteFileSystemSurveyor(fs_entity, registry, reach_mechanisms.mechanism_for(fs_entity))
            survey_data = remote.run(walk_extensions=True, content_work=content_work)
        except reach_mechanisms.ReachError as exc:
            raise FolderSurveyNotRunHere(f"{fork.sentence} · the walk could not list the root · {exc}") from None
        reader = remote.reader
    else:
        surveyor = LocalFileSystemSurveyor(fs_entity, registry)
        survey_data = surveyor.run(profile_contents=False, walk_extensions=True, content_work=content_work)
    # Files build step 1: the per-file rows are kept for THIS run, the narrative files are read, and the walk_extensions
    # block (counts only for the publish) is added to the result. Before the blob is stored: rows never ride in it.
    we.attach_extensions(fs_entity, registry, survey_data, led_by=we.LED_BY_RE, reader=reader)
    # Who led and what the probe proved, kept WITH the result, so the report's sentence comes from stored proof.
    from resource_explorer import reach_provenance

    survey_data["surveyed_by"] = {"surveyor": file_reach.SURVEYOR_RE, "reach": fork.as_dict()}
    if (headline := reach_provenance.headline(fs_entity)):
        # What the record said when this walk ran (a copy or a mount says so). Absent when nothing is recorded.
        survey_data["surveyed_by"]["reach_headline"] = headline

    persisted, persist_error = False, ""
    try:
        registry.add_filesystem_survey(
            fs_slug=fs_entity.slug,
            surveyed_at=survey_data.get("surveyed_at", ""),
            survey_data=survey_data,
            egeria_report_guid="",
            source="survey-definition",
        )
        persisted = True
    except Exception as exc:  # noqa: BLE001
        persist_error = f"{type(exc).__name__}: {exc}"
        log.exception("%s: could not persist filesystem inventory", fs_entity.slug)

    return {"survey_data": survey_data, "led_by": fork.state, "persisted": persisted,
            **({"persist_error": persist_error} if persist_error else {})}


def _run_words(view, registry, slug: str) -> str:
    """The stored run in words, from the same view the Run route answers with; best effort, never fails the step."""
    try:
        return str(((view(registry, slug) or {}).get("run") or {}).get("words") or "")
    except Exception:  # noqa: BLE001 -- the words are a convenience; the press already did its work
        log.warning("%s: the run's words could not be read", slug, exc_info=True)
        return ""


class FileProfilesNotRead(RuntimeError):
    """The profile run could not read the files it was asked to; the words say which and why."""


def _who_started_the_run():
    """The identity Egeria's half of a survey's file profile runs as: the person who pressed the survey (their held
    session), else whoever the run already acts as (the signed-in person, or the job for a scheduled run). A pressed run
    whose session has ended is refused, never carried on as the service account."""
    from resource_explorer import presser_hold
    from resource_explorer.egeria_clients import CallerTokenExpired, current_principal

    try:
        with presser_hold.publishing_as_presser():
            return current_principal()
    except presser_hold.PresserSignInExpired:
        raise CallerTokenExpired() from None


def _run_file_profiles(fs_entity, registry, **_) -> dict:
    """Profile the newest walk's data files: the same press as the file-profiles Run route (no second implementation),
    as the person or job that started the survey.

    The files Egeria profiles are waited for and read back (`finish_egeria_half`).

    The press's own refusals (NothingToProfile, AlreadyRunning, ClaimLost, EarlierProfileKept) propagate; the executor
    records their words as this step's error, never an empty success. A run that was stored but could not read its files
    is an error too (`FileProfilesNotRead`). `words` is what the run found, in the route's own words."""
    from resource_explorer.surveyors.filesystem import file_profiles as fp

    def port():
        return fp.make_port(identity=_who_started_the_run())

    summary = fp.run_file_profiles(fs_entity, registry, port_factory=port)
    # The steps after this one read the profiled columns, so the step ends when Egeria has answered.
    unanswered = fp.finish_egeria_half(fs_entity, registry, summary, port)
    words = " · ".join(w for w in (_run_words(fp.profiles_view, registry, fs_entity.slug), unanswered) if w)
    if summary.get("could_not_read"):
        raise FileProfilesNotRead(" · ".join(w for w in (str(summary["could_not_read"]), words) if w))
    return {"step": "file_profiles", **summary, "words": words}


def _run_narrative_docs(fs_entity, registry, **_) -> dict:
    """Read the newest walk's narrative files into the search index: the same press as the narrative-docs Run route."""
    from resource_explorer.surveyors.filesystem import narrative_docs

    summary = narrative_docs.run_narrative_docs(fs_entity, registry)
    return {"step": "narrative_docs", **summary, "words": _run_words(narrative_docs.view, registry, fs_entity.slug)}


def _run_file_data_class_match(fs_entity, registry, **_) -> dict:
    """Match the newest profile run's columns against Egeria's data classes: the same press as the class-match Run route."""
    from resource_explorer.surveyors.filesystem import file_class_match

    summary = file_class_match.run_file_class_match(fs_entity, registry)
    return {"step": "file_data_class_match", **summary,
            "words": _run_words(file_class_match.view, registry, fs_entity.slug)}


def _run_glossary_term_suggestions(fs_entity, registry, **_) -> dict:
    """Suggest glossary terms for the profiled columns: the same press as the glossary-terms Run route."""
    from resource_explorer import glossary_terms

    return {"step": glossary_terms.STEP_KEY, **glossary_terms.run("filesystem", fs_entity, registry)}


def _get_filesystem_entity(registry, slug: str):
    return registry.get_filesystem(slug)


def _trigger_egeria_native_survey(fs_entity, registry, step, **_) -> dict:
    """Trigger Egeria's own native FileDirectory survey for a step tagged
    executes_at="egeria", then wait for it to reach a terminal status and read
    back its real result. Requires the filesystem to already be cataloged in
    Egeria (has a stored asset guid) — this does not catalog it as a side
    effect (mirrors database/survey_definition_adapter.py's identical
    function, sharing the same poll/resolve/convert helper).

    Raises on timeout (EgeriaEngineActionTimeoutError) or on an unresolvable
    report attribution (SurveyReportAttributionError) — both propagate to the
    executor's own per-step except clause, which reports them as a specific
    error rather than a silent "triggered" success.
    """
    from resource_explorer.surveyors.egeria_async_survey_result import (
        poll_trigger_and_retrieve_annotations,
    )
    from resource_explorer.surveyors.filesystem.egeria_filesystem_surveyor import EgeriaFileSystemSurveyor

    fs_guid = fs_entity.egeria_asset_guid
    if not fs_guid:
        raise RuntimeError(
            f"Filesystem '{fs_entity.slug}' has no stored Egeria asset guid — "
            "cannot trigger Egeria's native survey for an unpublished filesystem."
        )
    from resource_explorer.lab_mode import refuse_if_lab

    # trigger_survey_by_guid takes only a GUID, so the lab flag (lab_mode) is checked here, at its one caller.
    refuse_if_lab(fs_entity, "Egeria survey")
    surveyor = EgeriaFileSystemSurveyor()
    triggered_at = datetime.now(timezone.utc)
    engine_action_guid = surveyor.trigger_survey_by_guid(fs_guid)
    log.info(
        "Triggered Egeria native survey for filesystem %r: engine_action_guid=%s",
        fs_entity.slug, engine_action_guid,
    )
    result = poll_trigger_and_retrieve_annotations(
        surveyor=surveyor,
        engine_action_guid=engine_action_guid,
        resource_guid=fs_guid,
        triggered_at=triggered_at,
        analysis_step=step.re_analysis_step,
    )
    return {"status": "ok", **result}


#: The words a run's outcome carries about Egeria (Brief I round 5): a run that did not publish
#: must never read like one whose publish failed. `PUBLISH_NOT_CHOSEN` and `PUBLISHED` now live in
#: survey_definition_executor (imported above, still importable from here), so the database run's
#: publish word is the same vocabulary.


def _run_egeria_adaptive(
    fs_entity, registry, step, force_egeria_publish: "bool | None" = None,
    egeria_url: str | None = None, egeria_server: str | None = None,
    **_,
) -> dict:
    """Strategy selector for a step tagged executes_at="egeria-adaptive".

    Folds in `run_hybrid_filesystem_survey`
    (surveyors/filesystem/hybrid_filesystem_surveyor.py) — the default
    web/CLI filesystem-survey path before this build — as a legal
    `executes_at` value, per docs/design-notes/
    EXECUTION-MODES-HYBRID-CLARIFICATION.md.

    The filesystem hybrid path is simpler than the database one: there is no
    cache-or-run (EgeriaFileSystemSurveyor has no `get_latest_survey`
    equivalent yet), so this always runs the local scan first — CLAUDE.md
    rule 15's "local scan immediately, Egeria's result is async" constraint
    is trivially satisfied here, since the local scan IS the synchronous
    result and Egeria's cataloging/publish is the side channel — then
    attempts to publish it into Egeria when credentials are configured (or
    `force_egeria_publish` is set). A publish failure is non-fatal: the
    local survey is still the real result, with the failure recorded on the
    entity's status rather than losing the survey (see
    `run_hybrid_filesystem_survey`'s own docstring).

    `source` follows the same three-way vocabulary as the database handler,
    minus "egeria" (there being no cache-or-run to ever produce a plain
    reused-from-Egeria result here): "egeria-custom" (local scan published to
    Egeria successfully), "custom" (local-only — either no Egeria
    credentials were configured, or a publish was attempted and failed), or
    "error" (the local scan itself raised).

    Delegates to `run_hybrid_filesystem_survey` rather than reimplementing
    its logic — `tests/test_execution_modes_path_c_hybrid.py` characterizes
    that function's behavior directly (call ordering, non-fatal publish
    failure, local-only-when-no-credentials), and this handler's job is to
    make it reachable via `executes_at` routing and label its `source`, not
    to duplicate the logic a second time. Not deleted here; see
    docs/Backlog.md for the fast-follow once nothing but this handler and
    its own tests reference it directly.
    """
    from resource_explorer.surveyors.filesystem.hybrid_filesystem_surveyor import (
        run_hybrid_filesystem_survey,
    )

    # Who chose to publish (Brief I round 5). A person's route, Classic or the CLI passes True or
    # False explicitly. A Survey Definition run passes nothing: its step targeting Egeria
    # (`egeria-adaptive`) IS the choice, so a scheduled or queued definition publishes as before
    # whenever the file system names which Egeria (URL and view server).
    if force_egeria_publish is None:
        force_egeria_publish = bool((egeria_url or fs_entity.egeria_url) and (egeria_server or fs_entity.egeria_server))
        from resource_explorer.lab_mode import is_lab

        if force_egeria_publish and is_lab(fs_entity, registry):
            # A definition run chose nothing itself: on a lab file system its step publishes nothing (lab_mode). A caller
            # that passed True explicitly is refused by run_hybrid_filesystem_survey instead.
            force_egeria_publish = False
    try:
        survey_data = run_hybrid_filesystem_survey(
            fs_entity.slug, registry=registry, force_egeria_publish=force_egeria_publish,
            egeria_url=egeria_url, egeria_server=egeria_server,
        )
    except Exception as exc:
        log.error("egeria-adaptive: filesystem survey failed for %s: %s", fs_entity.slug, exc)
        return {
            "source": "error",
            "status": "error",
            "filesystem_slug": fs_entity.slug,
            "surveyed_at": datetime.now(timezone.utc).isoformat(),
            "errors": [f"Filesystem survey failed: {exc}"],
        }

    egeria_publish = survey_data.pop("egeria_publish", None)
    publish_error = survey_data.pop("egeria_publish_error", "")
    # A pressed run whose presser's session is gone: nothing was written, and the step says the run-level words
    # (`presser_hold.SIGN_IN_EXPIRED_WORDS`), never "publish failed".
    publish_refused = survey_data.pop("egeria_publish_refused", "")
    source = "egeria-custom" if egeria_publish is not None else "custom"

    outcome = {"source": source, "status": "ok", **survey_data,
               "publish_state": (PUBLISHED if egeria_publish is not None
                                 else publish_refused if publish_refused
                                 else f"publish failed · {publish_error}" if publish_error
                                 else PUBLISH_NOT_CHOSEN)}
    # Kept out of any top-level key `_publish` below recognizes (it looks
    # for "survey_data", which this handler's local-scan fields are not, so
    # they're actually safe at the top level as-is) — nested under "result"
    # anyway, for the same reason the database handler relocates
    # "schema_info"/"statistics": the Egeria publish outcome, when this
    # handler already published it itself, must never look like fresh input
    # for a second, generic publish pass to pick up.
    if egeria_publish is not None:
        outcome["result"] = {"egeria_publish": egeria_publish}
    return outcome


def _publish(entity, step_outputs: list, surveyed_at: str, registry) -> str:
    """Publish Resource Explorer's walk under Egeria's own folder-survey annotation types, in RE's own SurveyReport.

    Only when the stored probe row proves Egeria could not reach the path: the report says "surveyed by Resource
    Explorer · Egeria could not reach the path", and that must be true. A walk with no such proof is kept locally and
    NOT published (the reason is the probe's own words). An Egeria-led run has nothing of RE's to publish."""
    from resource_explorer import file_reach
    from resource_explorer.surveyors.filesystem.egeria_filesystem_surveyor import EgeriaFileSystemSurveyor
    from resource_explorer.surveyors.survey_definition_executor import NothingToPublish

    survey_data: dict = {}
    for output in step_outputs:
        survey_data = output.get("survey_data") or survey_data
    if not survey_data:
        raise NothingToPublish("Egeria's Folder Survey leads · there is no Resource Explorer walk to publish")

    from resource_explorer.lab_mode import LabNoEgeria, is_lab

    if is_lab(entity, registry):
        raise NothingToPublish(str(LabNoEgeria("survey annotations")))
    fork = file_reach.fork_for(registry, entity)
    refusal = file_reach.refusal_words(fork, for_egeria_lead=False)
    if refusal:
        raise NothingToPublish(f"not published · {refusal}")

    surveyor = EgeriaFileSystemSurveyor()
    result = surveyor.publish_step_annotations(entity, survey_data, registry)
    return result.get("report_guid", "")


_ADAPTER = ResourceTypeAdapter(
    entity_type="filesystem",
    # Confirmed live against Egeria's real Technology Type catalog (2026-07-13,
    # EgeriaTechTypeCatalog.get_tech_type_detail): the correct display name is
    # "File System Directory" (deployedImplementationType-(File System
    # Directory)); "File Folder" is only the underlying open-metadata type name
    # (FileFolder), not a Technology Type. The previous "File Folder" guess
    # meant a Survey Definition authored with the real name would never match
    # RE's candidate lookup.
    technology_type="File System Directory",
    re_analysis_steps={
        "filesystem_inventory": _inventory_step,
        "file_profiles": _run_file_profiles,
        "narrative_docs": _run_narrative_docs,
        "file_data_class_match": _run_file_data_class_match,
        "glossary_term_suggestions": _run_glossary_term_suggestions,
    },
    get_entity=_get_filesystem_entity,
    publish=_publish,
    re_analysis_step_info={
        "filesystem_inventory": {
            "description": (
                "Walks the filesystem (counts, sizes, hidden/symlink/executable/writable "
                "flags, timestamps, Egeria-reference-data classification), flags "
                "inaccessible/unclassified files, and profiles data file schemas."
            ),
            "annotation_types": [
                "ResourceMeasureAnnotation",
                "ClassificationAnnotation",
                "RequestForActionAnnotation",
                "SchemaAnalysisAnnotation",
            ],
        },
        "file_profiles": {
            "description": (
                "Profiles the columns of the data files the newest walk found (a .csv on an Egeria-led file system goes "
                "to Egeria's CSV Survey Service; every other readable file is profiled here). Writes nothing into the path."
            ),
            "annotation_types": [],
        },
        "narrative_docs": {
            "description": (
                "Reads the narrative files the newest walk found, whole and size-capped, chunks them by section and "
                "replaces this file system's collection in Resource Explorer's search index. Publishes nothing to Egeria."
            ),
            "annotation_types": [],
        },
        "file_data_class_match": {
            "description": (
                "Matches every column of the newest profile run against the data classes Egeria holds, and the file names "
                "against the personal-data words. Every match is a proposal; nothing is published or created in Egeria."
            ),
            "annotation_types": [],
        },
        "glossary_term_suggestions": {
            "description": (
                "Compares the profiled columns' names and matched data classes with the glossary terms Egeria holds. "
                "Every suggestion waits for a person to confirm it in Curate; nothing is published or created in Egeria."
            ),
            "annotation_types": [],
        },
    },
    other_engine_handlers={
        "egeria": _trigger_egeria_native_survey,
        "egeria-adaptive": _run_egeria_adaptive,
    },
    egeria_technology_type_name="File System Directory",
    # Declared lazily (the maps are defined later in this module), same
    # reasoning as database/survey_definition_adapter.py's own comment at its
    # `_ADAPTER` (RULING-DB-QUESTION-CATALOG-CONSISTENCY.md §0): without this,
    # FactLayer and context_compile.py's results-reader fallback could not
    # read a filesystem's own results at all, for the same reason a database
    # question was invisible before that fix. `analysis_source_steps`/
    # `analysis_kinds`/`state_sources` stay undeclared for now, same as
    # database's.
    analysis_results_map=lambda: FILESYSTEM_ANALYSIS_RESULTS_MAP,
    analysis_headline_map=lambda: FILESYSTEM_ANALYSIS_HEADLINE_MAP,
    # The installed library steps' kinds (`survey_step_host.attach` fills it), so the measurements route answers for
    # them instead of "Unknown analysis" (F3, 2026-10-29). `state_sources` and `analysis_source_steps` stay undeclared.
    analysis_kinds=lambda: FILESYSTEM_ANALYSIS_KINDS,
    # W2c D3: what Resource Explorer's own records say (in Egeria, surveyed, chosen), so Questions agrees with the header.
    state_sources=lambda: __import__(
        "resource_explorer.facts", fromlist=["FILESYSTEM_RESOURCE_STATE_SOURCES"]).FILESYSTEM_RESOURCE_STATE_SOURCES,
)

register_adapter(_ADAPTER)


#: analysis_id -> the re_analysis_step key(s) that produce it — the
#: filesystem equivalent of database/survey_definition_adapter's
#: DATABASE_ANALYSIS_RE_STEP_MAP (see that constant's docstring for the full
#: reasoning, and slice 17's fix — SLICE-17-RUNNABILITY-FROM-CATALOG-IMPLEMENTED.md — for the bug a
#: hand-maintained, un-derived
#: copy of a map like this one can develop). Filesystem has exactly one
#: local re_analysis_step and one analysis_catalog.yaml entry today, so this
#: is a 1:1 map rather than a fan-out — kept as its own named constant
#: anyway, matching the per-resource-type convention, so a second filesystem
#: analysis added later has an obvious place to be attributed rather than a
#: special case bolted on. **Known risk, out of slice 17's scope (database-
#: only)**: if filesystem grows a second, zero-fetch-style analysis the way
#: database's `db_derived` did, this map would need the same "derive from
#: the real backing set" treatment rather than a second hand-maintained
#: entry — flagged, not fixed, since nothing here is broken today.
FILESYSTEM_ANALYSIS_STEP_MAP: dict[str, list[str]] = {
    "filesystem_inventory": ["filesystem_inventory"],
    # C1 (2026-11-19): the three built steps that have their own presses and routes. Each names its own step_runs key, so
    # a run credits the question it answers ("answered from the <step> run") instead of leaving it "Not yet run".
    # D1: each is also a runnable step in `re_analysis_steps`, calling the same press its Run route calls, so the executor runs it.
    # A completed Egeria Folder Survey (`egeria-native:*`) credits filesystem_inventory in
    # `registry._step_run_times`, not here: it is a row property (a report read back), not a step key.
    "file_profiles": ["file_profiles"],
    "narrative_docs": ["narrative_docs"],
    "file_data_class_match": ["file_data_class_match"],
    "semantic_suggestions": ["glossary_term_suggestions"],
}


# ── Results reading — the filesystem equivalent of repo_survey_definition_
# adapter.REPO_ANALYSIS_RESULTS_MAP / database's own DATABASE_ANALYSIS_
# RESULTS_MAP (see that constant's docstring for the full reasoning; the
# same "one analysis, one thin wrapper over already-stored rows" shape
# applies here too). filesystem has exactly one analysis, and its detail
# rows (`filesystem_entries`/`filesystem_data_files`) are already
# materialized by every local survey (`result_materializer.
# filesystem_rows_from_survey_data`), so this is a plain summarization —
# no new domain logic, same as database's schema_inventory/row_count_
# snapshot readers.
def _re_walk_inventory(registry, slug: str) -> dict:
    """The inventory as Resource Explorer's own walk measured it (TR-106): the newest stored survey row that is not an
    Egeria publish proof and carries the walk's totals, else {}. An RE-led walk keeps its totals on that row and makes
    no per-entry rows, so reading only those said "not measured" over a file system RE had walked. A total the row does
    not carry stays None ("not measured"), never 0."""
    from resource_explorer.registry import is_re_walk_row

    for row in registry.list_filesystem_surveys(slug):
        if not is_re_walk_row(row):
            continue
        sd = row["survey_data"]
        at = sd.get("surveyed_at") or row.get("surveyed_at") or ""
        files, dirs = sd.get("total_files"), sd.get("total_directories")
        limits = sd.get("walk_limits") or {}
        from resource_explorer.surveyors.filesystem.walk_extensions import folder_pair

        # S8g A follow-up: the folder count says what it includes, in the words Walk measures uses for the same walk.
        pair = folder_pair((sd.get("walk_extensions") or {}).get("folders"), dirs, capped=bool(limits.get("capped")))
        return {"entry_count": files + dirs if files is not None and dirs is not None else None,
                **({"_notes": {"directory_count": pair["note"]}} if pair and pair["note"] else {}),
                "file_count": files, "directory_count": dirs, "data_file_count": sd.get("total_data_files"),
                "total_size_bytes": sd.get("total_size_bytes"), "surveyed_at": at, "_run": {"surveyed_at": at},
                # A walk that stopped at a limit is a lower bound, never the whole tree (the rows say "at least").
                "capped": bool(limits.get("capped")), "capped_words": limits.get("capped_words") or "",
                "detail": {"source": "re_walk"}}
    return {}


def _filesystem_inventory_results(registry, slug: str) -> dict:
    # Where Egeria's Folder Survey leads, it answers and RE reads back (Files brief): RE's own walk rows are never made
    # on that branch, so reading only them said "not measured" over a file system Egeria had walked (F39/F41).
    egeria = _egeria_led_inventory(registry, slug)
    entries = registry.query_detail_rows("filesystem_entries", slug)
    if egeria and entries:
        return egeria
    if not entries:
        # No per-entry rows: the newest of Egeria's survey and RE's own walk (TR-106); neither is "not measured".
        walk = _re_walk_inventory(registry, slug)
        if egeria and walk:
            from resource_explorer.folder_survey_view import _when

            oldest = _when("1970-01-01T00:00:00")
            return egeria if (_when(egeria.get("surveyed_at") or "") or oldest) >= (_when(walk["surveyed_at"]) or oldest) else walk
        return egeria or walk
    # S8g A1: the newest of the per-file rows and RE's own walk answers, as above. The per-file rows (a folder survey's
    # `-and-files` report, result_materializer) list files only, so read alone they said 0 folders over a file system
    # whose newer walk counted thousands.
    walk = _re_walk_inventory(registry, slug)
    if walk:
        from resource_explorer.folder_survey_view import _when

        oldest = _when("1970-01-01T00:00:00")
        rows_at = _when(str(entries[0].get("surveyed_at") or "")) or oldest
        if (_when(walk["surveyed_at"]) or oldest) >= rows_at:
            return walk
    data_files = registry.query_detail_rows("filesystem_data_files", slug)
    files = [e for e in entries if (e.get("entry_type") or "file") == "file"]
    dirs = [e for e in entries if e.get("entry_type") == "directory"]
    # Rows that list no folder did not count folders: not measured, never 0 (find-absence-as-answer).
    dir_count = len(dirs) if dirs else None
    # An unread size (None) is not a size of 0: leaving it out of the sum
    # silently under-counts, so say how many files it left out. With no
    # known size at all the total is absent, not 0 -- same `unmeasured_*_count`
    # wording as database's table counts.
    known_sizes = [e["size_bytes"] for e in files if e.get("size_bytes") is not None]
    total_size = sum(known_sizes) if known_sizes or not files else None
    out = {
        "entry_count": len(entries) if dirs else None,
        "file_count": len(files),
        "directory_count": dir_count,
        "data_file_count": len(data_files),
        "total_size_bytes": total_size,
        "unmeasured_file_count": len(files) - len(known_sizes),
        "hidden_count": sum(1 for e in entries if e.get("is_hidden")),
        "symlink_count": sum(1 for e in entries if e.get("is_symlink")),
    }
    if dir_count is None:
        out["_not_measured"] = {"directory_count": "the per-file rows list files only, and no newer walk counted folders",
                                "entry_count": "the per-file rows list files only, so files and folders were not counted together"}
    return out


def _egeria_leads(registry, slug: str) -> bool:
    """Does the fork, as the stored probe rows prove it, name Egeria's Folder Survey as this file system's surveyor?"""
    from resource_explorer import file_reach

    get = getattr(registry, "get_filesystem", None)   # a registry that holds no file systems has no fork to read
    fs = get(slug) if get else None
    return bool(fs) and file_reach.fork_for(registry, fs).surveyor == file_reach.SURVEYOR_EGERIA


def _egeria_led_inventory(registry, slug: str) -> dict:
    """The inventory as Egeria's Folder Survey measured it, read back, when the fork says Egeria leads and a completed
    folder survey is stored; {} otherwise. The surveyor is named on the result (`surveyed_by`, `report_sentence`) and
    `detail.source` is "egeria", so every surface says who measured it. A count Egeria's report does not carry stays
    None ("not measured"), never 0: Egeria's survey does not single out data files, so `data_file_count` is None."""
    from resource_explorer import file_reach
    from resource_explorer.folder_survey_view import _egeria_candidate, walk_folders
    from resource_explorer.surveyors.filesystem.folder_survey_annotations import read_folder_survey

    if not _egeria_leads(registry, slug):
        return {}
    run = _egeria_candidate(registry, slug)
    if not run or run.get("none"):
        return {}
    read = read_folder_survey(run["annotations"])
    if not read["measured"]:
        return {}
    c = read["counts"]
    files, dirs = c["files"], c["subdirectories"]
    out = {
        "entry_count": files + dirs if files is not None and dirs is not None else None,
        "file_count": files,
        "directory_count": dirs,
        "data_file_count": None,
        "total_size_bytes": c["total_size_bytes"],
        "hidden_count": c["hidden"],
        "symlink_count": c["symlinks"],
        "unclassified_count": c["unclassified"],
        "inaccessible_count": c["inaccessible"],
        "file_types": read["file_types"],
        "extensions": read["extensions"],
        "surveyed_by": file_reach.SURVEYOR_EGERIA,
        "report_sentence": file_reach.EGERIA_REPORT_SENTENCE,
        "surveyed_at": run["at"],
        "_run": {"surveyed_at": run["at"]},
        "_not_measured": {"data_file_count": "Egeria's Folder Survey counts files by type, not data files apart"},
        "detail": {"source": "egeria", "report_guid": run["report_guid"], "surveyor": file_reach.SURVEYOR_EGERIA},
    }
    # The shape (how deep, where the bulk sits) is RE's walk beside Egeria's survey, named as such where it ran.
    ext = walk_folders(registry, slug)
    folders = ext.get("folders") or {}
    if folders:
        out["walk_beside"] = {"surveyed_by": file_reach.SURVEYOR_RE, "surveyed_at": ext.get("surveyed_at", ""),
                              "deepest_folder_depth": folders.get("deepest_folder_depth"),
                              "largest_folders": folders.get("largest_folders") or []}
    return out


def _fmt_size(n: int) -> str:
    """Decimal units, the same words as the survey card's price line (TR-81)."""
    return format_bytes(n)


def _filesystem_inventory_headline(registry, slug: str) -> dict | None:
    """One sentence that names who surveyed: "134 files in 17 folders · 57.3 MB · surveyed by Egeria's Folder Survey".
    RE's own walk says it the same way ("... · the walk of 2026-12-14 15:23"), so its card is never "measured" with no
    result beside it (W2c A4). A count not measured is not said."""
    value = _filesystem_inventory_results(registry, slug)
    if not value or value.get("file_count") is None:
        return None
    least = "at least " if value.get("capped") else ""
    bits = []
    if value["file_count"] is not None:
        n = value["file_count"]
        folders = value["directory_count"]
        bits.append(f"{least}{n:,} file{'' if n == 1 else 's'}"
                    + (f" in {folders:,} folder{'' if folders == 1 else 's'}" if folders is not None else ""))
    if value["total_size_bytes"] is not None:
        bits.append(_fmt_size(value["total_size_bytes"]))
    at = str(value.get("surveyed_at") or "")[:16].replace("T", " ")
    if value.get("report_sentence") or at:
        bits.append(value.get("report_sentence") or f"the walk of {at}")
    head = {"label": " · ".join(bits), "status": "measured"}
    data = _data_files_words(registry, slug, value)
    if data:
        head["by_question"] = {_DATA_FILES_QUESTION: data}
    return head


#: "Does this filesystem contain recognizable tabular or structured data files, and what do their schemas look like?"
_DATA_FILES_QUESTION = "Q-0095"


def _data_files_words(registry, slug: str, inventory: dict) -> str:
    """How many data files there are, and how many have been profiled: "323 data files · 103 profiled, with 1,780
    columns". "" when no count of data files is held (Egeria's survey does not count them apart) and none is profiled."""
    prof = _file_profiles_results(registry, slug)
    n = inventory.get("data_file_count")
    n = prof.get("files") if n is None else n
    if n is None:
        return ""
    if not n:
        return "no data files found"
    least = "at least " if inventory.get("capped") else ""
    said = f"{least}{n:,} data file{'' if n == 1 else 's'}"
    if "profiled" not in prof:
        return f"{said} · none profiled yet, so their columns are not known"
    cols = len(registry.list_filesystem_file_columns(slug, prof["run_at"]))
    return f"{said} · {prof['profiled']:,} profiled" + (f", with {cols:,} column{'' if cols == 1 else 's'}" if cols else "")


# ── C1 (2026-11-19): the questions answer from the runs that answer them ─────────────────────────────────────────────
# Four more readers over rows the steps already stored. Each answer is the step's own run words (no new prose) and a
# step that never ran stays "Not yet run" through the facts layer's run gate: a reader returns {} only when the step has
# no stored run to read, and the gate (a step_runs row) decides never-run. A run row with nothing readable behind it is
# "not established", never "ran and found nothing".
def _not_established(registry, slug: str, step_key: str) -> dict:
    """What a reader returns when the step has no readable run. {} when the step never ran at all (the callers that read
    a result without the run gate, `question_has_data`, must see "nothing", never a status dict that reads as data); a
    "not established" status when a run row exists with nothing readable behind it, so it is never "ran and found nothing"."""
    from resource_explorer.surveyors.result_status import NOT_ESTABLISHED

    if not registry.query_step_runs(slug=slug, step_key=step_key, entity_type="filesystem", limit=1):
        return {}
    return {"_status": {"state": NOT_ESTABLISHED}}


def _date(stamp) -> str:
    return str(stamp or "")[:10]


def _file_profiles_results(registry, slug: str) -> dict:
    from resource_explorer.surveyors.filesystem.file_profiles import profiles_view

    run = (profiles_view(registry, slug) or {}).get("run")
    if not run:
        return _not_established(registry, slug, "file_profiles")
    c = run["counts"]
    return {"run_at": run["run_id"], "words": run["words"], "files": c["files"], "profiled": c["profiled"],
            "by_egeria": c["by_egeria"], "by_re": c["by_re"], "sampled": c["sampled"], "not_read": c["not_read"],
            "not_read_formats": c["not_read_formats"], "not_permitted": c["not_permitted"]}


def _file_profiles_headline(registry, slug: str) -> dict | None:
    value = _file_profiles_results(registry, slug)
    return {"label": value["words"], "status": "measured"} if value.get("words") else None


def _narrative_docs_results(registry, slug: str) -> dict:
    from resource_explorer.surveyors.filesystem import narrative_docs

    run = (narrative_docs.view(registry, slug) or {}).get("run")
    if not run:
        # S8g A3: a walk that found no narrative file leaves nothing to read: not applicable, in the step's own words
        # ("nothing to read · the walk of <date> found no narrative file"), never "not run".
        p = narrative_docs.price(registry, slug)
        if p.get("priced") and p.get("files") == 0:
            return {"_status": {"state": "not_applicable", "words": p["words"]}}
        return _not_established(registry, slug, "narrative_docs")
    o = run.get("outcomes") or {}
    return {"run_at": run.get("ran_at", ""), "words": run["words"], "stated": run["stated"],
            "stale": bool(run.get("stale")), "files_read": o.get(narrative_docs.READ, 0),
            "sections": run.get("sections", 0), "passages": run.get("stored", 0)}


def _narrative_docs_headline(registry, slug: str) -> dict | None:
    value = _narrative_docs_results(registry, slug)
    if not value.get("words"):
        return None
    from resource_explorer.surveyors.filesystem import narrative_docs

    label = f"{value['words']} · {value['stated']}"
    if value["stale"]:
        label += f" · {narrative_docs.STALE_WORDS}"
    return {"label": label, "status": "measured"}


def _file_data_class_match_results(registry, slug: str) -> dict:
    from resource_explorer.surveyors.filesystem import file_class_match

    run = (file_class_match.view(registry, slug) or {}).get("run")
    if not run:
        return _not_established(registry, slug, "file_data_class_match")
    # S8g A2: `matching` is the columns that match a data class, the count the run's own words give
    # (file_class_match.run_words). `established` also counts no_match and unmatched_patterned (findings, not matches),
    # so publishing it said "471 columns matching" over a run whose own words said 0. With Egeria's data classes
    # unread, nothing was matched against: not measured, never 0.
    read = (run.get("catalog") or {}).get("available", True)
    out = {"run_at": run.get("ran_at", ""), "words": run["words"], "stale": bool(run.get("stale")),
           "columns": run.get("columns", 0), "files": run.get("files", 0), "established": run.get("established", 0),
           "matching": file_class_match.matching(run.get("verdicts")) if read else None,
           "privacy_relevant": run.get("privacy_relevant", 0), "proposals": run.get("proposals", 0),
           "data_classes": (run.get("catalog") or {}).get("data_class_count", 0)}
    if read:
        out["matching_of"] = f"{out['matching'] or 0:,} of {out['columns']:,} columns match a data class"
    if not read:
        out["_not_measured"] = {"matching": (run.get("catalog") or {}).get("unavailable_reason")
                                or "Egeria's data classes could not be read"}
    return out


def _file_data_class_match_headline(registry, slug: str) -> dict | None:
    value = _file_data_class_match_results(registry, slug)
    if not value.get("words"):
        return None
    from resource_explorer.surveyors.filesystem import file_class_match

    label = value["words"]
    if value["stale"]:
        label += f" · {file_class_match.STALE_WORDS}"
    return {"label": label, "status": "measured"}


def _glossary_terms_results(registry, slug: str) -> dict:
    from resource_explorer import glossary_terms

    return glossary_terms.results(registry, "filesystem", slug)


def _glossary_terms_headline(registry, slug: str) -> dict | None:
    from resource_explorer import glossary_terms

    return glossary_terms.headline(registry, "filesystem", slug)


def _reach_fork(registry, slug: str):
    """The fork state the newest stored probe row proves (never a probe), or None when nothing was ever probed."""
    from resource_explorer import file_reach

    get = getattr(registry, "get_filesystem", None)
    fs = get(slug) if get else None
    row = registry.get_latest_reachability(slug) if fs is not None else None
    return file_reach.fork_from_row(fs, row) if row else None


def _resource_reachability_results(registry, slug: str) -> dict:
    fork = _reach_fork(registry, slug)
    if fork is None:
        return {}
    return {"state": fork.state, "sentence": fork.sentence or fork.why, "checked_at": fork.checked_at,
            "surveyor": fork.surveyor}


def _resource_reachability_headline(registry, slug: str) -> dict | None:
    value = _resource_reachability_results(registry, slug)
    return {"label": value["sentence"], "status": "measured"} if value.get("sentence") else None


def _has_reach_row(registry, slug: str) -> bool:
    """A stored probe row is the whole run record of reach, so with one it reads live and without one it is "Not yet run"."""
    return _reach_fork(registry, slug) is not None


def _narrative_heads_results(registry, slug: str) -> dict:
    """The newest walk that READ narrative heads (T71-3a): how many files, in how many folders. {} when no walk has: the
    default walk reads none, and a later walk that read none does not stand for one that did."""
    from resource_explorer.surveyors.filesystem import narrative_docs

    found = narrative_docs.newest_narratives(registry, slug)
    if found is None:
        return {}
    run, entries = found
    files = len(narrative_docs._files(entries))
    out = {"run_at": run, "files_read": files,
           "folders_with_narrative": len({str(e.get("folder") or "") for e in entries if e.get("file")})}
    # W2b F-9: a walk that read heads and found no narrative file is an answer, "nothing found", never a green "0 read".
    return {**out, "state": "nothing_found", "_status": {"state": "nothing_found"}} if not files else out


def _narrative_heads_headline(registry, slug: str) -> dict | None:
    value = _narrative_heads_results(registry, slug)
    if not value:
        return None
    n, folders = value["files_read"], value["folders_with_narrative"]
    if not n:
        return {"label": f"the walk of {str(value['run_at'])[:10]} found no narrative files", "status": "nothing_found"}
    return {"label": (f"{n:,} narrative file head{'' if n == 1 else 's'} read in {folders:,} "
                      f"folder{'' if folders == 1 else 's'} · the walk of {str(value['run_at'])[:10]}"),
            "status": "measured"}


def _nothing_to_read(registry, slug: str) -> bool:
    """S8g A3: the newest walk found no narrative file, so the full read has nothing to read and never runs: the fact layer
    reads live there, before its run gate, and gets "not applicable" in the step's own words instead of "Not run"."""
    from resource_explorer.surveyors.filesystem import narrative_docs

    p = narrative_docs.price(registry, slug)
    return bool(p.get("priced")) and p.get("files") == 0


def _has_narrative_heads(registry, slug: str) -> bool:
    return bool(_narrative_heads_results(registry, slug))


def _is_priced(price: dict) -> bool:
    return bool(price.get("priced") if "priced" in price else price.get("walk"))


def _survey_price_parts(registry, slug: str) -> list[tuple[str, dict]]:
    """[(step label, its price line)] for the steps that price their press: the walk, the profiles, the narratives and the
    class match. Each from its own `price()`; read-only (a stored walk or run, never a probe)."""
    from resource_explorer.surveyors.filesystem import file_class_match, file_profiles, narrative_docs, walk_derived

    leads = _egeria_leads(registry, slug)
    return [("walk", walk_derived.price(registry, slug, egeria_leads=leads)),
            ("data-file profiles", file_profiles.price(registry, slug)),
            ("narratives", narrative_docs.price(registry, slug)),
            ("class match", file_class_match.price(registry, slug))]


def _survey_price_results(registry, slug: str) -> dict:
    parts = _survey_price_parts(registry, slug)
    priced = [(n, p["words"]) for n, p in parts if _is_priced(p) and p.get("words")]
    if not priced:
        return {}
    out = {"priced_steps": [n for n, _ in priced], "not_priced_steps": [n for n, p in parts if not _is_priced(p)],
           "lines": {n: w for n, w in priced}, **_survey_times(registry, slug)}
    # The question asks what it would cost: with a step's time not held, this is part of the answer, and says which.
    return out if out["timed_steps"] and not out["not_timed_steps"] else {**out, "_status": {"state": "partial"}}


def _survey_times(registry, slug: str) -> dict:
    """What every stage survey's steps took when they last ran here: {seconds, timed_steps, not_timed_steps}. Only this
    file system's own runs; an estimate from others is not a time RE holds for it."""
    from resource_explorer import filesystem_stage_surveys as fss

    lead = fss.EGERIA_LEADS if _egeria_leads(registry, slug) else fss.RE_LEADS
    seconds, timed, not_timed, seen = 0.0, [], [], set()
    for stage in fss.STAGES:
        for step in fss.steps_for(stage, lead):
            if (key := fss.history_key(step)) in seen:
                continue          # one run, listed on two stages
            seen.add(key)
            took = fss.own_seconds(registry, slug, step)
            (not_timed if took is None else timed).append(step.short or step.label)
            seconds += took or 0.0
    return {"seconds": round(seconds, 1) if timed else None, "timed_steps": timed, "not_timed_steps": not_timed}


def _survey_price_headline(registry, slug: str) -> dict | None:
    value = _survey_price_results(registry, slug)
    if not value:
        return None
    from resource_explorer.filesystem_stage_surveys import _minutes_words

    timed, not_timed = value["timed_steps"], value["not_timed_steps"]
    time = "no step has been timed here yet"
    if timed:
        time = f"{_minutes_words(value['seconds'])} for the {len(timed)} step{'' if len(timed) == 1 else 's'} timed here"
        if not_timed:
            time += f"; not timed yet: {', '.join(not_timed)}"
    label = f"{time}. " + "; ".join(f"{n}: {w}" for n, w in value["lines"].items())
    if value["not_priced_steps"]:
        label += f"; not priced: {', '.join(value['not_priced_steps'])}"
    return {"label": label, "status": (value.get("_status") or {}).get("state") or "measured"}


def _has_survey_price(registry, slug: str) -> bool:
    return bool(_survey_price_results(registry, slug))


FILESYSTEM_ANALYSIS_RESULTS_MAP: dict[str, tuple] = {
    "filesystem_inventory": (_filesystem_inventory_results, None),
    "file_profiles": (_file_profiles_results, None),
    "narrative_docs": (_narrative_docs_results, None),
    "file_data_class_match": (_file_data_class_match_results, None),
    "semantic_suggestions": (_glossary_terms_results, None),
    "resource_reachability": (_resource_reachability_results, None),
    "survey_price": (_survey_price_results, None),
    "narrative_heads": (_narrative_heads_results, None),
}

#: See DATABASE_ANALYSIS_HEADLINE_MAP's docstring — same "not built yet,
#: doesn't block the map" gap, kept explicit rather than silently absent.
FILESYSTEM_ANALYSIS_HEADLINE_MAP: dict = {
    "filesystem_inventory": _filesystem_inventory_headline,
    "file_profiles": _file_profiles_headline,
    "narrative_docs": _narrative_docs_headline,
    "file_data_class_match": _file_data_class_match_headline,
    "semantic_suggestions": _glossary_terms_headline,
    "resource_reachability": _resource_reachability_headline,
    "survey_price": _survey_price_headline,
    "narrative_heads": _narrative_heads_headline,
}


# ── user steps (extensibility brief 2c; Files build step 6) ─────────────────
#
# Installable steps found through the `pyegeria.analytics` entry point (fs_change_rates, fs_duplicates, fs_activity,
# fs_permissions, and Files build step 7's fs_layout_signals: zero-fetch derivations over the walk's kept per-file
# rows), attached BESIDE filesystem_inventory by `survey_step_host`, from the catalog entries the generator writes from their manifests, exactly as for databases.
# A file system has no built-in step registry of its own yet; these two start empty and hold only what attach adds.
from resource_explorer.surveyors.repo_survey_definition_adapter import AnalysisKind, StepInfo  # noqa: E402

from resource_explorer.surveyors.repo_survey_definition_adapter import AnalysisKindResults  # noqa: E402

FILESYSTEM_STEP_REGISTRY: dict[str, StepInfo] = {}
#: filesystem_inventory is a live read only where Egeria's Folder Survey leads: the fact layer asks the reader before its
#: run gate there, because an Egeria-led survey records no RE run of this analysis (F41). Where RE walks, its run gate stays.
FILESYSTEM_ANALYSIS_KINDS: dict[str, AnalysisKind] = {
    "filesystem_inventory": AnalysisKind("filesystem_inventory", ["filesystem_inventory"], results=AnalysisKindResults(
        _filesystem_inventory_results, None, render="metrics", headline_reader=_filesystem_inventory_headline,
        live_read=_egeria_leads)),
    # C1: each answers from its step's stored run; the run gate (a step_runs row) keeps "Not yet run" for a step that never
    # ran. resource_reachability and survey_price have no run row to gate on, so they read live once their stored row
    # (a probe) or priced line exists, and say "Not yet run" before.
    "file_profiles": AnalysisKind("file_profiles", ["file_profiles"], results=AnalysisKindResults(
        _file_profiles_results, None, render="metrics", headline_reader=_file_profiles_headline)),
    "narrative_docs": AnalysisKind("narrative_docs", ["narrative_docs"], results=AnalysisKindResults(
        _narrative_docs_results, None, render="metrics", headline_reader=_narrative_docs_headline,
        live_read=_nothing_to_read)),
    "file_data_class_match": AnalysisKind("file_data_class_match", ["file_data_class_match"], results=AnalysisKindResults(
        _file_data_class_match_results, None, render="metrics", headline_reader=_file_data_class_match_headline)),
    "semantic_suggestions": AnalysisKind("semantic_suggestions", ["glossary_term_suggestions"], results=AnalysisKindResults(
        _glossary_terms_results, None, render="metrics", headline_reader=_glossary_terms_headline)),
    "resource_reachability": AnalysisKind("resource_reachability", [], results=AnalysisKindResults(
        _resource_reachability_results, None, render="metrics", headline_reader=_resource_reachability_headline,
        live_read=_has_reach_row)),
    "survey_price": AnalysisKind("survey_price", [], results=AnalysisKindResults(
        _survey_price_results, None, render="metrics", headline_reader=_survey_price_headline,
        live_read=_has_survey_price)),
    # T71-3a: read from the newest walk that read narrative heads; no press and no run row of its own (the walk is the press).
    "narrative_heads": AnalysisKind("narrative_heads", [], results=AnalysisKindResults(
        _narrative_heads_results, None, render="metrics", headline_reader=_narrative_heads_headline,
        live_read=_has_narrative_heads)),
}

from resource_explorer.surveyors import survey_step_host as _survey_step_host  # noqa: E402

_survey_step_host.attach(
    "filesystem", _ADAPTER, FILESYSTEM_STEP_REGISTRY, FILESYSTEM_ANALYSIS_STEP_MAP,
    FILESYSTEM_ANALYSIS_RESULTS_MAP, FILESYSTEM_ANALYSIS_KINDS, FILESYSTEM_ANALYSIS_HEADLINE_MAP)
