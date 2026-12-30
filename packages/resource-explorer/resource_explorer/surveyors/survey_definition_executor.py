"""
Generic dispatch loop for executing a Survey Definition's RE-side steps.

Fetches a Survey Definition from Egeria (via SurveyDefinitionReader), walks its
ordered steps, and for each step tagged executes_at="resource-explorer" dispatches
to the matching local surveyor via a per-resource-type ResourceTypeAdapter. Steps
tagged for another engine (e.g. "egeria", "airflow") are skipped — that's someone
else's responsibility to run.

This module has no resource-type-specific logic itself; each resource type
(database, repo, filesystem) registers its own small adapter — see
resource_explorer/surveyors/database/survey_definition_adapter.py,
resource_explorer/surveyors/repo_survey_definition_adapter.py, and
resource_explorer/surveyors/filesystem/survey_definition_adapter.py.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any, Callable

from resource_explorer import credential_handoff, presser_hold
from resource_explorer.credential_handoff import split_credentials
from resource_explorer.survey_time import now_utc_iso
from resource_explorer.surveyors import result_status, step_cost_observer
from resource_explorer.surveyors.survey_definition_reader import SurveyDefinitionReader

log = logging.getLogger(__name__)

from resource_explorer.activity_logger import PRESSED_ON, log_survey

#: Steps that exist only as Prefect flows (resource_explorer/prefect/flows.py) and have no
#: STEP_REGISTRY entry: `_use_prefect` always sends them to Prefect. Module level so the pool
#: liveness check (bootstrap.prefect_pool_runs_locally_instead) can name them from the same list;
#: they should carry executes_at="prefect" once authored.
PREFECT_ONLY_STEPS = ("soda_data_quality", "great_expectations_validation")


class SurveyDefinitionExecutorError(RuntimeError):
    """Raised for executor-level errors (unknown entity type, ambiguous/missing
    Survey Definition, technology-type mismatch) — distinct from per-step failures,
    which are accumulated in the result's "errors" list instead of raised."""


class SurveyDefinitionNotRun(SurveyDefinitionExecutorError):
    """This survey is one Resource Explorer does not run (`survey_refusal`). No step was started, so it is recorded
    as not run: never as a failed run, and never as a measurement."""


@dataclass
class ResourceTypeAdapter:
    entity_type: str
    technology_type: str
    re_analysis_steps: dict  # re_analysis_step -> Callable(entity, registry, **kwargs) -> dict
    get_entity: Callable  # (registry, slug) -> entity | None
    publish: Callable  # (entity, step_outputs: list[dict], surveyed_at: str, registry, defer_drain: bool = False) -> str (report_guid)
    # re_analysis_step -> {"description": str, "annotation_types": list[str]} — lets
    # UI/API callers explain what a step actually does/produces before running it,
    # without needing a live Egeria round-trip (RE already knows this about its own
    # steps). Optional: steps that exist in re_analysis_steps but have no entry
    # here just won't get a description/annotation-type hint shown.
    re_analysis_step_info: dict = field(default_factory=dict)
    # executes_at value (e.g. "egeria") -> Callable(entity, registry, step, **kwargs)
    # -> dict. For steps NOT tagged "resource-explorer" that this resource type can
    # still actively do something about — e.g. triggering Egeria's own native
    # survey engine for an "egeria"-tagged step, rather than only ever skipping it.
    # Optional: engines with no handler here are still just skipped/logged, same
    # as before this existed.
    other_engine_handlers: dict = field(default_factory=dict)
    # Egeria's own real Technology Type display name (e.g. "PostgreSQL Relational
    # Database") — deliberately separate from `technology_type` above, which is
    # only the free-text string RE's own authored Survey Definitions happen to be
    # tagged with via additionalProperties.supported_technology_type. The two are
    # NOT guaranteed to match (confirmed live 2026-07-08: our own authored
    # "SimplePostgresSurvey" uses "PostgreSQL Database", which isn't a real
    # registered Technology Type at all). This field is used to query Egeria's
    # real Technology Type catalog (EgeriaTechTypeCatalog) for what a native
    # survey step actually produces. Optional: leave blank if unknown.
    egeria_technology_type_name: str = ""
    # Optional: (entity, registry, re_analysis_step_keys: list[str], **kwargs) ->
    # {"annotations": [...], "errors": [...]}. When set, the dispatch loop below
    # groups consecutive "resource-explorer" steps into ONE call here instead of
    # calling re_analysis_steps[key] once per step — real fix, not a
    # micro-optimization: per-step dispatch means any step declaring a shared
    # D6 resource (e.g. repo's zipball_root) re-acquires it independently every
    # time, since trellis_microflow.resolve_resources only dedupes *within* a
    # single SurveyOrchestrator.run() call. A Survey Definition whose steps all
    # need the same zipball (e.g. a "Coarse Profile" survey) would otherwise
    # download it once per step. None (default, every adapter before this
    # existed) keeps the exact prior one-call-per-step behavior.
    run_batch: Callable | None = None

    # ── what is KNOWN about a resource of this type (2026-09-20) ────────────
    #
    # docs/multi-resource-questions-design.md §1.1 item 5 / §13 Phase 0 item 3.
    # `facts.py` used to import `REPO_ANALYSIS_RESULTS_MAP` and consult a
    # `RESOURCE_STATE_SOURCES` table keyed by REPO question text, both
    # unconditionally — so `FactLayer` answered every question about every
    # resource type out of the repository's maps. These four fields are the
    # per-type instances of that pattern (design §2, "carries over as a
    # pattern, needs a per-type instance"), and `FactLayer` now dispatches
    # through them.
    #
    # Each is a PROVIDER — a zero-argument callable returning the map — not
    # the map itself. A resource type's maps are built at the bottom of a
    # module that imports its whole surveyor stack, and this dataclass is
    # constructed in that same module; a provider lets a type whose maps live
    # elsewhere (repo's state sources live in facts.py, where their resolver
    # functions are) declare them without an import cycle, and costs nothing
    # for a type whose maps are local.
    #
    # None means NOT DECLARED, which is not the same as empty: a resource type
    # with no results map cannot have facts read from it at all, and FactLayer
    # says so in those words rather than reporting every analysis as
    # never-run. Same distinction the question catalog draws between "not
    # authored" and "filtered to nothing".

    #: () -> {analysis_id: (results_reader, trend_reader)}
    analysis_results_map: Callable | None = None
    #: () -> {analysis_id: [step_key, ...]} — the SOURCE steps that would
    #: establish an analysis, which for a derives-from analysis is its
    #: source's steps rather than its own (see FactLayer.fact's `can_run`).
    analysis_source_steps: Callable | None = None
    #: () -> {analysis_id: AnalysisKind} — carries `results.live_read` and
    #: `results.headline_reader`, which FactLayer reads off the kind rather
    #: than off the derived results map (the derived map holds a tuple, and
    #: `getattr(tuple, "live_read")` silently returned False for everything
    #: the first time that was tried).
    analysis_kinds: Callable | None = None
    #: () -> {question_text: (resolver, subject)} — questions answerable from
    #: the resource's own recorded state rather than from an analysis result.
    #: Keyed by question text, so this map is per resource type by
    #: construction: a database's questions are different strings.
    state_sources: Callable | None = None
    #: () -> {analysis_id: headline_reader}. A separate, directly-keyed
    #: provider rather than reading `analysis_kinds()[id].results.
    #: headline_reader` (2026-09-23, context_compile.py's own
    #: results-reader/headline fallback): that fallback previously imported
    #: `REPO_ANALYSIS_HEADLINE_MAP` — a module-level dict, mutated in place by
    #: `monkeypatch.setitem` in tests — directly rather than through
    #: `ANALYSIS_KINDS`. Deriving the same value from `analysis_kinds()` at
    #: call time would read past that monkeypatch, since the derived headline
    #: map is a separate object from the kinds table it was built from. This
    #: provider keeps the same object identity `REPO_ANALYSIS_HEADLINE_MAP`
    #: already had. None (undeclared) means no headline reader is offered for
    #: this resource type — the database/filesystem case today, same as their
    #: own `DATABASE_ANALYSIS_HEADLINE_MAP`/`FILESYSTEM_ANALYSIS_HEADLINE_MAP`
    #: constants being empty dicts.
    analysis_headline_map: Callable | None = None
    #: () -> {analysis_id: container_level_headline_reader} — Slice 21a.
    #: Consulted by `FactLayer._headline_for` only when the asking
    #: question's level is a sub-resource one (container/member/field),
    #: and only for the analysis_ids that register one here; every other
    #: analysis, and every level-agnostic caller of `analysis_headline_map`
    #: itself, is unaffected. None (undeclared, the default) means no
    #: resource type currently offers a level-aware reading for anything —
    #: the falls-back-to-resource behaviour is `_headline_for`'s own, not
    #: this field's absence being treated as an error.
    analysis_container_headline_map: Callable | None = None
    #: () -> {analysis_id: container_level_results_reader} — Slice 21a point
    #: 4. The "numbers behind this" evidence table's container-level
    #: counterpart to `analysis_container_headline_map`: consulted by
    #: `workflows/stage_page.py::build_measurements` only when the request's
    #: `level` query param is a sub-resource one, and only for the
    #: analysis_ids that register one here. Its reader returns a list of
    #: `{name, value, opens, note}` rows already shaped for the frontend
    #: table (one row per container — e.g. per schema — rather than one row
    #: per resource-level scalar), not a raw results dict like
    #: `analysis_results_map`'s readers return. None (undeclared, the
    #: default) means no resource type offers a level-aware measurements
    #: table for anything yet — `build_measurements` falls back to the
    #: existing resource-level reader, unchanged.
    analysis_container_results_map: Callable | None = None
    #: () -> {step_key: StepInfo} — what each of this type's steps COSTS,
    #: what stored data it REQUIRES, and what tables it PRODUCES (design
    #: §17.1/§17.2). A provider for the same import-cycle reason as the four
    #: above.
    #:
    #: None means NOT DECLARED, and the prerequisite resolver treats it as
    #: such: a resource type with no step registry has no preconditions it
    #: can check and no costs it can compare, so every step dispatches
    #: exactly as it did before §17.1 existed. That is deliberately different
    #: from an empty registry, which would be a claim that this type's steps
    #: have no prerequisites.
    step_registry: Callable | None = None



#: How each step status reads in a run's one-line summary. A status not named here reads as its own words.
_STEP_STATUS_WORDS = {
    result_status.SKIPPED_BY_DESIGN: "skipped by design",
    "error": "failed",
    "cancelled": "cancelled",
    "not_executed_no_egeria_handler": "not run: no Egeria handler",
    "unknown_step": "not run: unknown step",
    "unrecognized_engine": "not run: unrecognized engine",
}


def steps_summary(steps_report: list[dict], errors: list) -> str:
    """'3 steps: 2 ran, 1 skipped by design' — every step counted under what happened to it, by its stored status, so
    a step declined by design is not left as an unexplained gap in "2 of 3 ran". Plurals by number."""
    total = len(steps_report)
    if not total:
        head = "no steps"
    else:
        ran = sum(1 for r in steps_report if r.get("status") in ("ok", "triggered"))
        others: dict[str, int] = {}
        for r in steps_report:
            st = r.get("status") or ""
            if st not in ("ok", "triggered"):
                word = r.get("word") or _STEP_STATUS_WORDS.get(st) or (st.replace("_", " ") or "status not recorded")
                others[word] = others.get(word, 0) + 1
        if total == 1:
            head = f"1 step: {next(iter(others), 'ran')}"
        elif not others:
            head = f"{total} steps: all ran"
        else:
            parts = ([f"{ran} ran"] if ran else []) + [f"{n} {word}" for word, n in others.items()]
            head = f"{total} step{'' if total == 1 else 's'}: {', '.join(parts)}"
    if errors:
        head += f", {len(errors)} error{'' if len(errors) == 1 else 's'}"
    return head


def behind_words(survey_def) -> str:
    """"1 step not in Egeria's copy of this survey: Glossary Term Suggestions", or "" when Egeria has every step the
    survey's document has (or there is no document). Without it a run of an older copy read "8 steps: all ran" beside
    a page that lists nine."""
    from resource_explorer.surveyors.survey_definition_docs import document_for

    try:
        doc = document_for(str(survey_def.qualified_name or "").rsplit("::", 1)[-1])
        if doc is None:
            return ""
        have = {s.qualified_name for s in survey_def.steps}
        names = [i["display_name"].split(" — ")[-1] or k for k, i in doc.step_info.items()
                 if i["qualified_name"] not in have]
    except Exception:  # noqa: BLE001 - the run's own words still stand
        log.warning("could not compare %s with its document", getattr(survey_def, "qualified_name", ""), exc_info=True)
        return ""
    if not names:
        return ""
    return f"{len(names)} step{'' if len(names) == 1 else 's'} not in Egeria's copy of this survey: {', '.join(names)}"


def _redactable(password, credential_scope: str) -> str:
    """The password to keep out of stored and logged text, or "".

    A credential override is always redacted, whatever its length. A STORED
    password is redacted only when it is long enough to be an identifiable
    string: replacing a one- or two-character secret everywhere would garble
    every message (and no driver echoes a password it was not asked to).
    """
    if not password or not isinstance(password, str):
        return ""
    return password if (credential_scope or len(password) >= 8) else ""


#: `answered_by` words an `egeria-adaptive` handler reports as `source`.
_LOCAL_SOURCES = ("custom", "egeria-custom", "local")

#: The words a run's outcome carries about Egeria (Brief I round 5; moved here
#: from the filesystem adapter, which re-exports them, so the database run's
#: word and the filesystem step's word are one vocabulary): a run that did not
#: publish must never read like one whose publish failed. /next's
#: `stepPublishHtml` classifies them by these leading words.
PUBLISH_NOT_CHOSEN = "local only · publish not chosen"
PUBLISHED = "published to Egeria"
PUBLISH_FAILED = "publish failed"
NOTHING_TO_PUBLISH = "nothing to publish · no step produced results"
#: Egeria accepted the report (its guid is the proof) but RE could not record
#: that locally; the guid is kept on the run.
PUBLISHED_NOT_RECORDED = "published to Egeria · not recorded locally"
#: Longest publish word stored or shown (the sentence lives in a title).
PUBLISH_WORD_LIMIT = 300


class PublishedNotRecorded(Exception):
    """An adapter's publish reached Egeria (`report_guid`) and then its LOCAL
    bookkeeping failed. Raised so the run keeps the guid and says "published"
    rather than "publish failed" (the word follows the proof, not the branch)."""

    def __init__(self, report_guid: str, cause: BaseException):
        super().__init__(f"{type(cause).__name__}: {cause}")
        self.report_guid = report_guid
        self.cause = cause


class NothingToPublish(Exception):
    """Raised by a caller-supplied `publisher` (the engine host's, for a library step with nothing to derive) that
    decided, after reading the step's output, that there is no report to write. Not a failure: the run's publish
    word says "nothing to publish · <why>", nothing is added to `errors`, and nothing was written to Egeria."""


#: Where the card's "this database is written live · see change rates" points (architect ruling 5, 2026-10-24).
WRITTEN_LIVE_LINK = {"analysis_id": "db_change_rates", "question_id": "Q-0086"}


def safe_publish_text(text: str, secrets: "list[str] | tuple[str, ...]" = ()) -> str:
    """Text about a publish that is stored and shown: credentials masked by
    shape (`scrub_text`: URL userinfo, password=, Bearer ...), then every known
    password of this run masked at ANY length (a stored password may be short;
    this is a status sentence, so a masked common substring costs only
    readability), then bounded."""
    from resource_explorer.secret_redaction import scrub, scrub_text

    out = scrub_text(str(text or ""))
    for secret in secrets:
        if secret:
            out = scrub(out, secret)
    return out[:PUBLISH_WORD_LIMIT]


def run_publish_state(*, chosen: bool, had_outputs: bool, refusal: str,
                      published: "bool | str", report_guid: str, error: str,
                      not_recorded: str = "", declined: str = "") -> str:
    """The database run's publish word, from the same variables `_execute`'s
    publish block decided with (backlog 7f.8). `chosen` is "the resource has
    an assigned Egeria project", which is what makes a run publish at all.
    "Published" is said only with the report guid in hand. A database publish
    is never deferred (its adapter takes no `defer_drain`), so there is no
    queued word: a "queued" without an outbox row to prove it is not a publish."""
    if not chosen:
        return PUBLISH_NOT_CHOSEN
    if declined:
        return f"{NOTHING_TO_PUBLISH.split(' · ')[0]} · {declined}"
    if not had_outputs:
        return NOTHING_TO_PUBLISH
    if refusal:
        return f"{PUBLISH_FAILED} · {refusal}"
    if report_guid:
        return f"{PUBLISHED_NOT_RECORDED} · {not_recorded}" if not_recorded else PUBLISHED
    if error:
        return f"{PUBLISH_FAILED} · {error}"
    return f"{PUBLISH_FAILED} · Egeria returned no report"


def _annotate_step_provenance(steps_report: list, survey_def, user: str, credential_scope: str) -> None:
    """Add `answered_by` to every step entry, and `ran_as` to those that
    connected with a credential override (parity G2, PI-016/PI-018).

    `answered_by` is "egeria" when Egeria's own engine answered, "prefect" when
    a Prefect worker ran it, "custom" / "egeria-custom" when an adaptive step
    scanned locally (the second also published to Egeria), and "local" for a
    plain RE step. It is read off the entry's own `source` / `engine` /
    the step's `executes_at`, never guessed from the run as a whole.

    `ran_as` ({"user", "scope"}) is stamped only when `credential_scope` says
    this run used an override AND the step ran RE-side: an Egeria answer used
    the engine host's own stored secret, so claiming the override ran it would
    be wrong.
    """
    from resource_explorer.database_logins import current_record

    executes_at = {s.qualified_name: s.executes_at for s in getattr(survey_def, "steps", [])}
    for entry in steps_report:
        if not isinstance(entry, dict):
            continue
        if entry.get("status") not in ("ok", "error", "failed", "triggered"):
            continue                       # skipped / not executed: nothing answered it
        where = executes_at.get(entry.get("step"), "")
        src = entry.get("source")
        if src:
            answered = src
        elif entry.get("engine") == "prefect" or where == "prefect":
            answered = "prefect"
        elif where == "egeria":
            answered = "egeria"
        else:
            answered = "local"
        entry.setdefault("answered_by", answered)
        ran_here = answered in _LOCAL_SOURCES or answered == "prefect"
        if credential_scope and user and ran_here:
            entry["ran_as"] = current_record() or {"user": user, "scope": credential_scope}

_ADAPTERS: dict = {}


def register_adapter(adapter: ResourceTypeAdapter) -> None:
    """Register a ResourceTypeAdapter for its entity_type. Called once at import
    time by each resource type's survey_definition_adapter module."""
    _ADAPTERS[adapter.entity_type] = adapter


def get_adapter(entity_type: str) -> ResourceTypeAdapter:
    # Import adapters lazily so this module doesn't force-import every resource
    # type's Egeria-coupled surveyor code just to construct an executor.
    if entity_type not in _ADAPTERS:
        if entity_type == "database":
            import resource_explorer.surveyors.database.survey_definition_adapter  # noqa: F401
        elif entity_type == "repo":
            import resource_explorer.surveyors.repo_survey_definition_adapter  # noqa: F401
        elif entity_type == "filesystem":
            import resource_explorer.surveyors.filesystem.survey_definition_adapter  # noqa: F401
    adapter = _ADAPTERS.get(entity_type)
    if adapter is None:
        raise SurveyDefinitionExecutorError(
            f"No Survey Definition adapter registered for entity_type={entity_type!r}. "
            f"Known types: {sorted(_ADAPTERS)}"
        )
    return adapter


class SurveyDefinitionExecutor:
    def __init__(self, registry, reader: SurveyDefinitionReader | None = None) -> None:
        self.registry = registry
        self.reader = reader or SurveyDefinitionReader()

    def run(
        self,
        entity_type: str,
        slug: str,
        technology_type: str | None = None,
        survey_definition_ref: str | None = None,
        refresh_definition: bool = False,
        publish: str | None = None,
        engine_override: str | None = None,
        demanded_by: str = "",
        capability_consented: bool = False,
        credential_scope: str = "",
        **runner_kwargs: Any,
    ) -> dict:
        """
        credential_scope: "this run" when `db_user`/`db_pwd` are a credential
        override for THIS run only (parity G2, PI-016). It is never forwarded
        to a step runner; it only makes the report say "ran as <user> (this
        run)" for the steps that connected with that credential. "" (the
        default) claims nothing.

        engine_override: per-RUN choice of which engine runs this definition's
        `resource-explorer`-tagged steps, taking precedence over
        `config.prefect.enabled` and the step dispatch policy
        (`PREFECT_DISPATCH_STEPS`, see `surveyors/step_dispatch_policy.py`) for
        the duration of THIS call only — a local parameter, never a global
        mutation, so it cannot leak into a concurrent request.

          - None (default): unchanged, config-driven behaviour (see
            `_use_prefect` below).
          - "resource-explorer": force every `resource-explorer`-tagged step
            to run locally for this run, and skip whole-definition Prefect
            orchestration (`_run_via_prefect`) entirely.
          - "prefect": orchestrate the run with Prefect. Corrected 2026-11-17
            (TR-11 F-AB-3): this does NOT send every step to a worker. A
            definition Prefect can run whole (`_run_via_prefect`) runs as ONE
            flow, `re_survey_definition_flow`, in THIS process; inside it each
            step runs in-process unless `dispatch_decision` sends it to a
            worker (executes_at=prefect, or selected by PREFECT_DISPATCH_STEPS).
            Only when the whole-definition path is not taken (mixed engines,
            unmet prerequisites, Prefect unreachable) does the local loop run,
            and there this override forces each `resource-explorer` step
            through `run_prefect_step`, which degrades to running it locally
            if no Prefect server or worker is reachable (see its docstring).

        This is genuinely a choice between two runners for the SAME function
        and the SAME result — it is deliberately narrower than `executes_at`
        itself: a step already declared `executes_at="egeria"` (coordinated by
        Egeria's own engine host, not RE) is never forced through either value
        of this override, and a step that exists ONLY as a Prefect flow (see
        PREFECT_ONLY_STEPS below — it has no local implementation to force it
        onto) is likewise left alone by "resource-explorer". See
        `ENGINE-CHOICE-IMPLEMENTED.md` for the full
        reasoning.

        Raises ValueError for any other value, so a typo or a stale UI/API
        param fails loudly rather than silently falling back to the default.
        """
        if engine_override not in (None, "resource-explorer", "prefect"):
            raise ValueError(
                f"engine_override must be one of None, 'resource-explorer', 'prefect' — "
                f"got {engine_override!r}"
            )

        adapter = get_adapter(entity_type)
        tech_type = technology_type or adapter.technology_type

        entity = adapter.get_entity(self.registry, slug)
        if entity is None:
            raise SurveyDefinitionExecutorError(
                f"{entity_type} '{slug}' not found in registry"
            )

        # Fall back to the entity's own stored credentials when the caller
        # supplied neither — the same fallback databases.py's plain (non-Survey-
        # Definition) survey route already applies (`req.db_user or database.
        # db_user`). Without this, every database Survey Definition run through
        # this path fails on its first step ("Database credentials are
        # required to connect") even though the database has stored
        # credentials and its ordinary survey button works fine — found live
        # 2026-09-26 running the first-ever database Survey Definition
        # (Slice 12) end to end. `getattr(entity, ..., "")` is a no-op for
        # repo/filesystem entities, which carry no db_user/db_password.
        if not runner_kwargs.get("db_user") and not runner_kwargs.get("db_pwd"):
            stored_user = getattr(entity, "db_user", "") or ""
            stored_pwd = getattr(entity, "db_password", "") or ""
            if stored_user or stored_pwd:
                runner_kwargs = {**runner_kwargs, "db_user": stored_user, "db_pwd": stored_pwd}

        process_guid, process_qn = self._resolve_process_guid(
            entity_type, slug, tech_type, survey_definition_ref, refresh_definition
        )

        survey_def = self.reader.fetch(process_guid)
        if (
            survey_def.supported_technology_type
            and survey_def.supported_technology_type != tech_type
        ):
            raise SurveyDefinitionExecutorError(
                f"Survey Definition '{survey_def.qualified_name}' declares "
                f"supported_technology_type={survey_def.supported_technology_type!r}, "
                f"which does not match the requested {tech_type!r}"
            )

        if not survey_def.steps:
            raise SurveyDefinitionExecutorError(
                f"Survey Definition '{survey_def.qualified_name}' (guid={process_guid}) "
                "was fetched successfully but resolved to zero steps. Either it genuinely "
                "has no steps linked via Link First/Next Process Step, or the graph's "
                "first-step relationship wasn't recognized by SurveyDefinitionReader — "
                "this is the one part of the reader not yet validated against a live "
                "server (see docs/survey-definitions.md, Current Limitations)."
            )

        # Before any step, and before the choice between the local loop and Prefect: both read guards the same way.
        from resource_explorer.surveyors.survey_refusal import egeria_offer, refusal_words

        refused = refusal_words(survey_def)
        if refused:
            offer = egeria_offer(self.registry, entity_type, slug, survey_def.qualified_name)
            raise SurveyDefinitionNotRun(f"{refused} {offer}".strip())

        from resource_explorer.secret_redaction import redacting_logs

        # Whatever password this run connects with (an override or the stored
        # one) is kept out of the log lines about its own failures.
        with redacting_logs(_redactable(runner_kwargs.get("db_pwd"), credential_scope)):
            return self._execute(
                entity_type=entity_type, slug=slug, entity=entity, survey_def=survey_def,
                process_guid=process_guid, process_qn=process_qn,
                publish=publish, engine_override=engine_override, runner_kwargs=runner_kwargs,
                credential_scope=credential_scope,
                # `demanded_by` used to be dropped here (a latent attribution bug
                # named but deliberately left alone by the capability-axis change
                # below) — fixed by re/survey-executor-demanded-by-run, forwarded
                # like every other kwarg `_execute` already accepts.
                demanded_by=demanded_by,
                capability_consented=capability_consented,
            )

    @staticmethod
    def _run_secrets(entity, runner_kwargs: dict) -> list[str]:
        """The passwords this run could echo: the one typed for the run and the
        one stored on the resource."""
        return [p for p in ((runner_kwargs or {}).get("db_pwd"),
                            getattr(entity, "db_password", "")) if isinstance(p, str) and p]

    def _execute(
        self,
        *,
        entity_type: str,
        slug: str,
        entity,
        survey_def,
        process_guid: str,
        process_qn: str,
        publish: str | None,
        engine_override: str | None,
        runner_kwargs: dict,
        demanded_by: str = "",
        capability_consented: bool = False,
        credential_scope: str = "",
        publisher: Callable | None = None,
    ) -> dict:
        """Run an already-resolved Survey Definition's steps.

        This is the shared body behind both `run()` (a real, Egeria-hosted
        process fetched via `_resolve_process_guid`/`SurveyDefinitionReader.
        fetch`) and `run_synthetic_step()` (a one-step, in-process-only
        `SurveyDefinition` that never touches Egeria to be constructed).

        Extracted 2026-09-20 for the `egeria-adaptive` fold-in
        (EXECUTION-MODES-HYBRID-CLARIFICATION.md): its web/CLI call sites
        need the same steps_report/publish-gating/activity-logging machinery
        `run()` already has, for a single ad hoc step, without first having
        to author (or look up) a real Egeria Survey Definition process just
        to run one step.
        """
        adapter = get_adapter(entity_type)
        surveyed_at = now_utc_iso()
        if entity_type == "database":
            # Brief D 7f.1: one scan, one snapshot. Every step of this run --
            # prerequisite auto-runs and batch/Prefect paths included, they
            # all read `runner_kwargs` -- stamps its rows with the run's own
            # time, so the scan's steps merge into ONE `database_surveys` row
            # instead of leaving one per step with the activity on only one.
            #
            # The whole-definition Prefect flow is handed the ORIGINAL kwargs
            # (its parameters are persisted, and are asserted to carry only an
            # opaque credential reference); it stamps the same `surveyed_at`
            # itself, in `run_planned_step_task`.
            prefect_runner_kwargs = runner_kwargs
            runner_kwargs = {**runner_kwargs, "scan_surveyed_at": surveyed_at}
        else:
            prefect_runner_kwargs = runner_kwargs

        steps_report: list = []
        step_outputs: list = []
        errors: list = []
        cancelled_count: int = 0
        #: §17.1 — chains this run wants the user to confirm, and prerequisite
        #: steps it ran on its own initiative. Both are returned so the caller
        #: (the classic UI's survey response) can offer "run it?" without a
        #: second request, and so an auto-run is visible as a result rather
        #: than as three unexplained extra minutes.
        proposals: list = []
        auto_ran: set = set()

        def _stamp_definition_provenance(output) -> None:
            """Give every keyless annotation this call's `output` carries an
            item_key naming the Survey Definition being executed, so a step
            authored into more than one definition (e.g. `repo_secret_scan`,
            included by both repo-survey-definition-compliance.md and
            repo-survey-definition-full.md) cannot collide on publish —
            see survey_report.assert_unique_qualified_names, which raises
            exactly this collision rather than letting it silently drop an
            annotation.

            Stamped here, at the one place every RE-executed step's
            annotations pass through on their way into `step_outputs`
            (single-step, batched, and Prefect-routed alike), rather than in
            each sub-surveyor — so a step that has never anticipated running
            under more than one definition is covered automatically, and the
            fix does not have to be repeated for the next shared step.

            A step's own item_key (language, ecosystem, file_path,
            secret_pattern's path:line...) is left untouched: this only
            fills the gap for a check that is "one summary per run" and
            never set one, which is exactly the shape that collides.
            """
            if not isinstance(output, dict):
                return
            for ann in output.get("annotations", []) or []:
                # Defensive: a handful of dispatch-loop tests stand in
                # "annotations" with plain dicts/strings rather than real
                # Annotation instances — nothing to stamp on those, and
                # nothing this fix should need to care about.
                if not hasattr(ann, "item_key"):
                    continue
                if not ann.item_key:
                    ann.item_key = survey_def.qualified_name

        # Hand the WHOLE definition to Prefect when it is available, instead of
        # sequencing it here. RE should not be a workflow engine: Egeria
        # coordinates and RE executes leaves, or RE coordinates and delegates
        # the workflow to Prefect. The loop below is the third thing — RE as
        # sequencer, Prefect as task runner — which is the inversion of that.
        #
        # Gated on prefect.enabled, so a deployment without Prefect keeps the
        # local loop. That fallback is not temporary: an offline or
        # Prefect-less run has to keep working, which is the same argument that
        # made Automate local-first.
        # Whatever the local loop still has to do. Prefect having run the
        # definition leaves it empty; everything AFTER the loop — publishing,
        # the activity entry, the assembled result — is shared, so the two
        # paths differ only in who sequenced the steps.
        pending_steps = survey_def.steps
        #: Whole-definition Prefect default (2026-09-28, project owner
        #: decision — see PREFECT-DEFAULT-WHOLE-DEFINITION-IMPLEMENTED.md): tonight's
        #: dispatch-honesty fix proved real end-to-end Prefect dispatch
        #: works, so Prefect is now what a default (`engine_override is
        #: None`) run attempts first for a whole definition — the +24-27%
        #: overhead buys real run history, retries and UI visibility. This
        #: is deliberately narrower than `_prefect_orchestration_enabled`
        #: reading `prefect.enabled`: for the DEFAULT case specifically, a
        #: live reachability check runs first, so an unreachable server
        #: never gets a silent whole-definition fallback — the run stays
        #: local and `engine_note` says why, on the same pane line
        #: dispatch-honesty already wired for per-step fallbacks.
        #: `engine_override="prefect"` is unaffected: it still always
        #: attempts (its own try/except in `_run_via_prefect` already
        #: degrades to local on failure, unchanged) — this gate only
        #: applies to the unforced default.
        #: `PREFECT_ROUTE_LOCAL_STEPS` (per-step REST dispatch for
        #: `executes_at: resource-explorer` steps) is untouched — stays
        #: opt-in, a separate, deliberately-deferred cost tradeoff.
        engine_note = ""
        _attempt_prefect = (
            _prefect_orchestration_enabled(engine_override)
            and _all_steps_prefect_runnable(survey_def)
            and not self._any_step_needs_prerequisites(adapter, entity, survey_def, surveyed_at)
        )
        # An override credential can only reach a flow that runs in THIS
        # process (credential_handoff.py), so such a run is always gated on
        # reachability: an unreachable Prefect means the local loop, said so.
        if _attempt_prefect and (engine_override is None or credential_scope):
            from resource_explorer.surveyors.prefect_adapter import (
                check_prefect_reachable_sync,
            )

            _reachable, _detail = check_prefect_reachable_sync()
            if not _reachable:
                _attempt_prefect = False
                engine_note = f"Prefect API unreachable at {_detail}: ran locally"

        if _attempt_prefect:
            planned = self._run_via_prefect(entity_type, entity, survey_def,
                                            prefect_runner_kwargs,
                                            surveyed_at, credential_scope=credential_scope)
            if planned is not None:
                steps_report, step_outputs, errors = planned
                for _output in step_outputs:
                    _stamp_definition_provenance(_output)
                pending_steps = []
                _flow_run_id = next(
                    (r.get("flow_run_id") for r in steps_report if r.get("flow_run_id")), ""
                )
                engine_note = (
                    f"running via Prefect (flow-run {_flow_run_id})" if _flow_run_id
                    else "running via Prefect"
                )
            elif engine_override is None:
                engine_note = "Prefect dispatch failed: ran locally"

        # Order + guard information for the local loop below. Only built when
        # the local loop is actually going to run something — Prefect having
        # taken the whole definition (pending_steps == []) already evaluated
        # guards itself, via prefect/flows.py::run_planned_step_task, and
        # walked `survey_execution_plan`'s own topological order.
        #
        # docs/survey-guard-evaluation-design.md §2.5/§5: before this, the
        # local loop walked `survey_def.steps` — the reader's flat,
        # topologically-ordered-but-unbranched list — with no reference to
        # `.links`/guards at all. Every step ran, always, regardless of what
        # any upstream produced. This is the fallback docs/survey-model-and-
        # engine-host-design.md §4.6 says must keep working indefinitely for
        # an offline/Prefect-less run, so it has to be correct on its own,
        # not merely "correct because every live definition today is
        # unbranched" (true, but an accident of what's authored, not a
        # property of this code).
        plan_by_key: dict = {}
        produced_guard: dict = {}
        if pending_steps:
            from resource_explorer.surveyors.survey_execution_plan import (
                CyclicPlanError,
                build_plan,
            )

            try:
                plan = build_plan(survey_def)
            except CyclicPlanError as exc:
                # Same treatment as _run_via_prefect's identical guard: never
                # run part of a survey whose steps cannot be ordered at all
                # and call it complete.
                raise SurveyDefinitionExecutorError(str(exc)) from exc

            plan_by_key = {ps.qualified_name: ps for ps in plan.steps}
            # Reorder pending_steps to the plan's topological order (a no-op
            # for every definition that runs today — 4.5's own verification
            # note: "every live definition plans to exactly its current
            # order"). A step the plan didn't resolve (defensive only; every
            # step in survey_def.steps came from the same survey_def the plan
            # was built from) is appended rather than dropped, in its
            # original position, so nothing silently vanishes from the run.
            by_qn = {s.qualified_name: s for s in pending_steps}
            ordered = [by_qn[ps.qualified_name] for ps in plan.steps if ps.qualified_name in by_qn]
            seen_qns = {s.qualified_name for s in ordered}
            ordered.extend(s for s in pending_steps if s.qualified_name not in seen_qns)
            pending_steps = ordered

        def _step_key(step) -> str:
            """The same key `survey_execution_plan.build_plan` uses (its own
            `key_of`, not exported): `re_analysis_step`, falling back to
            `qualified_name`. Kept in sync deliberately — `guarded_by` dicts
            are keyed by this, so a diverging key function here would make
            every guard silently never match."""
            return step.re_analysis_step or step.qualified_name or ""

        def _guard_check(step) -> tuple[bool, str]:
            """(may_run, reason). True with no reason when the step is
            unconditional (no PlannedStep found, or an empty `guarded_by`) —
            the overwhelmingly common case today, since authored guards are
            held at "Any" (step_outcome.py's 2026-08-21 decision) until a
            real branching definition exists.

            Egeria fires a step if ANY ONE of its guarded incoming links is
            satisfied (verified against EngineActionHandler.java — see
            docs/survey-guard-evaluation-design.md §1). This instead requires
            EVERY guarded incoming edge to match, the same simplification
            prefect/flows.py::run_planned_step_task already makes — kept
            consistent between the two paths rather than fixed in one and not
            the other; §2.3 of the design doc explains why it makes no
            observable difference to any definition that exists today.
            `mandatoryGuard` is not evaluated here either. Neither can matter
            in a run that got this far: a survey where several links with
            guards lead into one step was refused before its first step
            (`survey_refusal`), so a guarded step here has one incoming link.
            """
            planned = plan_by_key.get(step.qualified_name)
            guarded_by = getattr(planned, "guarded_by", None) if planned else None
            if not guarded_by:
                return True, ""
            for upstream_key, required in guarded_by.items():
                produced = produced_guard.get(upstream_key)
                if produced != required:
                    return False, (
                        f"guard {required!r} required from {upstream_key!r} but it "
                        + (f"produced {produced!r}" if upstream_key in produced_guard
                           else "was never recorded — no step output in this run "
                                "carried a 'guard' key for it")
                    )
            return True, ""

        from resource_explorer.config import get_config
        from resource_explorer.surveyors import step_dispatch_policy
        from resource_explorer.surveyors.prefect_adapter import (
            PrefectFlowRunCancelled, PrefectFlowRunTimeout, run_prefect_step,
        )

        def _use_prefect(step) -> bool:
            """Which engine runs this step.

            executes_at is what the definition asked for, and it is honoured.
            `prefect.enabled` says Prefect is reachable — it does not re-route a
            step that named a different engine; the step dispatch policy
            (`PREFECT_DISPATCH_STEPS`, of which `PREFECT_ROUTE_LOCAL_STEPS=true`
            is the deprecated `all` alias) is the explicit, per-step opt-in for
            that, because taking RE's own steps to Prefect is a real deployment
            choice but not one to make silently. The decision itself is
            `step_dispatch_policy.dispatch_decision` (TR-11 F-AB-3).

            `engine_override` (this run's local parameter — see `run`'s own
            docstring) takes precedence over both config values, but ONLY for
            a step tagged `executes_at="resource-explorer"` — the one case
            where "run this the other way" is a genuine, safe choice between
            two runners of the same function. A step already forced to
            Prefect (`executes_at="prefect"`, or a PREFECT_ONLY_STEPS entry
            with no local implementation at all) is left alone by
            engine_override="resource-explorer": there is nothing local to
            force it onto. `executes_at="egeria"` steps never reach this
            function's True branches at all — they fall through to `return
            False` below regardless of engine_override, same as today.

            This per-step path is the only one that uses the Prefect work
            pool (`run_prefect_step` creates a flow run from the deployment).
            A whole-definition run (`_run_via_prefect`) calls its flow in this
            process and needs no worker. With no ONLINE worker on the pool, a
            step this returns True for runs locally instead
            (`_run_prefect_step_api`'s precheck); bootstrap's pool check
            names those steps (`prefect_pool_runs_locally_instead`).
            """
            # The policy itself is `step_dispatch_policy.dispatch_decision`, shared with the whole-definition
            # flow and the startup summary (TR-11 F-AB-3, C2). What stays here is this run's override and
            # whether Prefect is enabled at all, which only gate RE's own steps.
            key = step.re_analysis_step
            own_step = step.executes_at == "resource-explorer" and key not in PREFECT_ONLY_STEPS
            if own_step and engine_override == "prefect":
                return True
            if own_step and engine_override == "resource-explorer":
                return False
            try:
                cfg = get_config().prefect
                policy = step_dispatch_policy.resolve(cfg)
                enabled = bool(cfg.enabled)
            except Exception:
                if own_step:
                    return False
                policy, enabled = step_dispatch_policy.DispatchPolicy(), False
            where, _why = step_dispatch_policy.dispatch_decision(
                key, step.executes_at, self._step_info(adapter, key), policy)
            if where != step_dispatch_policy.WORKER:
                return False
            return enabled or not own_step

        i = 0
        n = len(pending_steps)
        while i < n:
            step = pending_steps[i]

            # Egeria's guard, evaluated — see docs/survey-guard-evaluation-design.md
            # §1/§5. A step whose guard is not satisfied by what its upstream(s)
            # produced did not happen, on this branch, in this run: emitted as
            # SKIPPED_BY_DESIGN via result_status's own vocabulary, not as
            # silence and not as an error (a branch not taken is not a failure).
            may_run, guard_reason = _guard_check(step)
            if not may_run:
                log.info("Skipping %s — %s", step.qualified_name, guard_reason)
                steps_report.append({
                    "step": step.qualified_name,
                    "re_analysis_step": _step_key(step),
                    "status": result_status.SKIPPED_BY_DESIGN,
                    "detail": guard_reason,
                })
                i += 1
                continue

            use_prefect = _use_prefect(step)

            # D1 (docs/survey-tab-unification-plan.md) — batch a run of consecutive
            # plain "resource-explorer" steps into one adapter.run_batch()
            # call instead of dispatching each individually, when the
            # adapter supports it (repo does; database/filesystem don't yet
            # — run_batch=None there keeps their exact prior per-step path).
            # Only steps this adapter actually recognizes are eligible; an
            # unknown step_key breaks the group so it still gets the normal
            # "unknown_step" report below, not silently absorbed.
            if (
                not use_prefect
                and step.executes_at == "resource-explorer"
                and adapter.run_batch is not None
                and step.re_analysis_step in adapter.re_analysis_steps
            ):
                group = [step]
                j = i + 1
                while j < n:
                    nxt = pending_steps[j]
                    if (
                        _use_prefect(nxt)
                        or nxt.executes_at != "resource-explorer"
                        or nxt.re_analysis_step not in adapter.re_analysis_steps
                        or not _guard_check(nxt)[0]
                    ):
                        break
                    group.append(nxt)
                    j += 1

                if len(group) > 1:
                    step_keys = [s.re_analysis_step for s in group]
                    try:
                        output = adapter.run_batch(entity, self.registry, step_keys, **runner_kwargs)
                        _stamp_definition_provenance(output)
                        step_outputs.append(output)
                        batch_errors = output.get("errors") or []
                        # Batched steps share one status — real, minor cost
                        # of the fix: a partial failure within the group
                        # can't be pinpointed to the exact step_key without
                        # instantiating each surveyor just to read its
                        # step_name, which the batch call deliberately
                        # avoids. The combined error text is still fully
                        # visible in `errors` below and in each step's own
                        # "detail" here — not silently swallowed, just not
                        # individually attributed.
                        status = "error" if batch_errors else "ok"
                        # One output for the whole group (`run_batch`'s point —
                        # see its docstring), so one guard for the whole group:
                        # the same "shared status" limitation the comment above
                        # already names, not a new one.
                        batch_guard = output.get("guard") if isinstance(output, dict) else None
                        for s in group:
                            entry = {"step": s.qualified_name, "re_analysis_step": _step_key(s), "status": status}
                            if batch_errors:
                                entry["detail"] = "; ".join(batch_errors)
                            steps_report.append(entry)
                            produced_guard[_step_key(s)] = batch_guard
                        errors.extend(batch_errors)
                    except Exception as exc:
                        msg = f"RE batch steps {step_keys} failed: {exc}"
                        log.exception(msg)
                        errors.append(msg)
                        for s in group:
                            steps_report.append({"step": s.qualified_name, "re_analysis_step": _step_key(s), "status": "error", "detail": str(exc)})
                    i = j
                    continue
                # group of exactly 1 — fall through to the identical
                # single-step path below, unchanged from before batching.

            if use_prefect:
                try:
                    # Measured like any other step (§17.2's `executor` axis is
                    # "local / prefect / egeria / remote … so native and
                    # remote runs sit on the same board"). Only the PER-STEP
                    # Prefect route is covered: a whole definition handed to
                    # `_run_via_prefect` runs inside the flow and writes no
                    # vector — a known gap, of a piece with the one
                    # `_any_step_needs_prerequisites` documents, and the same
                    # fix closes both.
                    #
                    # Dispatch honesty (2026-09-28,
                    # PREFECT-DISPATCH-HONESTY-IMPLEMENTED.md):
                    # `executor` used to be baked in as `"prefect"` HERE, before
                    # `run_prefect_step` even attempted dispatch — so a silent
                    # fallback (see `re_prefect_client`'s docstring for the
                    # 2026-09-28 bug) still wrote `step_runs.executor='prefect'`
                    # for a step that had in fact run locally. `observe()` now
                    # opens with the honest default (`"local"`), and
                    # `_pf_observed`/`_pf_dispatch` are corrected to the REAL
                    # outcome after `run_prefect_step` returns, before
                    # `_record_cost` persists the row.
                    _pf_info = self._step_info(adapter, step.re_analysis_step)
                    _pf_dispatch: dict = {}
                    # Never hand Prefect a password. The stored credential is
                    # resolved by the step's own task from the registry; a
                    # one-run override is kept in this process's memory and
                    # only its opaque reference is passed (credential_handoff).
                    _pf_kwargs, _pf_override = split_credentials(
                        entity, runner_kwargs, credential_scope)
                    _pf_ref = credential_handoff.put(*_pf_override) if _pf_override else ""
                    _pf_extra = {"credential_ref": _pf_ref} if _pf_ref else {}
                    with step_cost_observer.observe(
                        step.re_analysis_step,
                        getattr(_pf_info, "fetch_cost", ""),
                        getattr(_pf_info, "compute_cost", ""),
                        executor="local", source="local",
                        entity_type=entity_type, slug=getattr(entity, "slug", ""), resource=entity,
                    ) as _pf_observed:
                        try:
                            output = run_prefect_step(
                                entity_type, entity.slug, step.re_analysis_step,
                                _pf_kwargs, dispatch_info=_pf_dispatch, **_pf_extra,
                            )
                        finally:
                            if _pf_ref:
                                credential_handoff.revoke(_pf_ref)
                    _pf_engine = _pf_dispatch.get("engine", "local")
                    _pf_dispatch_failed = _pf_dispatch.get("dispatch_failed", "")
                    _pf_flow_run_id = _pf_dispatch.get("flow_run_id", "")
                    _pf_wait_ms = round(_pf_observed[0].elapsed * 1000.0, 1) if _pf_observed else None
                    _pf_in_process = bool(_pf_dispatch.get("in_process_flow"))
                    if _pf_flow_run_id or _pf_in_process:
                        # TR-21 (Architect ruling 2026-11-15): the flow run's WORK row was written by the flow
                        # (executor=prefect, its flow_run_id). What was measured here is the wait, dispatch to
                        # terminal state, not the work: it goes to the report and the log as dispatch_wait_ms, never
                        # into step_runs (that double-counted every Prefect step's cost).
                        log.info("Prefect step %s: flow run %s, dispatch_wait_ms=%s", step.re_analysis_step,
                                 _pf_flow_run_id, _pf_wait_ms)
                    else:
                        # No flow run exists: the step ran locally (the TR-20 fallback), so this row is its work.
                        if _pf_observed:
                            _pf_observed[0].executor = _pf_engine
                            _pf_observed[0].source = _pf_engine
                            _pf_observed[0].executor_ref = ""
                            _pf_observed[0].flow_run_id = ""
                            _pf_observed[0].dispatch_failed = _pf_dispatch_failed
                            if _pf_dispatch_failed:
                                # R1 (TR-11 F-AB-3): a fallback's placement, beside dispatch_failed.
                                _pf_observed[0].placement = step_cost_observer.fallback_placement(
                                    _pf_dispatch_failed)
                        self._record_cost(_pf_observed, entity_type, slug, output, surveyed_at)
                    _stamp_definition_provenance(output)
                    step_outputs.append(output)
                    _pf_report_entry = {
                        "step": step.qualified_name, "re_analysis_step": _step_key(step),
                        "status": "ok", "engine": _pf_engine,
                        # R1 (TR-11 F-AB-3): where it actually ran.
                        "placement": (step_dispatch_policy.WORKER if _pf_flow_run_id and not _pf_in_process
                                      else step_dispatch_policy.IN_PROCESS if _pf_in_process
                                      else step_cost_observer.fallback_placement(_pf_dispatch_failed)
                                      if _pf_dispatch_failed else step_dispatch_policy.IN_PROCESS),
                    }
                    if _pf_flow_run_id or _pf_in_process:
                        _pf_report_entry["flow_run_id"] = _pf_flow_run_id
                        _pf_report_entry["dispatch_wait_ms"] = _pf_wait_ms
                        if not _pf_flow_run_id:
                            _pf_report_entry["detail"] = ("ran as an in-process Prefect flow; Prefect returned no "
                                                          "flow run id")
                    if _pf_dispatch_failed:
                        # The pane-line contract (app.js's survey launch/status
                        # code): a run that fell back reads "ran locally:
                        # Prefect dispatch failed — <reason>", not "ok" with no
                        # trace that Prefect was even asked.
                        _pf_report_entry["detail"] = (
                            f"ran locally: Prefect dispatch failed — {_pf_dispatch_failed}"
                        )
                    steps_report.append(_pf_report_entry)
                    produced_guard[_step_key(step)] = output.get("guard") if isinstance(output, dict) else None
                except PrefectFlowRunCancelled as exc:
                    # Distinct from a generic failure — this is the user
                    # actually stopping the survey (via the Admin "⚡ Prefect"
                    # panel's Cancel button), not something breaking. Surfaced
                    # as its own status so the activity log reads "cancelled",
                    # not "error", for what was a deliberate action.
                    msg = f"Prefect step '{step.re_analysis_step}' was cancelled: {exc}"
                    log.info(msg)
                    # Do NOT add to errors — a cancelled step is not an error.
                    # The cancellation message stays in the run's detail for
                    # audit, but it doesn't count as an error.
                    cancelled_count += 1
                    steps_report.append({
                        "step": step.qualified_name, "re_analysis_step": _step_key(step),
                        "status": "cancelled", "engine": "prefect",
                        "detail": msg,
                    })
                except PrefectFlowRunTimeout as exc:
                    # An honest error, never a pass: no output was produced, so
                    # no cost row and no findings are written for this step
                    # (both happen only after run_prefect_step returns), and the
                    # message carries the flow run id.
                    msg = f"Prefect step '{step.re_analysis_step}' failed: {exc}"
                    log.error(msg)
                    errors.append(msg)
                    steps_report.append({
                        "step": step.qualified_name, "re_analysis_step": _step_key(step),
                        "status": "error", "engine": "prefect",
                        "flow_run_id": exc.flow_run_id, "detail": str(exc),
                    })
                except Exception as exc:
                    msg = f"Prefect step '{step.re_analysis_step}' failed: {exc}"
                    log.exception(msg)
                    errors.append(msg)
                    _pf_err_entry = {"step": step.qualified_name, "re_analysis_step": _step_key(step),
                                     "status": "error", "engine": "prefect"}
                    _pf_fr = getattr(exc, "flow_run_id", "")
                    _pf_status = getattr(exc, "status", "")
                    if _pf_status:
                        # TR-20/21: the flow run's own outcome (failed, result_unreadable, mismatch, unknown). Nothing
                        # of it is published and no guard is produced, so conditional edges on it are not taken.
                        _pf_err_entry.update({
                            "flow_run_id": _pf_fr, "prefect_status": _pf_status, "detail": str(exc),
                            "guard": "not produced: steps conditional on this one are not run",
                        })
                    steps_report.append(_pf_err_entry)
            elif step.executes_at == "resource-explorer":
                runner = adapter.re_analysis_steps.get(step.re_analysis_step)
                if runner is None:
                    msg = (
                        f"Unknown re_analysis_step '{step.re_analysis_step}' in step "
                        f"{step.qualified_name} — {entity_type} adapter only knows: "
                        f"{sorted(adapter.re_analysis_steps)}"
                    )
                    log.error(msg)
                    errors.append(msg)
                    steps_report.append({"step": step.qualified_name, "re_analysis_step": _step_key(step), "status": "unknown_step"})
                    i += 1
                    continue
                # §17.1 — prerequisites, on the shared path.
                #
                # `step_preconditions.evaluate` had exactly ONE call site
                # before today (`SurveyOrchestrator.run`), so a step run
                # through a Survey Definition was never gated at all: the
                # database steps, whose chain §17.4 names as the reason this
                # slice exists, had no precondition mechanism reaching them.
                # This is deliberately the SAME resolver the orchestrator
                # calls, not a parallel one — the design's intent is one
                # mechanism, and two would drift the way the two guard
                # evaluations in this file already had to be kept in step.
                resolution = self._resolve_prerequisites(
                    adapter, entity_type, entity, step.re_analysis_step,
                    surveyed_at, runner_kwargs, steps_report, step_outputs,
                    errors, auto_ran, capability_consented,
                )
                if resolution is not None and not resolution.may_run:
                    entry = {
                        "step": step.qualified_name,
                        "re_analysis_step": _step_key(step),
                        "status": result_status.SKIPPED_BY_DESIGN,
                        "detail": resolution.reason,
                    }
                    if resolution.proposal is not None:
                        entry["proposal"] = resolution.proposal.as_dict()
                        proposals.append(resolution.proposal.as_dict())
                    log.info("Skipping %s — %s", step.qualified_name, resolution.reason)
                    steps_report.append(entry)
                    i += 1
                    continue
                info = self._step_info(adapter, step.re_analysis_step)
                try:
                    # The process step's (or engine action's) request parameters: only those the step
                    # declares reach its runner (step_parameters.py); a declared one that does not parse
                    # refuses the step here, through the error path below, rather than running it with
                    # defaults that look like what was asked for.
                    from resource_explorer.surveyors.step_parameters import coerce_step_parameters

                    checked = coerce_step_parameters(getattr(info, "parameters", None) or {},
                                                     step.request_parameters or {})
                    checked.raise_if_invalid(step.re_analysis_step)
                    step_kwargs = {**runner_kwargs, **checked.accepted}
                    with step_cost_observer.observe(
                        step.re_analysis_step,
                        getattr(info, "fetch_cost", ""),
                        getattr(info, "compute_cost", ""),
                        executor="local", source="local",
                        # Carries §17.1's attribution when this whole run IS
                        # an accepted prerequisite proposal — otherwise the
                        # accepted chain's cost lands on the board with no
                        # trace of the question that caused it, which is the
                        # one thing `demanded_by` exists to prevent.
                        demanded_by=demanded_by,
                        entity_type=entity_type, slug=getattr(entity, "slug", ""), resource=entity,
                    ) as observed:
                        output = runner(entity, self.registry, **step_kwargs)
                    declined = output.get("skipped_by_design") if isinstance(output, dict) else None
                    if declined:
                        # The step looked and had nothing it could be asked to do (run_quality_checks with no
                        # accepted check). That is a refusal with a sentence, the same entry a precondition makes,
                        # not a step that ran and found nothing: its output is not a result, so it feeds no
                        # publish and the run ends survey-invalid, never as an empty completed report.
                        log.info("Skipping %s — %s", step.qualified_name, declined)
                        steps_report.append({
                            "step": step.qualified_name, "re_analysis_step": _step_key(step),
                            "status": result_status.SKIPPED_BY_DESIGN, "detail": str(declined),
                            "declined_by_step": True,
                            # The step's own short word for the run's one line ("done by Egeria"), when it has one.
                            **({"word": str(output["skipped_word"])} if output.get("skipped_word") else {}),
                        })
                        i += 1
                        continue
                    self._record_cost(observed, entity_type, slug, output, surveyed_at)
                    _stamp_definition_provenance(output)
                    step_outputs.append(output)
                    ok_entry = {"step": step.qualified_name,
                                "re_analysis_step": _step_key(step), "status": "ok"}
                    if step.request_parameters:
                        ok_entry["request_parameters"] = checked.summary()
                    # "Run partially AND SAY SO" (REPLY-DATABASE-CREDENTIAL-
                    # CAPABILITY-VISIBILITY.md §7.1). An advisory proposal
                    # does not stop the step — see `Proposal.advisory` — but
                    # the run must not then come back indistinguishable from
                    # one made with a credential that could see everything.
                    # Without this the step reports plain "ok" and the whole
                    # gate is invisible on every unattended path.
                    if (resolution is not None and resolution.proposal is not None
                            and resolution.proposal.advisory):
                        ok_entry["capability"] = resolution.proposal.as_dict()
                    if isinstance(output, dict) and output.get("words"):
                        ok_entry["detail"] = str(output["words"])  # what the step did, in words (a step that found nothing says so)
                    steps_report.append(ok_entry)
                    produced_guard[_step_key(step)] = output.get("guard") if isinstance(output, dict) else None
                except Exception as exc:
                    msg = f"RE step '{step.re_analysis_step}' failed: {exc}"
                    log.exception(msg)
                    errors.append(msg)
                    steps_report.append({"step": step.qualified_name, "re_analysis_step": _step_key(step), "status": "error",
                                         "detail": str(exc)})
            elif step.executes_at in adapter.other_engine_handlers:
                handler = adapter.other_engine_handlers[step.executes_at]
                try:
                    outcome = handler(entity, self.registry, step, **runner_kwargs)
                    # Handlers that only trigger-and-forget (no waiting, e.g. an
                    # engine with no synchronous result to read back yet) return
                    # a dict with no "status" key, which keeps the historic
                    # "triggered" wording rather than implying completion.
                    # Handlers that wait for a real terminal result (e.g.
                    # database/filesystem's _trigger_egeria_native_survey, which
                    # polls to completion and reads back real annotations via
                    # egeria_async_survey_result.py) set status="ok" themselves —
                    # reported here as-is instead of overwritten, so a genuinely
                    # completed step is never misreported as merely "triggered".
                    status = outcome.get("status", "triggered") if isinstance(outcome, dict) else "triggered"
                    if isinstance(outcome, dict):
                        _stamp_definition_provenance(outcome)
                        if status in ("failed", "error"):
                            # A failed step's output is NOT a measurement: it
                            # never feeds the publish step (false-zero hotfix,
                            # 2026-09-30), and its real error text reaches the
                            # run's `errors` instead of staying buried in the
                            # step's detail.
                            for e in (outcome.get("errors") or [f"step '{step.qualified_name}' failed"]):
                                errors.append(f"Step '{step.re_analysis_step}' failed: {e}")
                        else:
                            step_outputs.append(outcome)
                    # `detail` feeds a json.dumps() call below (the activity-log
                    # summary), so it must stay JSON-safe — outcome's own
                    # "annotations" key (when present) carries real Annotation
                    # dataclass instances, not plain dicts, so it is summarized
                    # as a count here rather than embedded whole. The instances
                    # themselves still flow to publish() via step_outputs above.
                    detail = None
                    if isinstance(outcome, dict):
                        detail = {k: v for k, v in outcome.items() if k != "annotations"}
                        if "annotations" in outcome:
                            detail["annotation_count"] = len(outcome["annotations"] or [])
                    # `source` — which engine's numbers these actually are
                    # ("egeria" / "egeria-custom" / "custom" / "error", the
                    # egeria-adaptive handler's vocabulary — see
                    # database/survey_definition_adapter.py's
                    # `_run_egeria_adaptive`) — is promoted to a top-level
                    # field on the step's own steps_report entry, not left
                    # nested only inside `detail`. This is what makes a run's
                    # provenance visible in the run report itself rather than
                    # only in the handler's own return value: before this, a
                    # step's engine was directly observable but WHICH of
                    # several strategies an adaptive handler actually took
                    # was not, without reading raw `detail`.
                    entry = {"step": step.qualified_name, "re_analysis_step": _step_key(step), "status": status}
                    if isinstance(outcome, dict) and "source" in outcome:
                        entry["source"] = outcome["source"]
                    if detail is not None:
                        entry["detail"] = detail
                    steps_report.append(entry)
                    if isinstance(outcome, dict):
                        produced_guard[_step_key(step)] = outcome.get("guard")
                except Exception as exc:
                    msg = f"Failed to trigger {step.executes_at} for step '{step.qualified_name}': {exc}"
                    log.exception(msg)
                    errors.append(msg)
                    steps_report.append({"step": step.qualified_name, "re_analysis_step": _step_key(step), "status": "error"})
            elif step.executes_at == "egeria":
                # Real, live-reported gap (2026-08-24 — "closing the stub"):
                # this used to log.info and move on with no entry in `errors`
                # at all, so a mixed Survey whose Egeria-native step has no
                # registered other_engine_handlers reported "Survey
                # Definition run complete" — a silent lie, not a warning.
                # RE's own client-side step-walk is the only thing driving
                # execution today (per docs/unified-survey-execution-model-
                # plan.md's D1/D8 — Egeria's MAS doesn't independently create
                # Engine Actions for any step type yet), so a step that lands
                # here genuinely never runs anywhere, not "runs elsewhere
                # without RE watching." That's a real failure of this run's
                # completeness, not a benign no-op — now counted in `errors`
                # accordingly, distinct wording from an actual step
                # exception so it reads as "never executed," not "broke."
                msg = (
                    f"Step {step.qualified_name} was not executed: executes_at=egeria but no "
                    f"other_engine_handlers['egeria'] is registered for entity_type={entity_type!r} "
                    "(see database/survey_definition_adapter.py's _trigger_egeria_native_survey "
                    "for the pattern to add one)"
                )
                log.warning(msg)
                errors.append(msg)
                steps_report.append({"step": step.qualified_name, "re_analysis_step": _step_key(step), "status": "not_executed_no_egeria_handler"})
            else:
                msg = (
                    f"Skipping step {step.qualified_name}: unrecognized executes_at="
                    f"{step.executes_at!r} (recognized values are 'resource-explorer', "
                    "'prefect', 'egeria', and any key an adapter registers in its own "
                    "other_engine_handlers — e.g. 'egeria-adaptive' for database/"
                    "filesystem, see EXECUTION-MODES-HYBRID-CLARIFICATION.md)"
                )
                log.warning(msg)
                errors.append(msg)
                steps_report.append({"step": step.qualified_name, "re_analysis_step": _step_key(step), "status": "unrecognized_engine"})

            i += 1

        # Gated on the resource actually having an assigned Egeria Project — this
        # used to publish unconditionally for any repo a Survey Definition ran
        # against, decided-in-Egeria or not (confirmed live 2026-08-27, alongside
        # egeria.py's manual-publish route, which HAS always gated this). Findings
        # are stored locally either way; only the automatic Egeria write is
        # skipped for an unassigned resource. Manual publish is still available
        # to catalog an unassigned resource explicitly, or to re-publish.
        report_guid = ""
        publish_run_id = ""
        nothing_published = ""
        published: bool | str = False
        publish_waiting = ""
        from resource_explorer.private_publish import PrivateAwaitsOwner, record_waiting

        refusal = ""
        publish_error = ""
        not_recorded = ""
        declined = ""
        sign_in_expired = ""
        sign_in_expired_partial = False
        # A caller-supplied `publisher` (the engine host, E4) IS the decision to publish: Egeria dispatched the
        # work and expects its report. It replaces the adapter's publish, and the run's publish words below
        # follow its proof (the report GUID it returns, or the error it raises) like any other publish.
        publish_chosen = publisher is not None or bool(self.registry.has_assigned_egeria_project(entity_type, slug))
        publish_fn = publisher or adapter.publish
        #: What the run's QualityAnnotations did in Egeria ({"built", "landed"}), when the publish carried any.
        quality_proof: dict = {}
        # Ruling 5: counts moved on more than the configured share of the tables this publish measured. The card draws
        # its link to the change-rates analysis from this, never from the sentence.
        is_written_live = False
        if step_outputs and publish_chosen and publisher is None:
            # Brief Z2: the requester must be allowed to publish this resource, re-checked right before the write.
            from resource_explorer.workflows.curate import person_write_refusal

            refusal = person_write_refusal(self.registry, entity_type, slug)
            if refusal and entity_type == "database":
                refusal = safe_publish_text(refusal, self._run_secrets(entity, runner_kwargs))
            if refusal:
                errors.append(f"Not published to Egeria: {refusal}")
        if step_outputs and not refusal and publish_chosen:
            # Same per-run choice run_analysis() honours (project owner,
            # 2026-09-13) — "wait"/"background" from the caller override
            # RunsConfig.publish_inline for this run only; not asked (None,
            # every pre-existing caller) falls back to the config default,
            # same three states (True/False/"queued"), no unconditional True.
            from resource_explorer.config import get_config

            if publish == "background":
                defer_drain = True
            elif publish == "wait":
                defer_drain = False
            else:
                defer_drain = not get_config().runs.publish_inline
            # Defensive signature check, same pattern this module's own
            # get_analysis_results route already uses for an optional
            # reader parameter: an adapter.publish that predates this choice
            # (a test double standing in a plain 4-arg function, or a
            # not-yet-updated resource type) does not accept defer_drain —
            # calling it with an unexpected kwarg would raise, for a run that
            # never asked to change behaviour.
            import inspect

            publish_kwargs = {}
            params = inspect.signature(publish_fn).parameters
            if "defer_drain" in params:
                publish_kwargs["defer_drain"] = defer_drain
            publish_out: dict = {}
            if "publish_out" in params:
                publish_kwargs["publish_out"] = publish_out
            try:
                # A run a person pressed publishes AS them (their session, held in memory for the run: `presser_hold`);
                # every other run keeps the identity it had. With the presser's session gone this raises before
                # anything is written, and is never retried as the service account.
                with presser_hold.publishing_as_presser():
                    report_guid = publish_fn(
                        entity, step_outputs, surveyed_at, self.registry, **publish_kwargs,
                    )
                quality_proof = publish_out.get("quality") or {}
                if "publish_run_id" in publish_out:
                    # The publisher said what it did: queued unless its read-back landed before it returned; with
                    # no run id nothing was queued (no annotations), so there is nothing to publish, not "published".
                    publish_run_id = publish_out.get("publish_run_id") or ""
                    if not publish_run_id:
                        published = None
                        nothing_published = NOTHING_TO_PUBLISH
                    else:
                        published = True if publish_out.get("read_back") else "queued"
                else:
                    published = "queued" if (defer_drain and "defer_drain" in publish_kwargs) else True
            except presser_hold.PresserSignInExpired as exc:
                # Not a failed run and not an error: the measuring is done and kept; only the Egeria write is
                # waiting for the person to press Publish on the card. Nothing was written, as anyone.
                sign_in_expired = str(exc)
            except PrivateAwaitsOwner as exc:
                # Waiting, not failed (2026-10-13 review): only the private investigation's owner can publish it.
                # Nothing was written; said in `publish_waiting`, recorded once per (resource, run), not an error.
                publish_waiting = str(exc)
                record_waiting(self.registry, exc, run_key=f"{process_qn} · {surveyed_at}", source="survey definition")
            except NothingToPublish as exc:
                # The caller's publisher read the output and decided there is no report to write: said, not failed.
                declined = str(exc) or "the publisher had nothing to write"
            except PublishedNotRecorded as exc:
                # Egeria has the report; only RE's own record of it failed.
                report_guid, published = exc.report_guid, True
                not_recorded = safe_publish_text(str(exc), self._run_secrets(entity, runner_kwargs))
                log.warning("published %s to Egeria (%s) but could not record it: %s",
                            slug, report_guid, not_recorded)
                errors.append(f"Published to Egeria ({report_guid}) but not recorded locally: {not_recorded}")
            except Exception as exc:
                if presser_hold.expired_during_publish(exc):
                    # The presser's token aged out DURING the publish: the same words as a missing session, not
                    # "publish failed". Some writes may already have been made as them; the run detail says so.
                    sign_in_expired = presser_hold.SIGN_IN_EXPIRED_WORDS
                    sign_in_expired_partial = True
                elif entity_type == "database":
                    publish_error = safe_publish_text(
                        str(exc) or type(exc).__name__, self._run_secrets(entity, runner_kwargs))
                    log.error("Failed to publish results to Egeria: %s", publish_error)
                    errors.append(f"Failed to publish results to Egeria: {publish_error}")
                else:
                    log.exception("Failed to publish results to Egeria")
                    errors.append(f"Failed to publish results to Egeria: {exc}")
        # Backlog 7f.8: a database run says what happened to its publish as one
        # word, from the variables above. Database only: a filesystem step
        # already carries its own `publish_state` (its adaptive step publishes),
        # and a second, run-level word could contradict it.
        publish_state = nothing_published
        if entity_type == "database":
            # The variable parts (refusal, error, not_recorded) were masked on
            # the way in; masking the run's passwords over the WHOLE word would
            # corrupt the fixed vocabulary when a short password is a substring
            # of it ("e" in "published to Egeria"). Shape scrub + bound only.
            publish_state = safe_publish_text(run_publish_state(
                chosen=publish_chosen, had_outputs=bool(step_outputs), refusal=refusal,
                published=published, report_guid=report_guid, error=publish_error,
                not_recorded=not_recorded, declined=declined,
            ))
            # The stored flag agrees with the proof: no report guid, not published.
            published = bool(report_guid)
            if quality_proof and report_guid:
                # The quality steps' words come from a READ of the report by GUID, never from the press and never
                # from the GUIDs the creates returned: "N of M annotations in Egeria", N counted from the report's
                # own reportedAnnotations against the M this publish sent. The stored flag and the words are
                # derived from that one read-back, so they cannot disagree.
                built, landed = quality_proof.get("built"), quality_proof.get("landed")
                counted = landed is not None and built is not None
                words = (f"{landed} of {built} annotations in Egeria" if counted
                         else "annotations in Egeria could not be counted")
                all_landed = counted and landed == built and built > 0
                from resource_explorer.surveyors.database.egeria_database_surveyor import element_link_words

                link_words = element_link_words(quality_proof.get("links"))
                if link_words:
                    words += f" · {link_words}"
                # The value profile's line, from its proof rows only: "N measures published · M changed since
                # <time>: C counts moved · S shape changed · K re-used · J no longer measured" (profile publish
                # reshape), and the written-live words past the configured share of tables (ruling 5).
                from resource_explorer.config import get_config
                from resource_explorer.surveyors.database.quality.profile_publish import (
                    profile_publish_words,
                    written_live,
                )

                live_share = get_config().value_profile.live_write_table_share
                profile_words = profile_publish_words(quality_proof.get("profile"), live_share)
                is_written_live = written_live(quality_proof.get("profile"), live_share)
                if profile_words:
                    words += f" · {profile_words}"
                governance = quality_proof.get("governance") or {}
                from resource_explorer.egeria_identity import ownership_words

                owner_words = ownership_words(governance) if governance else ""
                if owner_words:
                    words += f" · {owner_words} on the report"
                if all_landed:
                    publish_state = safe_publish_text(f"{publish_state} · {words}")
                else:
                    publish_state = safe_publish_text(f"{PUBLISH_FAILED} · {words}")
                    errors.append(f"Annotations did not all reach Egeria: {words}")
                published = bool(all_landed)

        if sign_in_expired:
            # The word follows the proof: no report, nothing written. It replaces whatever the branch above chose
            # (a database run's "publish failed · Egeria returned no report" would be a false account of this).
            publish_state, published = sign_in_expired, False
        publish_note = presser_hold.PARTIAL_WRITE_NOTE if sign_in_expired_partial else ""
        # Proof on screen: who Egeria says created the report, from ONE read of it by GUID, made as the presser (inside
        # `publishing_as_presser`, so a zone-restricted report is readable), never from the identity this code believes
        # it published as. '' = could not read: the card says "creator not read", not "as nobody".
        published_as = presser_hold.read_published_by_presser(report_guid) if report_guid else ""

        # Parity G2 (PI-016/PI-018): say which source answered each step, and
        # for a credential override say which steps ran as that user; then
        # keep the run's own password out of every string it is about to
        # store or return (a driver error can echo the password it was given).
        _annotate_step_provenance(
            steps_report, survey_def, runner_kwargs.get("db_user") or "", credential_scope)
        _secret = _redactable(runner_kwargs.get("db_pwd"), credential_scope)
        if _secret:
            from resource_explorer.secret_redaction import scrub

            steps_report[:] = scrub(steps_report, _secret)
            errors[:] = scrub(errors, _secret)
            # publish_state: its variable parts were masked with this password already.

        # Record that this Survey Definition ran.
        #
        # It never did. The executor has carried zero log_survey calls since it
        # was written, so a Survey Definition could run any number of times and
        # its card still read "Never run" — get_survey_definition_last_activity
        # looks for an activity row of operation 'survey' keyed on
        # `survey_definition_ref`, and nothing wrote one. The card was reporting
        # the activity log accurately; the log was empty.
        #
        # The ref is what makes the row attributable to THIS definition rather
        # than to the repo generally.
        try:
            # TR-93: the STATUS follows the cancelled-steps rule (a cancelled step is not an error; with no step completed the
            # run is `cancelled`). The WORDS stay the step breakdown this row always carried ("3 steps: 2 ran, 1 skipped by
            # design"); only a cancelled run adds that nothing was measured.
            from resource_explorer.workflows.survey_definition import (
                _status_and_summary_for_cancelled_steps,
            )

            status, _ = _status_and_summary_for_cancelled_steps(errors, cancelled_count, steps_report)
            summary = f"{survey_def.display_name}: {steps_summary(steps_report, errors)}"
            if status == "cancelled":
                summary += ", nothing measured"
            behind = behind_words(survey_def)
            if behind:
                summary += f" · {behind}"
            survey_entry = log_survey(
                self.registry, entity_type, slug,
                getattr(entity, "display_name", "") or slug,
                getattr(entity, "github_url", "") or "",
                intent="discovery",
                status=status,
                summary=summary,
                detail=json.dumps({
                    "survey_definition_ref": process_qn,
                    "process_guid": process_guid,
                    # W55: the stage a per-card Run → was pressed on, beside the declared intent above.
                    **({"pressed_on": PRESSED_ON.get()} if PRESSED_ON.get() else {}),
                    "steps": steps_report,
                    "errors": errors,
                    "published": published,
                    **({"publish_waiting": publish_waiting} if publish_waiting else {}),
                    "egeria_report_guid": report_guid,
                    **({"published_as": published_as} if published_as else {}),
                    **({"publish_note": publish_note} if publish_note else {}),
                    **({"publish_state": publish_state} if publish_state else {}),
                    **({"written_live": WRITTEN_LIVE_LINK} if is_written_live else {}),
                    # Whole-definition Prefect default (2026-09-28) — the
                    # /next pane's launchSurvey() status line names this
                    # directly, success or fallback, so a default run's
                    # engine choice is never invisible.
                    "engine_note": engine_note,
                }),
            )
            if publish_run_id and survey_entry:
                # The run's publish word is read from that run's proof rows (registry.publish_proofs), and the
                # drain flips `published` on this row once the run is read back.
                self.registry.tag_activity_publish_run(survey_entry, publish_run_id)
            run_recorded = True
        except Exception as exc:
            # A survey that ran must not report failure because its bookkeeping
            # failed — but the caller has to be able to tell. Returned as a
            # field, not just logged: a silent miss here is precisely what
            # produced "Never run", and a second silent miss would look
            # identical to the first.
            run_recorded = False
            log.warning("could not record the survey run for %s: %s", process_qn, exc)

        return {
            "source": "survey-definition",
            "entity_type": entity_type,
            "slug": slug,
            "process_guid": process_guid,
            "process_qualified_name": process_qn,
            "surveyed_at": surveyed_at,
            "steps": steps_report,
            "errors": errors,
            # Count of steps that were cancelled (separate from errors).
            # A run with only cancelled steps has cancelled_count > 0 but errors = [].
            "cancelled_count": cancelled_count,
            # §17.1 — chains awaiting consent, and prerequisites this run took
            # on itself. Returned rather than only logged: a proposal nobody
            # can see is a skip with extra words, and "run it?" has to be
            # offerable from the response the UI already has.
            "proposals": proposals,
            "auto_ran_steps": sorted(auto_ran),
            "egeria_report_guid": report_guid,
            **({"published_as": published_as} if published_as else {}),
            **({"publish_note": publish_note} if publish_note else {}),
            "engine_note": engine_note,
            "published": published,
            **({"publish_waiting": publish_waiting} if publish_waiting else {}),
            **({"publish_state": publish_state} if publish_state else {}),
            **({"written_live": WRITTEN_LIVE_LINK} if is_written_live else {}),
            # False when the run happened but could not be written to the
            # activity log — the card will say "Never run" and be wrong.
            "run_recorded": run_recorded,
        }

    # ── §17.1: prerequisites, shared across every resource type ──────────
    def _any_step_needs_prerequisites(self, adapter, entity, survey_def,
                                      surveyed_at: str) -> bool:
        """Whether §17.1 has anything to say about this definition. Runs nothing.

        **This is a GAP being contained, and it is worth saying so plainly.**
        Design §17.1 states that "on the Prefect path this is task
        dependencies and Prefect renders the chain itself". Checked against
        the code (2026-09-23) that is **not true today**:
        `survey_execution_plan.build_plan` builds Prefect's task graph from
        the definition's authored `Link Next Process Step` edges and their
        guards — the graph an author drew. It has never read
        `requires_context`, and `PRODUCES` did not exist until this change, so
        a Prefect-orchestrated definition would dispatch a step whose stored
        input is absent, exactly as the local loop did before
        `step_preconditions` was written. The design's sentence describes
        where the mechanism BELONGS, not where it is.

        Rather than build a second resolver inside the Prefect flow — the
        thing §17.1 is explicit about not wanting — this keeps one resolver
        and routes a definition that needs it down the local loop, which
        handles all three outcomes (auto-run, proposal, skip) correctly and
        still calls `run_prefect_step` per step where `executes_at` asks for
        it. A definition with nothing to resolve, which is every definition
        that exists today, goes to Prefect unchanged.

        The real fix is for the plan builder to fold `PRODUCES` edges into the
        task graph, so Prefect renders the prerequisite chain the way the
        design describes. That is a change to `survey_execution_plan` and to
        the flow, and it is a slice of its own.
        """
        provider = getattr(adapter, "step_registry", None)
        if provider is None:
            return False
        try:
            registry_map = provider() or {}
        except Exception:  # pragma: no cover - provider guard
            return False
        from resource_explorer.surveyors import prerequisite_resolver

        for step in survey_def.steps:
            key = getattr(step, "re_analysis_step", "") or ""
            if not registry_map.get(key):
                continue
            try:
                if prerequisite_resolver.resolve(
                    self.registry, entity, key, registry_map,
                    surveyed_at=surveyed_at,
                ).status != prerequisite_resolver.SATISFIED:
                    return True
            except prerequisite_resolver.PrerequisiteCycleError:
                # A declaration bug. Take the local loop, where it will be
                # raised at dispatch with the step it belongs to, rather than
                # silently handing the definition to Prefect as if nothing
                # were wrong.
                return True
        return False

    @staticmethod
    def _step_info(adapter, step_key: str):
        """This step's declared costs/preconditions/PRODUCES, or None when its
        resource type has not declared a step registry. None is honest: a type
        with no declarations has no preconditions to check and no tier to
        compare against, and every step of it dispatches exactly as it did
        before §17.1 existed."""
        provider = getattr(adapter, "step_registry", None)
        if provider is None:
            return None
        try:
            return (provider() or {}).get(step_key)
        except Exception as exc:  # pragma: no cover - provider guard
            log.debug("could not read the step registry: %s", exc)
            return None

    def _resolve_prerequisites(
        self, adapter, entity_type: str, entity, step_key: str,
        surveyed_at: str, runner_kwargs: dict, steps_report: list,
        step_outputs: list, errors: list, auto_ran: set,
        capability_consented: bool = False,
    ):
        """Resolve, auto-run what the budget covers, and return the (re-checked)
        Resolution. None when this resource type declares no step registry.

        The re-check after an auto-run is not defensive noise: a producer that
        ran and legitimately found nothing leaves the precondition still unmet
        (CLAUDE.md's Gradle/BOM case, where `repo_manifest_parse` recovers 216
        coordinates and zero versions), and the demanding step must then be
        skipped with a reason rather than dispatched because a producer
        "succeeded".
        """
        provider = getattr(adapter, "step_registry", None)
        if provider is None:
            return None
        try:
            registry_map = provider() or {}
        except Exception as exc:  # pragma: no cover - provider guard
            log.debug("could not read the step registry: %s", exc)
            return None

        from resource_explorer.surveyors import prerequisite_resolver

        def _resolve():
            return prerequisite_resolver.resolve(
                self.registry, entity, step_key, registry_map,
                surveyed_at=surveyed_at, already_ran=auto_ran,
                capability_consented=capability_consented,
            )

        resolution = _resolve()
        for producer in resolution.auto_run:
            self._auto_run_producer(
                adapter, entity_type, entity, producer, step_key, resolution,
                surveyed_at, runner_kwargs, steps_report, step_outputs, errors)
            auto_ran.add(producer)
        if resolution.auto_run:
            resolution = _resolve()
        return resolution

    def _auto_run_producer(
        self, adapter, entity_type: str, entity, producer: str,
        demanding_step: str, resolution, surveyed_at: str, runner_kwargs: dict,
        steps_report: list, step_outputs: list, errors: list,
    ) -> None:
        """Run one prerequisite and record that it happened (§17.1 condition 3).

        Three records, because an auto-run is a result and not an omission:
        its own entry in `steps_report` carrying `demanded_by`, an activity-log
        entry (CLAUDE.md rule 16), and a `step_runs` row whose `demanded_by`
        attributes the cost to the step that asked for it as well as to the
        step that paid it.
        """
        runner = adapter.re_analysis_steps.get(producer)
        precondition = (resolution.proposal.preconditions[0]
                        if resolution.proposal and resolution.proposal.preconditions
                        else (resolution.dead_ends[0] if resolution.dead_ends else ""))
        why = (f"ran {producer} because {demanding_step} required "
               f"{precondition or 'its stored output'}")
        if runner is None:
            msg = (f"prerequisite {producer!r} for {demanding_step!r} is declared but "
                   f"the {entity_type} adapter has no runner for it")
            log.error(msg)
            errors.append(msg)
            return
        info = self._step_info(adapter, producer)
        output = None
        try:
            with step_cost_observer.observe(
                producer, getattr(info, "fetch_cost", ""),
                getattr(info, "compute_cost", ""),
                executor="local", source="local", demanded_by=demanding_step,
                entity_type=entity_type, slug=getattr(entity, "slug", ""), resource=entity,
            ) as observed:
                output = runner(entity, self.registry, **runner_kwargs)
            self._record_cost(observed, entity_type, entity.slug, output, surveyed_at)
        except Exception as exc:
            # Reported, not raised: the demanding step's precondition is then
            # simply still unmet, which the re-check sees, and it is skipped
            # with a reason — the outcome it would have had anyway.
            msg = f"prerequisite step '{producer}' failed: {exc}"
            log.exception(msg)
            errors.append(msg)
            steps_report.append({
                "step": producer, "re_analysis_step": producer, "status": "error",
                "detail": msg, "demanded_by": demanding_step, "auto_run": True,
            })
            return
        if isinstance(output, dict):
            step_outputs.append(output)
        steps_report.append({
            "step": producer, "re_analysis_step": producer, "status": "ok",
            "auto_run": True, "demanded_by": demanding_step, "detail": why,
        })
        log.info("%s", why)
        try:
            log_survey(
                self.registry, entity_type, entity.slug,
                getattr(entity, "display_name", "") or entity.slug,
                getattr(entity, "github_url", "") or "",
                intent="analysis", status="ok", summary=why,
                detail=json.dumps({"prerequisite_auto_run": producer,
                                   "demanded_by": demanding_step,
                                   "precondition": precondition}),
            )
        except Exception as exc:
            log.warning("could not log the prerequisite auto-run: %s", exc)

    def _record_cost(self, observed, entity_type: str, slug: str, output,
                     surveyed_at: str) -> None:
        """Attach what the step produced, then persist the vector.

        Yield is attached BEFORE the disagreement is judged, for the reason
        `step_cost_observer` states at length: a duration taken while the
        thing being measured was not happening is not evidence about a
        declaration.
        """
        if not observed:
            return
        obs = observed[0]
        annotations = (output or {}).get("annotations") if isinstance(output, dict) else None
        obs.annotations, obs.outcomes = step_cost_observer.describe_work(annotations)
        obs.disagreement = step_cost_observer._disagreement(obs)
        # The runner's own run knows which commit it read (SurveyOrchestrator); absent = read no code.
        commit = output.get("survey_commit_sha") if isinstance(output, dict) else None
        step_cost_observer.record(self.registry, slug, obs, surveyed_at,
                                  entity_type=entity_type, survey_commit_sha=commit)

    def run_synthetic_step(
        self,
        entity_type: str,
        slug: str,
        re_analysis_step: str,
        executes_at: str,
        display_name: str | None = None,
        publish: str | None = None,
        engine_override: str | None = None,
        demanded_by: str = "",
        capability_consented: bool = False,
        publisher: Callable | None = None,
        credential_scope: str = "",
        request_parameters: dict | None = None,
        **runner_kwargs: Any,
    ) -> dict:
        """Run ONE step through the same dispatch loop `run()` uses, without
        first fetching (or authoring) a real Egeria-hosted Survey Definition
        process — a one-step, in-process-only `SurveyDefinition`/`SurveyStep`
        pair, never written to or read from Egeria.

        Built for the `egeria-adaptive` fold-in
        (docs/design-notes/EXECUTION-MODES-HYBRID-CLARIFICATION.md): the
        web/CLI "survey this database/filesystem" routes used to call
        `HybridDatabaseSurveyor`/`run_hybrid_filesystem_survey` directly,
        bypassing `executes_at` routing entirely. They now build a synthetic
        single-step definition tagged `executes_at="egeria-adaptive"` and run
        it through here, so the strategy-selector logic lives in
        `other_engine_handlers["egeria-adaptive"]` like any other engine, and
        its `source` provenance is visible in `steps_report` the same way a
        real Survey Definition's steps are — one mechanism, not two.

        `executes_at` is deliberately a parameter rather than hardcoded to
        "egeria-adaptive": this is a general "run a single ad hoc step
        through the executor" primitive, and a future caller wanting
        "resource-explorer" or "egeria" for one step needs no separate
        method.

        `publisher`, when given, replaces the adapter's publish for this run, with the same signature
        `(entity, step_outputs, surveyed_at, registry) -> report_guid`, and is always attempted when a step
        produced output (the engine host, E4: Egeria dispatched the work and expects its report). The run's
        `published`/`egeria_report_guid`/`publish_state` then follow what it returned or raised.
        """
        from resource_explorer.surveyors.survey_definition_reader import (
            SurveyDefinition,
            SurveyStep,
        )

        adapter = get_adapter(entity_type)
        entity = adapter.get_entity(self.registry, slug)
        if entity is None:
            raise SurveyDefinitionExecutorError(
                f"{entity_type} '{slug}' not found in registry"
            )

        qualified_name = f"synthetic::{entity_type}::{slug}::{re_analysis_step}"
        step = SurveyStep(
            guid="",
            display_name=display_name or re_analysis_step,
            qualified_name=qualified_name,
            executes_at=executes_at,
            re_analysis_step=re_analysis_step,
            # The engine action's own request parameters (the engine host): the dispatch loop forwards those the
            # step declares, exactly as it does a real process step's.
            request_parameters=dict(request_parameters or {}),
            executor_present=request_parameters is not None,
        )
        survey_def = SurveyDefinition(
            process_guid="",
            display_name=display_name or re_analysis_step,
            qualified_name=qualified_name,
            supported_technology_type=None,
            steps=[step],
        )
        return self._execute(
            entity_type=entity_type,
            slug=slug,
            entity=entity,
            survey_def=survey_def,
            process_guid="",
            process_qn=survey_def.qualified_name,
            publish=publish,
            # Passed through rather than hardcoded to None (2026-09-23): an
            # accepted prerequisite proposal (§17.1) names
            # "resource-explorer", so the run the user consented to is the
            # run they were quoted a cost for, and is measured.
            engine_override=engine_override,
            runner_kwargs=runner_kwargs,
            demanded_by=demanded_by,
            # §7.1's first choice, carried from the user's "run it anyway".
            # Without it the re-resolve inside `_execute` would raise the very
            # shortfall the user just accepted and skip the step.
            capability_consented=capability_consented,
            publisher=publisher,
            # "this run" when `db_user`/`db_pwd` are a credential for this run only (the engine host's one-run
            # credential, DESIGN-COORDINATED-RUN-CREDENTIAL.md): the step's entry records `ran_as`, and the password is
            # kept out of every stored and logged string whatever its length (`_redactable`).
            credential_scope=credential_scope,
        )

    def _run_via_prefect(self, entity_type, entity, survey_def, runner_kwargs,
                         surveyed_at: str = "", credential_scope: str = ""):
        """(steps_report, step_outputs, errors) from one Prefect flow, or None.

        Returns None rather than raising when the plan cannot be built or
        Prefect cannot be reached, so an orchestration problem degrades to the
        local loop instead of failing a survey the loop could have run. The
        reason is logged — a silent fallback would make "Prefect ran this" and
        "Prefect was never reachable" look identical in the report.

        Only called when `_all_steps_prefect_runnable(survey_def)` is true —
        every step here runs through `run_surveyor_step_task`, the plain
        local-analysis-step runner, with no per-step engine check of its own.
        A step tagged `executes_at="egeria"` (or anything else that isn't
        "resource-explorer"/"prefect") has no business here; see that
        function's docstring for the live incident this guard fixes.

        Passes the adapter's step registry into `build_plan` so PRODUCES
        edges get folded into the Prefect task graph (§17.1's Prefect-side
        gap — see `survey_execution_plan._add_produces_edges`). Callers
        already route a definition with anything for the runtime resolver to
        actually DO (`_any_step_needs_prerequisites`) to the local loop
        instead of here, so what reaches this function is: definitions with
        no unmet precondition today, plus whatever this folding now corrects
        structurally at build time.

        `surveyed_at` (§E, 2026-09-27): the SAME per-run timestamp `run()`
        already stamps across the local loop's own steps — passed through so
        `step_cost_observer.record` (see `prefect/flows.py::run_planned_step_
        task`) writes this run's `step_runs` rows under it too. Before this,
        a whole-definition Prefect run wrote NO `step_runs` rows at all —
        `step_cost_observer.observe`/`record` were only ever called from this
        module's own local dispatch loop (lines ~660/732/1112), never from
        the Prefect flow — so the brief's own gate ("the Analysis-tier
        `step_runs` rows must appear") would have failed on a successful
        Prefect run exactly as it would have on the bare error this section
        otherwise fixes. Optional/blank for the handful of tests that call
        this directly without a real timestamp; those never read `step_runs`.
        """
        from resource_explorer.surveyors.survey_execution_plan import (
            CyclicPlanError,
            MissingPrerequisiteError,
            PrerequisiteTierError,
            build_plan,
            serialise,
        )

        adapter = get_adapter(entity_type)
        provider = getattr(adapter, "step_registry", None)
        step_registry = None
        if provider is not None:
            try:
                step_registry = provider() or {}
            except Exception as exc:  # pragma: no cover - provider guard
                log.debug("could not read the step registry for %s: %s",
                          entity_type, exc)
                # Explicit, not redundant: a registry that failed to load is
                # the same as "not declared" for this call's purposes — no
                # PRODUCES-folding, no tier check, `build_plan` behaves as it
                # did before this change — and that fallback must be a
                # decision this line makes, not merely a log line implying
                # one.
                step_registry = None

        try:
            plan = build_plan(survey_def, step_registry=step_registry,
                              registry=self.registry, entity=entity)
        except CyclicPlanError as exc:
            # Not a fallback case: the local loop would run a cyclic definition
            # in list order and report success for a survey that cannot be
            # ordered at all.
            raise SurveyDefinitionExecutorError(str(exc)) from exc
        except PrerequisiteTierError as exc:
            # Not a fallback case, and deliberately so (see that class's own
            # docstring): silently falling back to the local loop here would
            # hide a build-time-detectable problem behind "Prefect just
            # wasn't reachable", which is exactly the ambiguity this
            # function's own docstring says a silent fallback must not
            # create.
            raise SurveyDefinitionExecutorError(str(exc)) from exc
        except MissingPrerequisiteError as exc:
            # §E, 2026-09-27: never surface the bare build-time message —
            # look up which Survey Definition, if any, authors the missing
            # producer and propose running it first, so the failure a person
            # (or the launcher pane) sees names a next step rather than
            # stopping at "not one of this definition's own steps".
            raise SurveyDefinitionExecutorError(
                self._propose_producer_definition(entity_type, exc)
            ) from exc

        if not plan.steps:
            return None
        # Flow-run parameters are persisted by Prefect: strip every credential
        # from them. Stored -> the step tasks resolve it from the registry;
        # override -> only an opaque reference to this process's memory (the
        # flow is called in-process, so its tasks can read it back).
        flow_kwargs, override = split_credentials(entity, runner_kwargs, credential_scope)
        ref = credential_handoff.put(*override) if override else ""
        try:
            from resource_explorer.prefect.flows import re_survey_definition_flow

            flow_params = dict(
                entity_type=entity_type, slug=entity.slug,
                plan=serialise(plan), runner_kwargs=flow_kwargs,
                surveyed_at=surveyed_at,
            )
            if ref:
                flow_params["credential_ref"] = ref
            credential_handoff.assert_no_credentials(
                flow_params, where="Prefect flow-run parameters")
            report = re_survey_definition_flow(**flow_params)
        except credential_handoff.CredentialLeakError:
            raise
        except Exception as exc:
            log.warning(
                "Prefect orchestration unavailable for %s (%s) — falling back to "
                "in-process sequencing", survey_def.qualified_name, exc)
            return None
        finally:
            if ref:
                credential_handoff.revoke(ref)

        for entry in report:
            note = entry.get("added_because")
            if not note:
                continue
            # The planner added this step (no fresh stored result for a
            # precondition, producer inside the definition's budget). One
            # short activity line, the same record the local loop's auto-run
            # writes: an added step is a result, not an omission.
            log.info("%s", note)
            try:
                log_survey(
                    self.registry, entity_type, entity.slug,
                    getattr(entity, "display_name", "") or entity.slug,
                    getattr(entity, "github_url", "") or "",
                    intent="analysis",
                    status="ok" if entry.get("status") == "ok" else "error",
                    summary=note,
                    detail=json.dumps({"prerequisite_auto_run": entry.get("step_key"),
                                       "demanded_by": entry.get("demanded_by", ""),
                                       "engine": "prefect"}),
                )
            except Exception as exc:
                # Observable on the step's own report entry, not only in a log.
                entry["activity_log_error"] = str(exc)
                log.warning("could not log the added prerequisite step: %s", exc)

        return (
            [{k: v for k, v in entry.items() if k != "output"} for entry in report],
            [entry["output"] for entry in report
             if entry.get("status") == "ok" and entry.get("output")],
            [f"{e['step_key']}: {e.get('detail', 'failed')}"
             for e in report if e.get("status") == "error"],
        )

    def _propose_producer_definition(self, entity_type: str, exc) -> str:
        """§E item 3: turn a build-time `MissingPrerequisiteError` into a
        named next step instead of a bare failure.

        Looks for a Survey Definition (GovernanceActionProcess) for this
        entity type whose own steps include `exc.producer_key` — the
        producer this definition is missing — via the same
        `find_candidate_process_guids` + `fetch` the rest of this module uses
        to resolve definitions by technology type. Best-effort: any failure
        reaching Egeria (unreachable, no candidates, the producer not found
        in any of them) falls back to the plain message `build_plan` already
        raised with, which still names the missing producer — never worse
        than today, only better when the lookup succeeds.
        """
        base = str(exc)
        producer = getattr(exc, "producer_key", "") or ""
        if not producer:
            return base
        try:
            adapter = get_adapter(entity_type)
            technology_type = getattr(adapter, "technology_type", "") or ""
            candidates = self.reader.find_candidate_process_guids(technology_type) if technology_type else []
            # The LIGHTEST definition that contains the producer, not the
            # first one found: the first was usually "Full Survey (all
            # steps)", a heavy remedy for one cheap step. Lighter = fewer
            # steps; ties break on name so the answer is stable.
            best = None
            for candidate in candidates:
                guid = candidate.get("guid")
                if not guid:
                    continue
                survey_def = self.reader.fetch(guid)
                steps = getattr(survey_def, "steps", []) or []
                step_keys = {
                    (getattr(s, "re_analysis_step", None) or getattr(s, "qualified_name", ""))
                    for s in steps
                }
                if producer not in step_keys:
                    continue
                name = candidate.get("display_name") or candidate.get("qualified_name") or guid
                rank = (len(steps), str(name))
                if best is None or rank < best[0]:
                    best = (rank, name)
            if best is not None:
                return (
                    f"{base} Proposed next step: run {best[1]!r} first — it "
                    f"includes {producer!r} — then re-run this definition."
                )
        except Exception as lookup_exc:  # pragma: no cover - best-effort only
            log.warning("could not look up a Survey Definition producing %r: %s",
                      producer, lookup_exc)
        return base

    def _verified_cached_process(self, entity_type: str, slug: str, technology_type: str,
                                 cached: dict) -> tuple | None:
        """A cached Survey Definition GUID is never trusted unchecked (brief RE-REATTACH-BY-QN 2026-11-12 §5:
        after an Egeria clear the cache held GUIDs that pointed at nothing). One read of the GUID:

          * live                       -> use it;
          * not found, the stored name resolves to one GovernanceActionProcess -> re-cache that GUID, use it;
          * not found, the name is not in Egeria (or no name is stored) -> drop the row: None, a cold cache;
          * anything else (unreadable, ambiguous, wrong type) -> refuse; never run with a GUID that may be dead.

        The path taken is logged. The reads are `egeria_reattach.EgeriaReads`, the same as the re-attach tool's."""
        from resource_explorer.egeria_absence import ABSENT, PRESENT
        from resource_explorer.egeria_reattach import MISSING, REATTACH, WORDS, EgeriaReads
        from resource_explorer.surveyors.survey_definition_reader import qualified_process_name

        guid = cached.get("process_guid") or ""
        name = cached.get("process_qualified_name") or ""
        connect = getattr(self.reader, "_connect_metadata_expert", None)
        if not guid or connect is None:
            return (guid, name) if guid else None
        reads = EgeriaReads(connect())
        state, why = reads.element(guid)
        if state == PRESENT:
            log.info("survey definition cache: %s/%s/%s uses its cached GUID %s (live)",
                     entity_type, slug, technology_type, guid)
            return guid, name
        if state != ABSENT:
            raise SurveyDefinitionExecutorError(
                f"Could not check the cached Survey Definition GUID {guid} in Egeria ({why}); not running with a "
                "GUID that may point at nothing. This is not a finding that it is gone.")
        if name:
            verdict, new_guid, detail = reads.by_name(qualified_process_name(name), "GovernanceActionProcess")
            if verdict == REATTACH:
                self.registry.set_survey_definition_guid(entity_type, slug, technology_type, new_guid, name)
                log.info("survey definition cache: %s/%s/%s cached GUID %s is gone; re-resolved %r by name to %s",
                         entity_type, slug, technology_type, guid, name, new_guid)
                return new_guid, name
            if verdict != MISSING:
                raise SurveyDefinitionExecutorError(
                    f"The cached Survey Definition GUID {guid} is gone from Egeria and its name {name!r} could not "
                    f"be re-resolved: {WORDS[verdict]}{' (' + detail + ')' if detail else ''}.")
        self.registry.delete_survey_definition_guid(entity_type, slug, technology_type)
        log.info("survey definition cache: %s/%s/%s cached GUID %s is gone and %s; dropped the row, resolving "
                 "as on a cold cache", entity_type, slug, technology_type, guid,
                 f"{name!r} is not in Egeria" if name else "no name was stored")
        return None

    def _resolve_process_guid(
        self,
        entity_type: str,
        slug: str,
        technology_type: str,
        survey_definition_ref: str | None,
        refresh_definition: bool,
    ) -> tuple:
        if survey_definition_ref:
            guid = self.reader.find_process_guid_by_name(survey_definition_ref)
            if not guid:
                # A lookup that raised is "could not look up", not "not found": the two are worded apart.
                errors = getattr(self.reader, "last_lookup_errors", None)
                if isinstance(errors, list) and errors:
                    raise SurveyDefinitionExecutorError(
                        f"Could not look up the Survey Definition '{survey_definition_ref}' in Egeria "
                        f"({len(errors)} call(s) failed: {errors[0]}). This is not a finding that it does not exist."
                    )
                from resource_explorer.surveyors.survey_definition_reader import qualified_process_name

                raise SurveyDefinitionExecutorError(
                    f"no survey definition named {qualified_process_name(survey_definition_ref)} in Egeria"
                )
            self.registry.set_survey_definition_guid(
                entity_type, slug, technology_type, guid, survey_definition_ref
            )
            return guid, survey_definition_ref

        if not refresh_definition:
            cached = self.registry.get_survey_definition_guid(entity_type, slug, technology_type)
            if cached:
                live = self._verified_cached_process(entity_type, slug, technology_type, cached)
                if live is not None:
                    return live

        candidates = self.reader.find_candidate_process_guids(technology_type)
        if not candidates:
            raise SurveyDefinitionExecutorError(
                f"No Survey Definition found in Egeria for technology type "
                f"'{technology_type}'. Author one first (see "
                "docs/egeria-collaboration-and-survey-model.md section 6.3)."
            )
        if len(candidates) > 1:
            names = ", ".join(c["qualified_name"] for c in candidates)
            raise SurveyDefinitionExecutorError(
                f"Multiple Survey Definitions found for technology type "
                f"'{technology_type}': {names}. Disambiguate with --survey-definition."
            )

        chosen = candidates[0]
        self.registry.set_survey_definition_guid(
            entity_type, slug, technology_type, chosen["guid"], chosen["qualified_name"]
        )
        return chosen["guid"], chosen["qualified_name"]


def run_survey_definition(
    entity_type: str, slug: str, registry=None,
    engine_override: str | None = None, **kwargs: Any,
) -> dict:
    """Convenience function mirroring run_hybrid_survey's shape.

    `engine_override` is spelled out explicitly (rather than left to flow
    through **kwargs implicitly) so callers — the CLI, the web route — see it
    in this function's own signature. See SurveyDefinitionExecutor.run's
    docstring for what the three legal values do.
    """
    if registry is None:
        from resource_explorer.registry import ProjectRegistry
        registry = ProjectRegistry()
    executor = SurveyDefinitionExecutor(registry)
    return executor.run(entity_type, slug, engine_override=engine_override, **kwargs)


def _all_steps_prefect_runnable(survey_def) -> bool:
    """Whether every step in this definition can actually be run by
    `run_surveyor_step_task` — the plain local-analysis-step runner Prefect's
    flow calls for EVERY step in its plan, with no per-step engine check of
    its own (`prefect/flows.py`'s `run_planned_step_task` -> `run_surveyor_
    step_task.fn`).

    Found 2026-09-19, live, the first time PREFECT_ENABLED defaulted to true
    with a real reachable server on a mixed-engine definition:
    `_run_via_prefect` handed the WHOLE plan to Prefect regardless of what
    each step's `executes_at` said, so an `executes_at="egeria"` step never
    reached its own `other_engine_handlers["egeria"]` handler at all — it
    silently ran through the local-analysis-step path instead, which has no
    `re_analysis_step` for it and fails with "Entity ... not found" (or worse,
    for an entity type that DOES coincidentally have a same-named local step,
    would have run the wrong thing under the right-looking status). Repo
    Survey Definitions never hit this (repos have no Egeria-coordinated path
    today), which is why phase 2's live verification — one step,
    `repo_arch_coupling`, called directly via `run_prefect_step` rather than
    through this whole-definition path — never exercised it.

    The correct fix is per-step engine routing inside the Prefect flow
    itself, matching what the local loop below already does correctly. Until
    that's built, the safe answer is: don't send Prefect a definition it
    cannot execute correctly — skip whole-definition orchestration entirely
    for one that mixes engines, and let the local loop's existing, correct
    per-step routing (which does call `run_prefect_step` for individual
    `executes_at="prefect"` steps) handle it one step at a time instead.
    """
    return all(
        getattr(step, "executes_at", "resource-explorer") in ("resource-explorer", "prefect")
        for step in survey_def.steps
    )


def _prefect_orchestration_enabled(engine_override: str | None = None) -> bool:
    """Whether Prefect should sequence a whole Survey Definition.

    Reads the same `prefect.enabled` switch the per-step dispatch already
    honours, so there is one answer to "is Prefect available here" rather than
    two that can disagree — except when `engine_override` names a choice for
    THIS run, which takes precedence over the global config either way:
    "resource-explorer" always answers False (whole-definition orchestration
    is skipped, so the local loop's own per-step `_use_prefect` — which also
    honours the same override — is what actually runs each step); "prefect"
    always answers True (if no server is actually reachable,
    `_run_via_prefect`'s existing try/except already falls back to the local
    loop, same as it does today when `prefect.enabled` is True but Prefect is
    down).
    """
    if engine_override == "resource-explorer":
        return False
    if engine_override == "prefect":
        return True
    try:
        from resource_explorer.config import get_config

        return bool(get_config().prefect.enabled)
    except Exception as exc:  # pragma: no cover - config guard
        log.debug("could not read prefect config, assuming disabled: %s", exc)
        return False
