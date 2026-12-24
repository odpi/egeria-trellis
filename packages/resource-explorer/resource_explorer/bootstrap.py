"""Detect and repair wiped Dr.Egeria-authored definitions.

In a development environment the Egeria database is reset regularly, which
silently deletes everything RE's Survey tab depends on: the shared glossaries
and perspectives, the Question terms, and the Survey Definitions themselves.
Nothing in RE noticed — the Survey tab just quietly degraded (empty candidate
lists, or a ~20s full instance scan on every load in place of a ~0.2s scoped
lookup) with no error surfaced anywhere. This module closes that gap by
checking, at web startup and periodically thereafter, whether each batch of
Dr.Egeria command documents is still present in Egeria, and re-executing the
ones that are not.

Patterned on egeria-workspaces' PyegeriaWebHandler bootstrap (bootstrap_monitor_
handler.py / bootstrap_batches.py), adapted where RE's content differs — see
"Where this diverges" below.

## Model

`docs/dr-egeria/` is organised as *batches*: one directory per ordered
execution group, each containing a `_batch.json` manifest plus its command
documents. A top-level `_folder_order.json` gives the cross-batch order.
Only directories with a `_batch.json` are batches, so root-level files (the CSV
sources of truth, one-off probe/debug documents) are never executed.

Each batch declares a *canary*: one element whose presence in Egeria means that
batch ran to completion. Presence is the entire detection mechanism — there is
no staleness detection, deliberately. Re-running a batch is how it gets fixed,
and re-running an already-present batch is the one thing we must never do (see
IDEMPOTENCY), so "is it there?" is the only question worth asking.

## Ordering is load-bearing, not cosmetic

Batches run in `_folder_order.json` order because the content is genuinely
dependent: Question terms are created inside glossaries that foundations.md
defines, and each Survey Definition's "Link Element To Scope" commands bind it
to Question terms *by name*. Process the survey-definitions batch while the
questions batch is absent and every command still reports success, but no
ScopedBy link is created — leaving a Survey Definition that looks perfectly
healthy (its own canary is present) while the scoped lookup depending on those
links silently returns nothing. That is precisely the state RE was found in on
2026-08-19.

## IDEMPOTENCY — why heals are gated on missing-only

Dr.Egeria's `Create X` commands are name-keyed upserts and safe to re-run, but
its `Link First/Next Process Step` commands are NOT: re-running a document
against an already-linked process creates a *second* edge per step rather than
merging. SurveyDefinitionReader then sees two outgoing next-steps, correctly
refuses to guess which chain was meant, and the whole Survey Definition drops
out of service. Confirmed live twice (2026-08-13, and again 2026-08-19 when
re-running all four documents produced 22 duplicate edges at once).

So: a batch is healed ONLY when its canary is missing. A present batch is never
re-run "just in case". Batches that are inherently unsafe to re-run additionally
declare `"idempotent": false`, and may declare a `post_heal` script — for the
survey definitions that is the reconciler, which strips duplicate edges a heal
may itself have introduced.

## Failure behaviour

Fails *open* on connection errors — but reports that it did. If Egeria is
unreachable the canary check returns None ("could not determine"), not True.
No heal is attempted either way, because an unreachable server is not evidence
of a reset and healing on that basis would re-run everything against a server
that is merely briefly down. The distinction is in the *reporting*: an
undeterminable check must never be shown as a verified-healthy one.

That distinction was missing initially and cost a real incident (2026-08-19):
a redeploy wiped all three batches, the periodic check happened to run while
Egeria was still restarting, failed open, and the status endpoint then reported
present=True for every batch while every canary was in fact gone. The heal
logic was correct throughout — only the reporting lied, and it lied silently
because the fail-open branch logged at DEBUG. Hence: tri-state check,
`last_verified_at`/`last_check_error` on the status, and INFO-level logging
whenever a heal is skipped for want of a reachable server.

Startup is never blocked — the initial check runs inside the scheduler thread,
and any exception is logged and swallowed.

A canary that can never resolve would otherwise re-heal its batch on every
single pass, forever; `_consecutive_failures` caps repeated attempts per batch
so a mis-specified canary degrades to "logged and left alone" rather than an
infinite heal loop hammering Egeria. This is not hypothetical: two Question
terms in scouting-questions.md do not resolve after a successful run (both
contain apostrophes), which is exactly how such a canary gets chosen by mistake.

## Where this diverges from the Portal's version

- Canary matching accepts `qualified_name` OR `display_name`, and `type` is
  optional. The Portal keys on (type, displayName). RE needs both forms because
  its two canary populations behave oppositely: Perspective qualified names are
  author-controlled and stable, while Dr.Egeria *generates* glossary-term
  qualified names with a deployment-specific org prefix and version
  ("Coco Pharmaceuticals::Term::...::1.0") that must not be hard-coded.
- `_folder_order.json` may be either a bare JSON array (the Portal's shape) or
  an object with a "folders" key (RE's, so the file can carry comments). Both
  parse, so a Portal-style file works here unchanged.
- Adds `idempotent` and `post_heal`, which the Portal has no equivalent of.
- Adds `opt_in` and `runner` (engine-host, F54 2026-11-04), and `requires` (RE-HEAL-LEDGER-TRUST 2026-11-07), below.

## The engine-host batch: healed by default (F54, revised 2026-11-07)

A batch whose manifest names `"opt_in": "<ENV>"` is healed by the automatic pass unless that setting is set false.
The key keeps its historical name, but since owner decision D-A (RE-HEAL-LEDGER-TRUST, 2026-11-07) an UNSET variable
reads as on; only an explicit 0/false/no/off opts out (a deployment whose Egeria must not host RE's engine, Q-M4).
Off, its canary is still READ every pass (one qualifiedName lookup, no write), so RE can say the engine is missing,
but nothing is run and the result is `opted_out`. `check_and_heal(only=<batch>)` runs one batch whatever its
setting says (Admin › Repair › "Declare RE's survey engine in Egeria"): the owner running the documents from the
page, through the same lock as the heal. A one-batch run is never forced.

`"runner": "dr_egeria_runner"` heals the batch document by document through `dr_egeria_runner.run_document`, as
`heal_identity()`: that is the path that runs each document's sibling `.pyegeria-steps.json` (the SurveyActionEngine
and its services, which Dr.Egeria has no command for) and records an activity row per document. Because the canary
was VERIFIED missing inside the heal lock, the runner's repeat guard is waived for that pass (`heal_waiver`): an
earlier run of the same content is then a run whose elements a reset wiped. The runner path then runs the batch's
`post_heal` and checks like any other batch (it used to return before them).

Each status entry carries `state`: present | missing | unknown, or opted_out for an opt-in batch that is off and
whose canary has not been read yet. For the engine-host batch, the engine host's own sweep is a second source
(`engine_host.last_engine_answer()`), the newer answer winning; neither is an Egeria call on the poll.

## After a reset: the ledger is a hint, Egeria is the truth (RE-HEAL-LEDGER-TRUST, 2026-11-07)

On 2026-11-07 the Egeria database was reset (DROP/CREATE) and the run history in RE's registry was not. Three faults
showed together, and these are the rules that came out of them:

1. **Every document is verified, applied or not** (`complete_batch`, F55's completion from the press). A run row
   says a document ran once. It does not say that its elements are still there. A document is skipped only when its
   own created elements are verified PRESENT. An ok row whose elements are absent is re-run, and the words say so
   ("ledger says … applied on <date> but <qn> is absent: re-applying"). A lookup that cannot answer still refuses
   the whole pass before any write. The "already declared" words say "verified present" or "NOT verified", never
   just a date. Before this, "8 of 8 documents applied" hid two documents that had never run.
2. **Run rows carry the repository's metadataCollectionId** (`metadata_collection_id`, written by the runner from
   the header of an element it just wrote). `applied_documents` sets aside rows another repository wrote. The id
   does NOT change on a database reset: Egeria keeps it in the server configuration, and it was the same before and
   after 2026-11-07. So it guards against RE pointed at a different Egeria, and rule 1 is what handles a reset.
3. **Per-command failure is failure** (`command_outcome`). The `dr_egeria` child exits 0 whatever its commands
   did, so the heal reads its summary table. A FAILURE row fails the document, and the words name the first failing
   command and Egeria's words. No table at all is "results not known", which is not ok either. The plain heal used to
   read the exit code only: all nine executor links of a document failed under "OK | ok".
4. **`requires` orders the heal and blocks what would fail.** The survey-definition batches declare
   `"requires": ["engine-host"]` because their steps link to the engine it declares. `discover_batches` puts a
   requirement first (`order_by_requires`). A batch that would WRITE heals only once every requirement is present in
   the same pass, or for a one-batch run by a live canary read. Otherwise it is `blocked` (`blocked_by: <id>`) and
   nothing of it runs, so an executor link never targets a missing engine.
5. **Executor links are reconciled, not re-run.** The engine-host batch's `post_heal` is
   `scripts/reconcile_executor_links.py --apply` (`executor_links.py`): exactly one `Link Action to Action
   Executor` to ResourceExplorerSurvey per declared GovernanceActionType, missing ones added, duplicates removed, as
   the heal's own write inside the lock. It also runs when a press finds every document verified present, because a
   type can survive or be re-made without its link. The dependent batches run it report-only (`post_heal_checks`).
   This revisits the Architect's Q2 ruling of 2026-11-04 ("no post_heal reconciler") on the reset's evidence.

Reset procedure: press "Declare RE's survey engine in Egeria" first (unless the automatic pass already declared it),
then the survey-definition heals.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger(__name__)

DOCS_DIR = Path(__file__).resolve().parent.parent / "docs" / "dr-egeria"
FOLDER_ORDER_FILE = "_folder_order.json"
BATCH_MANIFEST_FILE = "_batch.json"

# How long between periodic checks. The startup check alone would miss the
# common dev case where only the Egeria container is reset while the RE web
# process keeps running, hence a loop rather than a one-shot.
CHECK_INTERVAL_SECONDS = 600
#: While the Prefect pool is in a warning state, only the pool is asked again this often, until it is healthy.
#: After a restart the new worker registers seconds after the first check; without this the banner stays wrong
#: until the next full pass.
PREFECT_RECHECK_SECONDS = 60
#: How long after the monitor starts a missing worker is said as "checking", not as a warning.
PREFECT_STARTING_SECONDS = 120

# Per-document timeout for `dr_egeria --process`. scouting-questions.md is ~52KB
# and creates 41 terms, so this is generous by design.
HEAL_TIMEOUT_SECONDS = 900

# After this many consecutive failed heals, stop retrying a batch until the
# process restarts or a manual run is requested. Guards the infinite-heal-loop
# failure mode described in the module docstring.
MAX_CONSECUTIVE_FAILURES = 3


@dataclass
class Batch:
    """One folder of Dr.Egeria command documents plus its manifest."""

    batch_id: str
    path: Path
    display_name: str
    canary: dict
    files: list[str]
    idempotent: bool = True
    post_heal: dict | None = None
    #: Report-only checks run after post_heal, e.g. the survey-definitions
    #: batch's scope-link reconciler (scripts/reconcile_survey_definition_scopes.py,
    #: report mode). Unlike post_heal, a check's non-zero exit does NOT fail
    #: the batch heal — a check surfaces drift for a person to see, it does
    #: not repair anything on this path, so "the check found drift" is not
    #: the same failure as "the heal script itself errored".
    post_heal_checks: list[dict] = field(default_factory=list)
    #: The setting (an environment variable) that turns the AUTOMATIC heal of this batch OFF when set false; "" = none.
    #: Unset reads as ON (owner D-A, RE-HEAL-LEDGER-TRUST 2026-11-07); only 0/false/no/off opts out.
    opt_in: str = ""
    #: "dr_egeria_runner": heal through `dr_egeria_runner.run_document` (pyegeria steps, activity rows); "" = the
    #: plain `dr_egeria` child per document.
    runner: str = ""
    #: Batch ids that must be PRESENT (in the same pass) before this batch is healed (RE-HEAL-LEDGER-TRUST decision
    #: 4): the survey-definition batches link their steps to the engine the engine-host batch creates.
    requires: list[str] = field(default_factory=list)

    @property
    def opted_in(self) -> bool:
        """True when the batch has no opt-in setting, or its setting is unset or on. Owner D-A (2026-11-07): the
        engine-host heal is ON by default; only an explicit 0/false/no/off turns it off (a Q-M4 deployment whose
        Egeria must not host RE's engine)."""
        if not self.opt_in:
            return True
        value = (os.environ.get(self.opt_in) or "").strip().lower()
        return value in ("1", "true", "yes", "on") if value else True

    @property
    def has_canary(self) -> bool:
        """A batch with no usable canary is never auto-healed — there is no way
        to tell whether it needs it, and guessing means risking a re-run."""
        c = self.canary or {}
        return bool(c.get("qualified_name") or c.get("display_name"))


@dataclass
class BatchStatus:
    # Last *known* answer. None until a check has actually succeeded — which is
    # NOT the same as "the last check said present". When Egeria is unreachable
    # the check cannot answer at all, and conflating that with a verified
    # "present" is what made a wiped catalog read as healthy after a redeploy
    # (2026-08-19): the status endpoint said present=True for all three batches
    # while every canary was in fact gone. last_verified_at/last_check_error
    # exist so a stale answer can be shown as stale instead of as fact.
    present: bool | None = None
    last_checked_at: str = ""            # when a check was last attempted
    last_verified_at: str = ""           # when a check last actually reached Egeria
    last_check_error: str = ""           # non-empty => last attempt could not determine
    last_healed_at: str = ""
    last_heal_result: str = ""
    consecutive_failures: int = 0


@dataclass
class PrefectPoolStatus:
    """Worker liveness for the `resource-explorer-pool` work pool (2026-09-28,
    part of the whole-definition-Prefect-default change — see
    PREFECT-DEFAULT-WHOLE-DEFINITION-IMPLEMENTED.md).

    Same tri-state shape as `BatchStatus`: `reachable` says whether the last
    attempt could actually reach the Prefect API at all, independent of
    whether a worker was found — a real incident on 2026-09-28 was
    `prefect_up.sh` starting a worker on the wrong pool, silent until a run
    degraded; this exists so that shows up here, before anyone hits it in a
    run.

    Live, not registered (2026-11-13): Prefect keeps a worker registered long
    after its process has gone, so `len(workers)` read "has 3 worker(s)" for a
    month after the pool's only worker stopped. `live_count` is what answers
    "will a dispatched step be picked up"; `registered_count` is what Prefect
    lists; `never_heard_from` counts registrations with no heartbeat at all.
    `worker_count` is kept as a deprecated alias of `live_count`, so an older
    reader sees the honest number rather than the registration count.
    """

    reachable: bool | None = None
    live_count: int = 0
    registered_count: int = 0
    never_heard_from: int = 0
    #: False when the server answered that the pool does not exist (404): reachable, but the fix is to create
    #: the pool, not to start the server. None until a check has answered either way.
    pool_exists: bool | None = None
    last_heartbeat: str = ""
    summary: str = ""
    #: When live_count == 0: what runs in Resource Explorer's own process instead of on a
    #: Prefect worker (prefect_pool_runs_locally_instead). Empty while a worker is live.
    runs_locally_instead: list[str] = field(default_factory=list)
    #: Live workers that advertise no commit (`re-worker-<sha12>-<host>` is the form that does): RE can still
    #: dispatch to them, but cannot check they run its own code (Architect ruling, 2026-11-13). Never silent.
    parity_unchecked: list[str] = field(default_factory=list)
    #: The deployment a dispatched step would go to now, from the same decision dispatch makes
    #: (`prefect_adapter.resolve_dispatch`, on the configured pool). "" while none would be chosen.
    dispatch_to: str = ""
    #: Why a dispatched step would run locally although a worker is live (the refusal dispatch would give, in
    #: its words: the configured pool, the default deployment's pool, the online commits). "" when it would go.
    dispatch_refused: str = ""
    #: Resource Explorer's own workers live on ANOTHER pool than the one it dispatches to (PREFECT_WORK_POOL),
    #: as "<worker> on pool <name>": a worker whose --pool differs from the web app's, which never gets a step.
    workers_elsewhere: list[str] = field(default_factory=list)
    #: Why the other pools could not be read ("" when they were).
    workers_elsewhere_error: str = ""
    last_checked_at: str = ""
    last_check_error: str = ""

    @property
    def worker_count(self) -> int:
        """Deprecated: the live count (it used to be the registration count)."""
        return self.live_count


_status: dict[str, BatchStatus] = {}
_status_lock = threading.Lock()
_reinitializing = False
#: The batch a pass is healing right now ("" = none): the banner's "declaring…".
_healing_batch = ""

STATE_PRESENT = "present"
STATE_MISSING = "missing"
STATE_OPTED_OUT = "opted_out"
STATE_UNKNOWN = "unknown"

#: The engine-host batch (docs/dr-egeria/engine-host/_batch.json).
ENGINE_HOST_BATCH = "engine-host"


class UnknownBatch(KeyError):
    """`check_and_heal(only=...)` named no batch on disk."""
#: Held for the whole of a check_and_heal pass (see there).
_heal_lock = threading.Lock()
_stop_event: threading.Event | None = None
_thread: threading.Thread | None = None
#: time.monotonic() when this process's monitor loop started; None while it has not.
_monitor_started_at: float | None = None

_prefect_pool_status = PrefectPoolStatus()
_prefect_pool_status_lock = threading.Lock()


#: The last pool state logged at WARNING/INFO, so a state is said once, not on every pass:
#: None (nothing logged yet), "live", "no_live", "none_registered", "unreachable".
_prefect_pool_logged_state: str | None = None

#: Prefect's default worker heartbeat interval, used when a worker does not report its own.
_DEFAULT_WORKER_HEARTBEAT_S = 30.0

#: Words for the steps PREFECT_ONLY_STEPS names. A step without words here is reported by its
#: key, so a step added to that list is never left out of the banner.
_STEP_WORDS = {
    "soda_data_quality": "Soda data-quality",
    "great_expectations_validation": "Great Expectations validation",
}

RUNS_LOCALLY_EFFECT = "no Prefect run history, retries or cancel"


def prefect_pool_runs_locally_instead() -> list[str]:
    """What runs in Resource Explorer's own process, instead of on a pool worker, while the pool has
    no live worker. Derived from the code's own routing, not a hand-kept list:

    - a whole-definition run calls `re_survey_definition_flow` in this process; only the steps
      `step_dispatch_policy.dispatch_decision` sends to a worker use the pool from there;
    - a step dispatched to a worker -- by the in-process loop's `_use_prefect` or by the
      whole-definition flow's `run_planned_step_task`, which both ask `dispatch_decision` -- goes
      through `run_prefect_step` -> `_run_prefect_step_api`, which refuses to create a flow run when
      the pool has no ONLINE worker; `run_prefect_step` then runs the step locally
      (PREFECT-POLL-TIMEOUT-IMPLEMENTED.md). Those steps are: every PREFECT_ONLY_STEPS entry, any step
      marked executes_at=prefect, and RE's own (executes_at=resource-explorer) steps the dispatch
      policy (PREFECT_DISPATCH_STEPS, or the deprecated PREFECT_ROUTE_LOCAL_STEPS) selects.
    """
    from resource_explorer.config import get_config
    from resource_explorer.surveyors import step_dispatch_policy as sdp
    from resource_explorer.surveyors.survey_definition_executor import PREFECT_ONLY_STEPS

    out = [_STEP_WORDS.get(k, k) for k in PREFECT_ONLY_STEPS]
    out.append("any step marked executes_at=prefect")
    # Called inside check_prefect_pool_workers' own try: a config that cannot be read makes the
    # whole check "could not check", never a silently shorter list.
    policy = sdp.resolve(get_config().prefect)
    if policy.all:
        out.append("Resource Explorer's own steps (PREFECT_ROUTE_LOCAL_STEPS is on)"
                   if policy.source == sdp.ENV_ROUTE_LOCAL else
                   "Resource Explorer's own steps (PREFECT_DISPATCH_STEPS=all)")
    elif not policy.empty:
        # The same decision the executors make, over every registry step (TR-11 F-AB-3, C2).
        picked = [k for k in sdp.dispatched_steps(policy) if k not in PREFECT_ONLY_STEPS]
        if picked:
            out.append(f"Resource Explorer's own steps PREFECT_DISPATCH_STEPS selects: {', '.join(picked)}")
    return out


def prefect_pool_runs_locally_instead_safe() -> list[str]:
    """prefect_pool_runs_locally_instead for the unreachable branch, which is already handling one failure:
    a config that cannot be read there gives the generic words rather than a second exception."""
    try:
        return prefect_pool_runs_locally_instead()
    except Exception as exc:  # noqa: BLE001 - reported in the list itself, never silently shorter
        return [f"(could not list the dispatched steps: {type(exc).__name__})"]


def unreachable_words(steps: list[str]) -> str:
    """The banner's sentence while the Prefect server cannot be reached: nothing is recorded in Prefect, and
    every dispatched step runs in RE's process (the fallback triggers before any flow run is created)."""
    listed = f" ({', '.join(steps)})" if steps else ""
    return (f"Runs are not recorded in Prefect; dispatched steps{listed} run in Resource Explorer's "
            "process instead.")


def workers_elsewhere_words(pool: str, elsewhere: list[str]) -> str:
    """The words for Resource Explorer's own workers live on another pool than the one it dispatches to."""
    return (f"Resource Explorer's worker(s) {', '.join(elsewhere)} are live on another pool than {pool}, the one "
            f"this Resource Explorer dispatches to (PREFECT_WORK_POOL): they get no step; start them with "
            f"--pool {pool}")


def parity_unchecked_words(names: list[str]) -> str:
    """The words for live workers that advertise no commit (empty list: "")."""
    if not names:
        return ""
    verb = "advertises" if len(names) == 1 else "advertise"
    return (f"commit parity not checked: worker {', '.join(names)} {verb} no commit, so a step dispatched to it "
            "may run on other code than this Resource Explorer's")


def runs_locally_words(steps: list[str]) -> str:
    """The banner's sentence for `steps` ("" when there are none)."""
    if not steps:
        return ""
    return (f"Prefect-dispatched steps ({', '.join(steps)}) run in Resource Explorer's process "
            f"instead: {RUNS_LOCALLY_EFFECT}.")


def _parse_time(value) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value))
        except ValueError:
            return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _age_words(seconds: float) -> str:
    """One age wording everywhere: seconds, minutes, hours under 2 days, then days."""
    seconds = max(0.0, seconds)
    if seconds < 120:
        n, unit = int(seconds), "second"
    elif seconds < 2 * 3600:
        n, unit = int(seconds // 60), "minute"
    elif seconds < 2 * 86400:
        n, unit = int(seconds // 3600), "hour"
    else:
        n, unit = int(seconds // 86400), "day"
    return f"{n} {unit}{'' if n == 1 else 's'}"


def _worker_is_live(worker, now: datetime, factor: float) -> bool:
    """Prefect's own `status` when the worker carries one (ONLINE or not); else a heartbeat within
    `factor` x the worker's heartbeat interval. No heartbeat at all is not live."""
    status = getattr(worker, "status", None)
    status = str(getattr(status, "value", status) or "").upper()
    if status:
        return status == "ONLINE"
    beat = _parse_time(getattr(worker, "last_heartbeat_time", None))
    if beat is None:
        return False
    interval = getattr(worker, "heartbeat_interval_seconds", None)
    try:
        interval = float(interval) if interval else _DEFAULT_WORKER_HEARTBEAT_S
    except (TypeError, ValueError):
        interval = _DEFAULT_WORKER_HEARTBEAT_S
    return (now - beat).total_seconds() <= factor * interval


def _prefect_enabled() -> bool | None:
    try:
        from resource_explorer.config import get_config

        return bool(get_config().prefect.enabled)
    except Exception:  # noqa: BLE001 - None: the banner then claims nothing either way
        return None


def _is_not_found(exc: BaseException) -> bool:
    """Prefect's answer that the object does not exist: an HTTP 404 (PrefectHTTPStatusError) or its
    ObjectNotFound, as distinct from not reaching the server at all."""
    if type(exc).__name__ == "ObjectNotFound":
        return True
    response = getattr(exc, "response", None)
    return getattr(response, "status_code", None) == 404


def _live_factor() -> float:
    try:
        from resource_explorer.config import get_config

        value = float(get_config().prefect.worker_live_factor)
        return value if value > 0 else 3.0
    except Exception:
        return 3.0


def check_prefect_pool_workers(pool: str | None = None, *, now: datetime | None = None) -> PrefectPoolStatus:
    """Query Prefect's own API for `pool`'s workers — the same
    `work_pools/{pool}/workers/filter` data `prefect_up.sh` and the
    dispatch-honesty live gate checked by hand — and update/return the
    module-level status. Read only: it never starts, stops or deregisters a
    worker.

    Counts LIVE workers, not registrations (see PrefectPoolStatus). With no
    live worker nothing waits and nothing fails: a whole-definition run is
    sequenced in this process and never uses the pool, and a step dispatched
    to Prefect on its own runs locally when `_run_prefect_step_api` finds no
    ONLINE worker. What is lost is Prefect's run history, retries and cancel
    for those steps; `runs_locally_instead` names them.

    A state (live / no live worker / none registered) is logged once, when it
    is entered — WARNING for no live worker, INFO on recovery — not on every
    pass.

    Fails open like the batch canary checks above: an unreachable Prefect
    API reports `reachable=False` with the error text, never a false
    "0 workers" that would look identical to a real empty pool. `pool`
    defaults to `config.prefect.work_pool`.
    """
    global _prefect_pool_logged_state
    from resource_explorer.config import get_config

    pool = pool or get_config().prefect.work_pool
    status = PrefectPoolStatus(last_checked_at=_now())
    try:
        import asyncio

        from resource_explorer.surveyors.prefect_adapter import (
            DispatchChoice,
            re_prefect_client,
            resolve_dispatch,
        )

        now = now or datetime.now(timezone.utc)
        factor = _live_factor()

        async def _fetch():
            async with re_prefect_client() as client:
                found = await client.read_workers_for_work_pool(pool)
                # The same decision dispatch makes (one function, Architect ruling 2026-11-14), fed the workers
                # judged live here, so the banner never calls a pool fine that a step would not be sent to.
                live = [w for w in found if _worker_is_live(w, now, factor)]
                try:
                    decided = await resolve_dispatch(client, pool, online=live, look_elsewhere=True)
                except Exception as exc:  # noqa: BLE001 - said on the status, never a silent all-clear
                    decided = DispatchChoice(pool=pool, refused=f"dispatch could not be checked: {exc}")
                return found, decided

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop and loop.is_running():
            from resource_explorer.concurrency import run_sync

            workers, choice = run_sync(lambda: asyncio.run(_fetch()))
        else:
            workers, choice = asyncio.run(_fetch())

        status.reachable = True
        status.registered_count = len(workers)
        status.live_count = sum(1 for w in workers if _worker_is_live(w, now, factor))
        from resource_explorer.surveyors.prefect_adapter import worker_sha

        status.parity_unchecked = sorted(
            str(getattr(w, "name", "") or "?") for w in workers
            if _worker_is_live(w, now, factor) and not worker_sha(w)
        )
        beats = [b for b in (_parse_time(getattr(w, "last_heartbeat_time", None)) for w in workers) if b]
        status.never_heard_from = status.registered_count - len(beats)
        newest = max(beats) if beats else None
        status.last_heartbeat = (newest.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                                 if newest else "")
        age = _age_words((now - newest).total_seconds()) + " ago" if newest else "never"

        if status.registered_count == 0:
            state = "none_registered"
            status.summary = "no registered worker"
        elif status.live_count == 0:
            state = "no_live"
            status.summary = (
                f"no live worker: {status.registered_count} registered, last heartbeat {age}"
                + (f" ({status.last_heartbeat})" if newest else "")
            )
        else:
            state = "live"
            status.summary = (f"{status.live_count} live worker(s) of {status.registered_count} "
                              f"registered; last heartbeat {age}")
        if status.never_heard_from and state != "none_registered":
            status.summary += f"; {status.never_heard_from} never heard from"
        status.dispatch_to = choice.deployment_name
        status.workers_elsewhere = list(choice.elsewhere or [])
        status.workers_elsewhere_error = choice.elsewhere_error
        if state != "live":
            status.runs_locally_instead = prefect_pool_runs_locally_instead()
        elif choice.refused:
            # A live worker that a step would still not be sent to (another pool's deployment, other code):
            # its own state, said at WARNING once, and what runs locally is listed as for no live worker.
            status.dispatch_refused = choice.refused
            state = "live_dispatch_refused:" + choice.refused
            status.summary += "; but a dispatched step runs locally: " + choice.refused
            status.runs_locally_instead = prefect_pool_runs_locally_instead()
        elif status.parity_unchecked:
            # Its own state, so it is said once when it starts and once when it ends, at WARNING while it lasts.
            state = "live_parity_unchecked:" + ",".join(status.parity_unchecked)
            status.summary += "; " + parity_unchecked_words(status.parity_unchecked)
        if status.workers_elsewhere:
            # Whatever else is true: a worker started on another pool than PREFECT_WORK_POOL gets no step
            # (Architect, 2026-11-14). Part of the state, so it is said once when it appears and once when it goes.
            state += "|elsewhere:" + ",".join(status.workers_elsewhere)
            status.summary += "; " + workers_elsewhere_words(pool, status.workers_elsewhere)

        if state != _prefect_pool_logged_state:
            if state == "live":
                log.info("bootstrap: Prefect work pool %r: %s", pool, status.summary)
            elif state.startswith(("live_parity_unchecked:", "live_dispatch_refused:", "live|")):
                log.warning("bootstrap: Prefect work pool %r: %s", pool, status.summary)
            else:
                log.warning(
                    "bootstrap: Prefect work pool %r: %s. Nothing waits: %s", pool, status.summary,
                    runs_locally_words(status.runs_locally_instead),
                )
            _prefect_pool_logged_state = state
        else:
            log.debug("bootstrap: Prefect work pool %r: %s", pool, status.summary)
    except Exception as exc:
        if _is_not_found(exc):
            # The server answered: this pool does not exist. Not "server not reachable" (read-back of 377c3353):
            # the fix differs. Every dispatched step runs locally; whole-definition runs are still recorded.
            status.reachable = True
            status.pool_exists = False
            status.last_check_error = str(exc)
            status.summary = f"pool {pool} doesn't exist"
            status.runs_locally_instead = prefect_pool_runs_locally_instead_safe()
            if _prefect_pool_logged_state != "pool_missing":
                log.warning("bootstrap: Prefect work pool %r: %s. Nothing waits: %s", pool, status.summary,
                            runs_locally_words(status.runs_locally_instead))
                _prefect_pool_logged_state = "pool_missing"
        else:
            # The server could not be asked: never a 0 that reads as an empty pool, and never silence.
            # Runs still happen (the local fallback), but none of them is recorded in Prefect.
            status.reachable = False
            status.last_check_error = str(exc)
            status.summary = "server not reachable; the pool could not be checked"
            status.runs_locally_instead = prefect_pool_runs_locally_instead_safe()
            if _prefect_pool_logged_state != "unreachable":
                log.warning("bootstrap: Prefect work pool %r: %s (%s). %s", pool, status.summary, exc,
                            unreachable_words(status.runs_locally_instead))
                _prefect_pool_logged_state = "unreachable"
            else:
                log.debug("bootstrap: could not check Prefect pool %r workers: %s", pool, exc)

    with _prefect_pool_status_lock:
        global _prefect_pool_status
        _prefect_pool_status = status
    return status


def prefect_pool_needs_recheck(status: PrefectPoolStatus) -> bool:
    """Whether the pool's last answer is a warning a worker or server coming up would clear: not reachable, no such
    pool, no live worker, or a live one a step would not be sent to. Never when Prefect is off by configuration, and
    never before a first answer."""
    if status.reachable is None or _prefect_enabled() is False:
        return False
    return (not status.reachable or status.pool_exists is False or status.live_count == 0
            or bool(status.dispatch_refused))


def _prefect_starting(status: PrefectPoolStatus) -> bool:
    """Whether a missing worker is still expected to register: the monitor started under two minutes ago and the
    server answered. A pool that does not exist, or a server that does not answer, is said at once."""
    if _monitor_started_at is None or time.monotonic() - _monitor_started_at >= PREFECT_STARTING_SECONDS:
        return False
    return (status.reachable is True and status.pool_exists is not False
            and prefect_pool_needs_recheck(status))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ── discovery ───────────────────────────────────────────────────────────────

def _read_folder_order(docs_dir: Path) -> list[str]:
    """Parse _folder_order.json, tolerating both the bare-array shape the
    Portal uses and RE's object form (which exists so the file can carry
    explanatory comments — JSON arrays cannot)."""
    f = docs_dir / FOLDER_ORDER_FILE
    if not f.is_file():
        return []
    try:
        raw = json.loads(f.read_text())
    except (json.JSONDecodeError, OSError) as exc:
        log.warning("bootstrap: unreadable %s (%s) — falling back to alphabetical", f, exc)
        return []
    if isinstance(raw, list):
        return [str(x) for x in raw]
    if isinstance(raw, dict):
        return [str(x) for x in raw.get("folders", [])]
    log.warning("bootstrap: %s is neither array nor object — ignoring", f)
    return []


def discover_batches(docs_dir: Path = DOCS_DIR) -> list[Batch]:
    """Find every batch folder and return them in execution order.

    Ordering follows _folder_order.json; any batch on disk not named there runs
    afterwards, alphabetically (matching the Portal's rule — never skipped,
    never silently first). A name in the order file matching nothing on disk is
    ignored rather than raising, so deleting a folder doesn't break startup.
    """
    if not docs_dir.is_dir():
        return []

    found: dict[str, Batch] = {}
    for child in sorted(docs_dir.iterdir()):
        if not child.is_dir():
            continue
        manifest_path = child / BATCH_MANIFEST_FILE
        if not manifest_path.is_file():
            # Not a batch. Deliberate: dropping a folder into docs/dr-egeria/
            # must not silently make it execute against Egeria.
            continue
        try:
            raw = json.loads(manifest_path.read_text())
        except (json.JSONDecodeError, OSError) as exc:
            log.warning("bootstrap: skipping %s — unreadable manifest (%s)", child.name, exc)
            continue

        declared = [str(x) for x in raw.get("files", [])]
        on_disk = sorted(p.name for p in child.glob("*.md"))
        # Declared order first (dropping any that no longer exist), then
        # everything else alphabetically — same rule as folder ordering.
        files = [f for f in declared if (child / f).is_file()]
        files += [f for f in on_disk if f not in files]

        found[child.name] = Batch(
            batch_id=child.name,
            path=child,
            display_name=raw.get("display_name") or raw.get("displayName") or child.name,
            canary=raw.get("canary") or {},
            files=files,
            idempotent=bool(raw.get("idempotent", True)),
            post_heal=raw.get("post_heal"),
            post_heal_checks=list(raw.get("post_heal_checks") or []),
            opt_in=str(raw.get("opt_in") or ""),
            runner=str(raw.get("runner") or ""),
            requires=[str(x) for x in (raw.get("requires") or [])],
        )

    ordered_names = _read_folder_order(docs_dir)
    ordered = [found[n] for n in ordered_names if n in found]
    ordered += [b for name, b in sorted(found.items()) if name not in ordered_names]
    return order_by_requires(ordered)


def order_by_requires(batches: list[Batch]) -> list[Batch]:
    """Stable dependency order (RE-HEAL-LEDGER-TRUST decision 4): folder order, except that a batch's `requires`
    come before it. A requirement naming no batch on disk is ignored here (the pass reports it as blocking); a
    cycle keeps folder order for the batches in it rather than raising at start-up."""
    by_id = {b.batch_id: b for b in batches}
    out: list[Batch] = []
    placed: set[str] = set()
    visiting: set[str] = set()

    def place(b: Batch) -> None:
        if b.batch_id in placed or b.batch_id in visiting:
            return
        visiting.add(b.batch_id)
        for req in b.requires:
            if req in by_id:
                place(by_id[req])
        visiting.discard(b.batch_id)
        placed.add(b.batch_id)
        out.append(b)

    for b in batches:
        place(b)
    return out


# ── canary check ────────────────────────────────────────────────────────────

def canary_present(batch: Batch, expert=None) -> bool | None:
    """Is this batch's canary element in Egeria?

    Tri-state, and the third state matters:
      True  — verified present
      False — verified missing (heal it)
      None  — COULD NOT DETERMINE (Egeria unreachable / lookup errored)

    None still means "do not heal" — an unreachable Egeria is not evidence of a
    reset, and healing on that basis would re-run every batch against a server
    that is merely restarting. But it must not be reported as True. Collapsing
    the two is what let a wiped catalog read as healthy after a redeploy on
    2026-08-19: the check ran mid-redeploy, failed open, and the status endpoint
    then showed present=True for all three batches while every canary was in
    fact gone. The distinction is invisible to the heal logic and essential to
    anyone reading the status.

    Unreachability is logged at INFO, not DEBUG, for the same reason: a decision
    to skip healing is an event worth seeing in a normal log.
    """
    if not batch.has_canary:
        # Nothing to check, and nothing to heal — a known answer, not an unknown.
        return True

    c = batch.canary
    by_qualified_name = bool(c.get("qualified_name"))
    if expert is None:
        try:
            from resource_explorer.surveyors.survey_definition_reader import SurveyDefinitionReader

            # Both canary kinds are instant reads on a MetadataExpert (egeria_lookup.py): the unique-name read for
            # a qualifiedName, a typed string search for a display name. The exact-value search timed out.
            expert = SurveyDefinitionReader()._connect_metadata_expert()
        except Exception as exc:
            log.info(
                "bootstrap: cannot reach Egeria to check %s (%s) — skipping heal, state unknown",
                batch.batch_id, exc,
            )
            return None

    if by_qualified_name:
        # type is not asked on purpose: a wrong type_name would read as "missing" and trigger a heal. Matching
        # on the globally unique qualified_name alone is safer than guessing a type.
        try:
            from resource_explorer.egeria_lookup import guid_by_qualified_name

            return guid_by_qualified_name(expert, c["qualified_name"]) is not None
        except Exception as exc:
            log.info(
                "bootstrap: canary lookup failed for %s (%s) — skipping heal, state unknown",
                batch.batch_id, exc,
            )
            return None

    # displayName canaries (no qualifiedName declared; a question term's qualifiedName is generated by Dr.Egeria):
    # a typed string search, exact, on displayName, GlossaryTerm unless the canary names its type (architect ruling
    # 2026-10-22). Two terms holding the name are UNREADABLE (None: no heal; a heal would re-run a CREATE document
    # keyed on display name and add a third). DEPRECATED terms count here: the canary asks "did this batch run",
    # and a heal on a retired term would re-create it.
    from resource_explorer.egeria_lookup import ExactValueAmbiguous, guid_by_exact_value

    try:
        return guid_by_exact_value(expert, c["display_name"], property_name="displayName",
                                   type_name=c.get("type") or "GlossaryTerm") is not None
    except ExactValueAmbiguous as exc:
        log.info("bootstrap: canary for %s is ambiguous (%s) — skipping heal, state unknown", batch.batch_id, exc)
        return None
    except Exception as exc:
        log.info(
            "bootstrap: canary lookup failed for %s (%s) — skipping heal, state unknown",
            batch.batch_id, exc,
        )
        return None


# ── heal ────────────────────────────────────────────────────────────────────

@dataclass
class DrEgeriaProcess:
    """What one `dr_egeria --process` run of one document returned. `ok` is True only when the process exited 0
    AND its summary table shows no FAILURE row (`command_outcome`, RE-HEAL-LEDGER-TRUST decision 3, 2026-11-07):
    the CLI exits 0 even when commands fail, and the heal used to read only the exit code. `detail` names the
    first failing command and Egeria's words. Per-command items are still `dr_egeria_runner`'s (it reads
    `stdout` itself)."""

    ok: bool
    detail: str
    stdout: str = ""
    stderr: str = ""


SOURCE_ADHOC_AS = "--as"
SOURCE_ADMIN_SESSION = "admin session"
SOURCE_STARTUP_HEAL = "start-up heal"
CHILD_TOKEN_ENV = "RE_DR_EGERIA_CHILD_TOKEN"
CHILD_PASSWORD_ENV = "RE_DR_EGERIA_CHILD_PASSWORD"


class NoDrEgeriaIdentity(ValueError):
    """No Egeria identity was supplied for a Dr.Egeria run. RE never lets the `dr_egeria` CLI choose one."""


@dataclass(frozen=True)
class DrEgeriaIdentity:
    """WHO a Dr.Egeria document is applied as, and where that identity came from. Always supplied by the caller.

    * `password` set: a named Egeria user with a password (an ad-hoc `--as` run, or the start-up heal's service
      account). It travels in the child's environment (`CHILD_PASSWORD_ENV`), never argv.
    * `token` set (no password): a signed-in person's Egeria bearer token (the admin route). It travels in the
      child's environment (`CHILD_TOKEN_ENV`), never argv.
    Either way the child is `resource_explorer.dr_egeria_child`, which builds its client through the factory.

    `source` is one of SOURCE_ADHOC_AS / SOURCE_ADMIN_SESSION / SOURCE_STARTUP_HEAL. Secrets are `repr=False`.
    """

    user: str
    source: str
    password: str = field(default="", repr=False)
    token: str = field(default="", repr=False)

    def __post_init__(self) -> None:
        if not (self.user or "").strip():
            raise NoDrEgeriaIdentity("no Egeria identity set; pass --as or sign in")
        if not (self.password or self.token):
            raise NoDrEgeriaIdentity(f"no credential for Egeria user {self.user!r}; pass --as or sign in")

    @property
    def announcement(self) -> str:
        return f"applying as {self.user} from {self.source}"


def dr_egeria_command(doc_name: str, identity: DrEgeriaIdentity, *, server: str, url: str) -> tuple[list[str], dict]:
    """The argv and the extra environment for one run. The identity is ALWAYS explicit and NO secret is on argv.

    `python -m resource_explorer.dr_egeria_child --server S --url U --userid USER DOC`, plus a one-key environment:
    the password (`CHILD_PASSWORD_ENV`) or the token (`CHILD_TOKEN_ENV`), whichever the identity holds. argv is
    visible in `ps` to local users for the life of the run; the environment is not."""
    argv = [sys.executable, "-m", "resource_explorer.dr_egeria_child", "--server", server, "--url", url,
            "--userid", identity.user, doc_name]
    if identity.password:
        return argv, {CHILD_PASSWORD_ENV: identity.password}
    return argv, {CHILD_TOKEN_ENV: identity.token}


def run_dr_egeria_document(doc: Path, *, identity: DrEgeriaIdentity, env: dict | None = None) -> DrEgeriaProcess:
    """THE Dr.Egeria processor: run one document through `resource_explorer.dr_egeria_child` (what pyegeria's
    `dr_egeria --process --summary-only` does, with a factory-built client so no secret is on argv).

    Used by the bootstrap heal (`_run_dr_egeria`, as the service account) and by the ad-hoc runner
    (`dr_egeria_runner`, as a named person), so there is one way RE executes a Dr.Egeria document. Runs as a
    subprocess from the document's own directory.

    **Who it applies as is the `identity` argument and nothing else.** There is no default: the identity Egeria
    recorded once did not match the identity RE had set, so RE now passes `--userid` and the credential
    explicitly on every call and never relies on what the CLI or its environment would pick. A missing identity
    is a `TypeError` here and a refusal in every caller.

    `env` replaces the child's environment when given; None inherits this process's (plus the child token for a
    token identity)."""
    if not isinstance(identity, DrEgeriaIdentity):
        raise NoDrEgeriaIdentity("no Egeria identity set; pass --as or sign in")
    from resource_explorer.config import get_config

    egeria = get_config().egeria
    argv, extra = dr_egeria_command(doc.name, identity, server=egeria.view_server, url=egeria.platform_url)
    log.info("bootstrap: running dr_egeria child, %s", identity.announcement)
    child_env = dict(env if env is not None else os.environ)
    child_env.pop(CHILD_TOKEN_ENV, None)           # exactly one secret reaches the child, whatever the parent holds
    child_env.pop(CHILD_PASSWORD_ENV, None)
    child_env.update(extra)
    try:
        proc = subprocess.run(
            argv,
            cwd=str(doc.parent),
            capture_output=True,
            text=True,
            timeout=HEAL_TIMEOUT_SECONDS,
            env=child_env,
        )
    except subprocess.TimeoutExpired:
        return DrEgeriaProcess(False, f"timed out after {HEAL_TIMEOUT_SECONDS}s")
    except Exception as exc:  # pragma: no cover - defensive
        return DrEgeriaProcess(False, f"{type(exc).__name__}: {exc}")

    stdout, stderr = proc.stdout or "", proc.stderr or ""
    if proc.returncode != 0:
        tail = (stderr or stdout).strip().splitlines()
        return DrEgeriaProcess(False, f"exit {proc.returncode}: {tail[-1] if tail else 'no output'}",
                               stdout, stderr)
    ok, detail = command_outcome(stdout)
    return DrEgeriaProcess(ok, detail, stdout, stderr)


def command_outcome(stdout: str) -> tuple[bool, str]:
    """RE-HEAL-LEDGER-TRUST decision 3: per-command failure is failure. The child exits 0 even when commands fail
    (2026-11-07: all 9 `Link Action to Action Executor` of database-steps.md failed with "Referenced element
    'ResourceExplorerSurvey' … not found" under an "OK | ok"), so exit 0 is read through dr_egeria's own summary
    table (`dr_egeria_runner._summary_rows`, the parse the runner's per-command items come from).

    (True, "N commands ok[, W warning]") when every row is SUCCESS or WARNING; (False, words naming the first
    failing command and Egeria's words, from the "Processing Errors" section when it has them) when any row is
    FAILURE; (False, …) when there is no summary table at all, because a run whose commands cannot be read is not
    known to have worked (undetermined is never success). A row with any other status word is counted and named,
    not treated as a failure: it is not an `error`."""
    from resource_explorer import dr_egeria_runner as runner

    rows = runner._summary_rows(stdout)
    if rows is None:
        tail = (runner._ANSI.sub("", stdout or "").strip().splitlines() or ["no output"])[-1][:200]
        return False, f"exit 0 but no per-command summary in dr_egeria's output (last line: {tail}): results not known"
    if not rows:
        return False, "exit 0 but dr_egeria's summary lists no commands: results not known"
    counts: dict[str, int] = {}
    failed: list[list[str]] = []
    for row in rows:
        word = (row[2] or "").strip().upper() or "EMPTY"
        counts[word] = counts.get(word, 0) + 1
        if word == "FAILURE":
            failed.append(row)
    tally = ", ".join(f"{n} {w.lower()}" for w, n in sorted(counts.items()))
    if not failed:
        return True, f"{len(rows)} command{'s' if len(rows) != 1 else ''}: {tally}"
    md_cmd, canonical, _st, _found, name, qn, message = failed[0]
    words = [message] if message else []
    for header, errs in runner._error_blocks(stdout):
        if runner._norm(header).startswith(runner._norm(canonical) + " ("):
            words.extend(errs)
            break
    what = f"{canonical or md_cmd}" + (f" ({qn or name})" if (qn or name) else "")
    return False, (f"{len(failed)} of {len(rows)} commands failed ({tally}); first: {what}: "
                   + ("; ".join(w for w in words if w) or "no words from Egeria"))


def heal_identity() -> DrEgeriaIdentity:
    """The identity a bootstrap heal applies documents as: RE's service account (`RE_DAEMON_USER_ID` and its
    password, read by `egeria_clients._daemon_credential()`). The only service-account case for Dr.Egeria."""
    from resource_explorer.egeria_clients import _daemon_credential

    try:
        user, password = _daemon_credential()
    except PermissionError as exc:          # NoServiceAccount: RE_DAEMON_USER_ID / its password not set
        raise NoDrEgeriaIdentity(str(exc)) from exc
    return DrEgeriaIdentity(user=user, source=SOURCE_STARTUP_HEAL, password=password)


def log_heal_identity_at_startup() -> dict:
    """At startup: log who the heal applies Dr.Egeria documents as, and where that identity comes from. Both are the
    same source (`RE_DAEMON_USER_ID` / `RE_DAEMON_USER_PASSWORD` via `_daemon_credential()`), so there is nothing to
    compare; a heal with no service account is logged as a loud warning. Never a password. Returns what it logged."""
    from resource_explorer.config import get_config

    source = "RE_DAEMON_USER_ID (environment or .env)"
    try:
        heal_user = heal_identity().user
    except NoDrEgeriaIdentity as exc:
        log.warning("bootstrap: the heal has NO service account and will not heal anything: %s", exc)
        return {"heal_user": "", "source": source, "set": False,
                "env_egeria_user": os.environ.get("EGERIA_USER", ""), "egeria_user_id": get_config().egeria.user_id}
    log.info("bootstrap: Dr.Egeria heal applies as %r, from %s", heal_user, source)
    return {"heal_user": heal_user, "source": source, "set": True,
            "env_egeria_user": os.environ.get("EGERIA_USER", ""), "egeria_user_id": get_config().egeria.user_id}


def _run_dr_egeria(doc: Path) -> tuple[bool, str]:
    """Execute one document for a heal, as the service account (`heal_identity()`), explicitly."""
    try:
        identity = heal_identity()
    except NoDrEgeriaIdentity as exc:
        return False, str(exc)
    log.info("bootstrap: %s", identity.announcement)
    result = run_dr_egeria_document(doc, identity=identity)
    return result.ok, result.detail


def _run_post_heal(batch: Batch) -> tuple[bool, str]:
    """Run a batch's post-heal repair script, if it declares one.

    Exists for the survey-definitions batch: a legitimate heal still duplicates
    step links, because Dr.Egeria's Link First/Next Process Step commands do not
    dedupe. Without this the batch would come back from a heal already broken.
    """
    spec = batch.post_heal or {}
    script = spec.get("script")
    if not script:
        return True, ""

    pkg_root = Path(__file__).resolve().parent.parent
    script_path = pkg_root / script
    if not script_path.is_file():
        return False, f"post_heal script not found: {script}"

    import sys

    try:
        proc = subprocess.run(
            [sys.executable, str(script_path), *[str(a) for a in (spec.get("args") or [])]],
            cwd=str(pkg_root),
            capture_output=True,
            text=True,
            timeout=HEAL_TIMEOUT_SECONDS,
        )
    except Exception as exc:
        return False, f"post_heal {type(exc).__name__}: {exc}"

    tail = (proc.stdout or proc.stderr or "").strip().splitlines()
    if proc.returncode != 0:
        return False, f"post_heal exit {proc.returncode}" + (f" — {tail[-1]}" if tail else "")
    return True, "post_heal ok" + (f" — {tail[-1]}" if tail else "")


def _run_post_heal_checks(batch: Batch) -> list[str]:
    """Run every report-only check a batch declares, after post_heal.

    Unlike `_run_post_heal`, a check's non-zero exit does not fail the batch
    heal — these scripts (e.g. reconcile_survey_definition_scopes.py's
    default report mode) never write to Egeria on this path; they surface
    drift a heal cannot see (ScopedBy links vs. an authored document is not a
    "branching" symptom, so it doesn't block SurveyDefinitionReader the way
    duplicate step edges do) for a person to act on. Returns one detail
    string per declared check, always — a script that fails to even run
    (missing file, timeout, non-zero exit) is reported here exactly like one
    that ran and found drift, never silently dropped.
    """
    details: list[str] = []
    pkg_root = Path(__file__).resolve().parent.parent
    for spec in batch.post_heal_checks:
        script = spec.get("script")
        if not script:
            continue
        script_path = pkg_root / script
        if not script_path.is_file():
            details.append(f"{script}: NOT FOUND")
            continue

        import sys as _sys

        try:
            proc = subprocess.run(
                [_sys.executable, str(script_path), *[str(a) for a in (spec.get("args") or [])]],
                cwd=str(pkg_root),
                capture_output=True,
                text=True,
                timeout=HEAL_TIMEOUT_SECONDS,
            )
        except Exception as exc:
            details.append(f"{script}: {type(exc).__name__}: {exc}")
            continue

        if proc.returncode == 0:
            tail = (proc.stdout or "").strip().splitlines()
            if tail:
                details.append(f"{script}: reconciled — {tail[-1]}")
            else:
                details.append(f"{script}: reconciled")
        else:
            tail = (proc.stdout or proc.stderr or "").strip().splitlines()
            details.append(
                f"{script}: drift found (exit {proc.returncode}) — {tail[-1] if tail else 'see log'}"
            )
    return details


def heal_batch(batch: Batch, *, waiver: str = "", requested_by: str = "") -> tuple[bool, str]:
    """Re-execute every document in a batch, in order, then its post-heal step.

    Stops at the first failing document: within a batch, file order encodes
    dependency order, so continuing past a failure would run commands whose
    prerequisites are missing — the same class of silent-partial-success this
    whole module exists to prevent.
    """
    if batch.runner == "dr_egeria_runner":
        ok, detail = _heal_with_runner(batch, waiver=waiver, requested_by=requested_by)
        if not ok:
            return False, detail
        # RE-HEAL-LEDGER-TRUST decision 5: the runner path runs its post_heal (engine-host: the executor-link
        # reconciler with --apply) and checks too; it used to return before them.
        return _after_documents(batch, detail)
    for filename in batch.files:
        ok, detail = _run_dr_egeria(batch.path / filename)
        if not ok:
            return False, f"{filename}: {detail}"
    return _after_documents(batch, "")


def _after_documents(batch: Batch, detail: str) -> tuple[bool, str]:
    """A batch's post_heal (a failure fails the heal) then its report-only checks, words appended to `detail`."""
    ok, post = _run_post_heal(batch)
    if not ok:
        return False, "; ".join(w for w in (detail, post) if w)
    words = [w for w in (detail, post) if w]
    words += _run_post_heal_checks(batch)
    return True, "; ".join(words) or "ok"


def _heal_with_runner(batch: Batch, *, waiver: str, requested_by: str) -> tuple[bool, str]:
    """Run each document of a `runner: dr_egeria_runner` batch through `dr_egeria_runner.run_document`, in order, as
    `heal_identity()`, with `waiver` (the canary was verified missing in this pass). Stops at the first document
    that ends in error or is refused. Returns (ok, the result words: documents run and command counts)."""
    from resource_explorer import dr_egeria_runner as runner

    try:
        identity = heal_identity()
    except NoDrEgeriaIdentity as exc:
        return False, f"no service account: {exc}"
    # Architect ruling Q2: a run in progress for ANY file of the batch refuses the whole pass before document 1.
    for filename in batch.files:
        try:
            live = runner.run_in_progress(batch.path / filename)
        except Exception as exc:  # noqa: BLE001 - cannot tell: do not start
            return False, f"not run · could not check for a run in progress of {filename}: {exc}"
        if live:
            return False, (f"not run · a run of {filename} is in progress (activity {live['id']} since "
                           f"{live.get('ts', '')}); nothing of this batch was started")
    counts: dict[str, int] = {}
    done = 0
    for filename in batch.files:
        try:
            out = runner.run_document(batch.path / filename, identity=identity, heal_waiver=waiver,
                                      requested_by=requested_by or SOURCE_STARTUP_HEAL)
        except Exception as exc:  # noqa: BLE001 - a refusal or a failure stops the batch, with its words
            return False, f"{filename}: not run · {exc}" + (f" · {_counts_words(counts, done)}" if done else "")
        for item in out.get("commands") or []:
            st = item.get("status", "") if isinstance(item, dict) else ""
            counts[st] = counts.get(st, 0) + 1
        done += 1
        if out.get("status") not in (runner.OK, runner.WARNING):
            return False, f"{filename}: {out.get('summary') or out.get('status')} · {_counts_words(counts, done)}"
    return True, _counts_words(counts, done)


def _counts_words(counts: dict[str, int], documents: int) -> str:
    parts = [f"{n} {st.replace('_', ' ')}" for st, n in sorted(counts.items()) if n]
    return f"{documents} document{'s' if documents != 1 else ''} run · " + (", ".join(parts) or "no commands")


#: RE-HEAL-LEDGER-TRUST decision 2: the repository identity a run row is stamped with (`metadata_collection_id` in
#: the row's detail, written by `dr_egeria_runner`), and the last one a heal read here, so the price line can filter
#: without an Egeria call. {"id": "", "at": ""} until a heal has read one.
_repository_seen: dict = {"id": "", "at": ""}


def repository_id_of(element) -> str:
    """Pure: the home metadataCollectionId in an element (or relationship) Egeria answered, "" when it has none.

    WHY this id (the brief let the builder pick it, 2026-11-07): it is the repository's own identity, the same on
    every element RE writes, and it answers with no extra client (`get_metadata_element_by_unique_name`, the reader
    the canary already uses). The platform origin (`catalogue_gateway.read_platform_origin`) is a BUILD string, the
    same for every server of that build. Neither changes on a database reset: `9905c3cb-…` was the id on 2026-10-20
    and is still the id after the 2026-11-07 DROP/CREATE, because Egeria keeps it in the server's configuration, not
    in the repository. So the stamp tells rows from ANOTHER repository apart (RE pointed at a different Egeria);
    it does NOT detect a reset. Decision 1 (every document verified live) is what makes a reset correct."""
    if not isinstance(element, dict):
        return ""
    header = element.get("elementHeader") if isinstance(element.get("elementHeader"), dict) else element
    origin = (header or {}).get("origin") or {}
    return str(origin.get("homeMetadataCollectionId") or "") if isinstance(origin, dict) else ""


def current_repository_id(batch: Batch, expert=None) -> str | None:
    """The metadataCollectionId of the repository holding `batch`'s canary (read from the canary element's header),
    or None when it cannot be read (no qualifiedName canary, canary absent, Egeria unreachable). One read; never
    raises. Records what it read in `_repository_seen`."""
    qn = (batch.canary or {}).get("qualified_name")
    if not qn:
        return None
    try:
        if expert is None:
            from resource_explorer.surveyors.survey_definition_reader import SurveyDefinitionReader

            expert = SurveyDefinitionReader()._connect_metadata_expert()
        found = repository_id_of(expert.get_metadata_element_by_unique_name(qn))
    except Exception as exc:  # noqa: BLE001 - not known: rows are then not filtered, and every document is verified
        log.info("bootstrap: repository id not read from %s (%s)", qn, exc)
        return None
    if found:
        _repository_seen.update(id=found, at=_now())
    return found or None


def _row_repository(row: dict) -> str:
    from resource_explorer import dr_egeria_runner as runner

    return str(runner._detail_of(row).get("metadata_collection_id") or "")


def applied_documents(batch: Batch, registry=None, *, collection_id: str | None = None,
                      ) -> tuple[list[str], list[dict]]:
    """THE read of which documents of `batch` have an ok (or warning) run row here: (wanted, ok_rows), `wanted` being
    every document as its row names it (`<batch id>/<file>`). The press's words, the Admin row's count (W67) and the
    completion (F55) all read this; nothing counts applied documents another way. Raises when the registry cannot
    be read (the callers say so; an unreadable history is never "nothing applied").

    Decision 2 (RE-HEAL-LEDGER-TRUST): a row stamped with a DIFFERENT repository id than `collection_id` (default:
    the last one a heal read, `_repository_seen`) is not an ok row. A row with no stamp (written before the stamp
    existed, or whose stamp could not be read) is kept: it is a hint either way, never the proof (decision 1)."""
    from resource_explorer import dr_egeria_runner as runner

    if registry is None:
        from resource_explorer.registry import ProjectRegistry

        registry = ProjectRegistry()
    current = collection_id if collection_id is not None else (_repository_seen.get("id") or "")
    wanted = [f"{batch.batch_id}/{f}" for f in batch.files]
    ok_rows = [r for r in registry.list_activity(operation=runner.OPERATION, limit=1000)
               if r.get("status") in (runner.OK, runner.WARNING) and not runner._detail_of(r).get("dry_run")
               and runner._detail_of(r).get("document") in wanted
               and not (current and _row_repository(r) and _row_repository(r) != current)]
    return wanted, ok_rows


def _other_repository_rows(batch: Batch, registry, current: str) -> int:
    """How many ok rows of `batch` were set aside because another repository wrote them (0 when `current` is "")."""
    if not current:
        return 0
    from resource_explorer import dr_egeria_runner as runner

    wanted = {f"{batch.batch_id}/{f}" for f in batch.files}
    return sum(1 for r in registry.list_activity(operation=runner.OPERATION, limit=1000)
               if r.get("status") in (runner.OK, runner.WARNING) and not runner._detail_of(r).get("dry_run")
               and runner._detail_of(r).get("document") in wanted
               and _row_repository(r) and _row_repository(r) != current)


def applied_count(batch: Batch, registry=None, *, collection_id: str | None = None) -> dict:
    """{applied, total, pending: [files], other_repository: n} from `applied_documents`, or {error} when the history
    cannot be read. `other_repository` counts the ok rows set aside because another repository wrote them."""
    try:
        if registry is None:
            from resource_explorer.registry import ProjectRegistry

            registry = ProjectRegistry()
        wanted, ok_rows = applied_documents(batch, registry, collection_id=collection_id)
        current = collection_id if collection_id is not None else (_repository_seen.get("id") or "")
        other = _other_repository_rows(batch, registry, current)
    except Exception as exc:  # noqa: BLE001 - the caller renders the error, never 0
        return {"error": f"run history not read ({type(exc).__name__})"}
    from resource_explorer import dr_egeria_runner as runner

    applied = {runner._detail_of(r).get("document") for r in ok_rows}
    out = {"applied": len(applied), "total": len(wanted),
           "pending": [f for f, w in zip(batch.files, wanted) if w not in applied]}
    if other:
        out["other_repository"] = other
    return out


def already_declared_words(batch: Batch, registry=None, *, verified: bool | None = None,
                           collection_id: str | None = None) -> str:
    """What a one-batch run answers when the canary is present and nothing is left to complete: "already declared ·
    content applied on <date>" (the newest ok/warning run row of the batch's first document), or that no run is
    recorded here, with the applied count.

    Decision 1 (RE-HEAL-LEDGER-TRUST): the date is the LEDGER's, so the words say whether Egeria was checked:
    `verified=True` adds "verified present" (every document's created elements were looked up and found),
    `verified=False` adds "NOT verified" (the pass stopped before it could look); None (the plain read) adds
    neither."""
    try:
        from resource_explorer import dr_egeria_runner as runner

        wanted, ok_rows = applied_documents(batch, registry, collection_id=collection_id)
    except Exception as exc:  # noqa: BLE001 - the words say what could not be read
        return f"already declared · run history not read ({type(exc).__name__})"
    applied = {runner._detail_of(r).get("document") for r in ok_rows}
    n, m = len(applied), len(wanted)
    # Architect ruling Q1 (2): how many of the batch's documents have an ok row, so a partial state is visible.
    # F55: the press itself completes the rest (`complete_batch`), so the CLI is no longer the advice here.
    count = f"{n} of {m} documents applied"
    mark = {True: " · verified present", False: " · NOT verified"}.get(verified, "")
    first = [r for r in ok_rows if runner._detail_of(r).get("document") == wanted[0]] if wanted else []
    if not first:
        return f"already declared · no run of its first document is recorded here{mark} · {count}"
    newest = max(first, key=lambda r: r.get("ts") or "")
    return f"already declared · content applied on {(newest.get('ts') or '')[:10]}{mark} · {count}"


# ── F55: complete a partial batch from the page ─────────────────────────────

ACTION_COMPLETED = "completed"
ACTION_COMPLETION_FAILED = "completion_failed"


def created_element_present(qualified_name: str, expert=None) -> bool | None:
    """Is the element `qualified_name` in Egeria: True / False verified, None when the lookup could not be made or
    answered (unreachable, ambiguous). The same unique-name read as the canary's (`egeria_lookup`), no type asked."""
    if expert is None:
        try:
            from resource_explorer.surveyors.survey_definition_reader import SurveyDefinitionReader

            expert = SurveyDefinitionReader()._connect_metadata_expert()
        except Exception as exc:  # noqa: BLE001 - cannot reach Egeria: not known
            log.info("bootstrap: cannot reach Egeria to look up %s (%s)", qualified_name, exc)
            return None
    try:
        from resource_explorer.egeria_lookup import guid_by_qualified_name

        return guid_by_qualified_name(expert, qualified_name) is not None
    except Exception as exc:  # noqa: BLE001 - ambiguous or failed: not known, never absent
        log.info("bootstrap: lookup of %s failed (%s) — not known", qualified_name, exc)
        return None


def _created_qualified_names(plan) -> list[str]:
    """The qualified names a document's Dr.Egeria `Create …` commands make (its own created elements). The pyegeria
    steps are find-or-create and are not counted; links and classifications create no named element."""
    return [c.element for c in plan.dr_egeria if c.command.startswith("Create ") and c.element]


def complete_batch(batch: Batch, *, requested_by: str = "", registry=None) -> tuple[str, str]:
    """F55, as RE-HEAL-LEDGER-TRUST decision 1 (2026-11-07) revised it: the canary is PRESENT; every document of
    `batch` is VERIFIED against Egeria, applied or pending. **The ledger is a hint, Egeria is the truth.**

    For each document, its own created elements (`_created_qualified_names`) are looked up:
      * all present: skipped, named "verified present" (whatever the ledger says);
      * all absent: run, in order, through the runner with a waiver (the heal lock is held by the caller); when the
        ledger had an ok row for it the words say so: "ledger says applied on <date> but <qn> is absent: re-applying"
        (2026-11-07: the ledger survived a reset that Egeria did not, and "8 of 8 applied" hid two never-run
        documents);
      * some present, some absent: NOT run (its links are not idempotent) and named, for a person;
      * no created element to look up (a links-only document): the ledger decides, an ok row skips it.
    A lookup that cannot answer refuses the whole pass before any write (undetermined is never absent).
    (action, words): `present` (nothing to run, or refused with the reason), `completed`, `completion_failed`."""
    from resource_explorer import dr_egeria_runner as runner

    if registry is None:
        from resource_explorer.registry import ProjectRegistry

        registry = ProjectRegistry()
    repo_id = current_repository_id(batch)

    def declared(verified: bool | None) -> str:
        return already_declared_words(batch, registry, verified=verified, collection_id=repo_id)

    try:
        _wanted, ok_rows = applied_documents(batch, registry, collection_id=repo_id)
    except Exception:  # noqa: BLE001 - the words say the history was not read; nothing is run on an unread history
        return "present", declared(False)
    newest: dict[str, str] = {}
    for r in ok_rows:
        doc = runner._detail_of(r).get("document", "")
        if (r.get("ts") or "") > newest.get(doc, ""):
            newest[doc] = r.get("ts") or ""
    try:
        identity = heal_identity()
    except NoDrEgeriaIdentity as exc:
        return "present", f"{declared(False)} · not completed: no service account ({exc})"
    for filename in batch.files:
        try:
            live = runner.run_in_progress(batch.path / filename)
        except Exception as exc:  # noqa: BLE001 - cannot tell: do not start
            return "present", (f"{declared(False)} · not completed: could not check for a run "
                               f"in progress of {filename}: {exc}")
        if live:
            return "present", (f"{declared(False)} · not completed: a run of {filename} is in "
                               f"progress (activity {live['id']} since {live.get('ts', '')}); nothing was started")
    # Decide every document BEFORE the first write: a lookup that cannot answer refuses the whole pass.
    to_run: list[str] = []
    verified_present: list[str] = []
    partly: list[str] = []
    ledger_only: list[str] = []
    reapply: list[str] = []
    verified_at = _now()
    for filename in batch.files:
        try:
            plan = runner.plan_document(batch.path / filename)
        except Exception as exc:  # noqa: BLE001
            return "present", f"{declared(False)} · not completed: {filename} could not be planned ({exc})"
        if plan.errors:
            return "present", (f"{declared(False)} · not completed: {filename} is not valid "
                               f"({'; '.join(plan.errors)})")
        ledger_ts = newest.get(f"{batch.batch_id}/{filename}", "")
        names = _created_qualified_names(plan)
        if not names:
            (ledger_only if ledger_ts else to_run).append(filename)
            continue
        present_names, absent_names = [], []
        for qn in names:
            answer = created_element_present(qn)
            if answer is None:
                return "present", (f"{declared(False)} · not completed: could not verify {filename}'s elements in "
                                   f"Egeria ({qn} could not be looked up) · nothing run")
            (present_names if answer else absent_names).append(qn)
        if not absent_names:
            verified_present.append(filename)
        elif present_names:
            partly.append(f"{filename} ({', '.join(present_names)} present; {', '.join(absent_names)} absent)")
        else:
            to_run.append(filename)
            if ledger_ts:
                reapply.append(f"ledger says {filename} applied on {ledger_ts[:10]} but {absent_names[0]} is absent: "
                               "re-applying")
    notes = [w for w in (
        (f"skipped {len(verified_present)} verified present: " + ", ".join(verified_present)) if verified_present
        else "",
        (f"skipped {len(ledger_only)} with no created element to verify (ledger says applied): "
         + ", ".join(ledger_only)) if ledger_only else "",
        ("NOT run, partly present (links are not idempotent; run by hand): " + ", ".join(partly)) if partly else "",
    ) if w]
    if not to_run:
        words = " · ".join([declared(not partly), "nothing left to run"] + notes)
        if batch.post_heal or batch.post_heal_checks:
            # Decision 5: a batch whose elements are all present can still be missing its links (2026-11-07: the
            # nine executor links of database-steps.md failed while its types were created by hand); the press
            # runs the batch's reconcilers, inside the heal lock, whatever the documents needed.
            _ok, post = _after_documents(batch, "")
            words = f"{words} · {post}"
        return "present", words
    waiver = (f"completing the {batch.batch_id} batch: canary present, {len(to_run)} document(s) whose created "
              f"elements were verified absent at {verified_at}"
              + (f" · pressed by {requested_by}" if requested_by else ""))
    ran: list[str] = []
    counts: dict[str, int] = {}
    for filename in to_run:
        try:
            out = runner.run_document(batch.path / filename, identity=identity, heal_waiver=waiver,
                                      requested_by=requested_by or SOURCE_STARTUP_HEAL, registry=registry)
        except Exception as exc:  # noqa: BLE001 - a refusal or a failure stops the pass, with its words
            return ACTION_COMPLETION_FAILED, (f"completing the batch stopped at {filename}: not run · {exc}"
                                              + (f" · ran {', '.join(ran)}" if ran else ""))
        for item in out.get("commands") or []:
            st = item.get("status", "") if isinstance(item, dict) else ""
            counts[st] = counts.get(st, 0) + 1
        ran.append(filename)
        if out.get("status") not in (runner.OK, runner.WARNING):
            return ACTION_COMPLETION_FAILED, (f"completing the batch stopped at {filename}: "
                                              f"{out.get('summary') or out.get('status')} · "
                                              f"{_counts_words(counts, len(ran))}")
    words = " · ".join([f"completed the batch: ran {', '.join(ran)}"] + reapply + notes
                       + [_counts_words(counts, len(ran))])
    if batch.post_heal or batch.post_heal_checks:
        post_ok, post = _after_documents(batch, "")
        words = f"{words} · {post}"
        if not post_ok:
            return ACTION_COMPLETION_FAILED, words
    return ACTION_COMPLETED, words


def batch_price(batch_id: str, docs_dir: Path = DOCS_DIR, registry=None) -> dict:
    """What a one-batch run will do, read from its documents (no Egeria call): for Admin › Repair's price line.

    {documents, engines, services, governance_action_types, processes, applying_as, seconds, self_heal, words}.
    `seconds` sums the newest recorded run of each document (None when none is recorded here)."""
    from datetime import datetime as _dt

    batch = next((b for b in discover_batches(docs_dir) if b.batch_id == batch_id), None)
    if batch is None:
        raise UnknownBatch(batch_id)
    engines, services = set(), set()
    gats = processes = 0
    for f in batch.files:
        doc = batch.path / f
        text = doc.read_text() if doc.is_file() else ""
        gats += sum(1 for line in text.splitlines() if line.strip() == "## Create Governance Action Type")
        processes += sum(1 for line in text.splitlines() if line.strip() == "## Create Governance Action Process")
        steps = doc.with_name(doc.stem + ".pyegeria-steps.json")
        if steps.is_file():
            try:
                for step in json.loads(steps.read_text()).get("steps") or []:
                    if step.get("command") == "Create Survey Action Engine":
                        engines.add(step.get("qualified_name"))
                    elif step.get("command") == "Create Survey Action Service":
                        services.add(step.get("qualified_name"))
            except (OSError, ValueError):
                pass
    try:
        applying_as = heal_identity().user
    except NoDrEgeriaIdentity:
        applying_as = ""
    seconds = None
    try:
        from resource_explorer import dr_egeria_runner as runner

        if registry is None:
            from resource_explorer.registry import ProjectRegistry

            registry = ProjectRegistry()
        newest: dict[str, dict] = {}
        for r in registry.list_activity(operation=runner.OPERATION, limit=1000):
            d = runner._detail_of(r)
            doc_rel = d.get("document", "")
            if not doc_rel.startswith(batch_id + "/") or d.get("dry_run") or not d.get("finished_at"):
                continue
            if doc_rel not in newest or (r.get("ts") or "") > (newest[doc_rel].get("ts") or ""):
                newest[doc_rel] = r
        total = 0.0
        for r in newest.values():
            total += max(0.0, (_dt.fromisoformat(runner._detail_of(r)["finished_at"])
                               - _dt.fromisoformat(r["ts"])).total_seconds())
        seconds = round(total) if newest else None
    except Exception:  # noqa: BLE001 - the time is then "not measured here"
        seconds = None
    n = len(batch.files)
    # W67: the applied count rides on the price (read once, when the Repair row loads), from the SAME run-row read
    # the press's words use (`applied_documents`), so a partial declaration is visible without a press.
    applied = applied_count(batch, registry)
    words = (f"runs {n} Dr.Egeria document{'s' if n != 1 else ''} in order as "
             f"{applying_as or 'NO service account (RE_DAEMON_USER_ID unset): refused'} · creates "
             f"{len(engines)} engine, {len(services)} services, {gats} governance action types, "
             f"{processes} process{'es' if processes != 1 else ''} · "
             + (f"about {seconds} s" if seconds is not None else "time not measured here yet")
             + " · with the engine present, runs only the documents whose elements are verified absent"
             + (f" · automatic heal: {'on' if batch.opted_in else 'off'} ({batch.opt_in})" if batch.opt_in else ""))
    return {"documents": n, "engines": len(engines), "services": len(services), "governance_action_types": gats,
            "processes": processes, "applying_as": applying_as, "seconds": seconds,
            "self_heal": ({"key": batch.opt_in, "on": batch.opted_in, "interval_seconds": CHECK_INTERVAL_SECONDS}
                          if batch.opt_in else None),
            "documents_applied": applied, "documents_applied_words": applied_words(applied),
            "words": words}


def applied_words(applied: dict) -> str:
    """"N of M documents applied", or why the count is not known — never "0" for an unread history (W67)."""
    if "error" in applied:
        return f"documents applied: not known ({applied['error']})"
    other = applied.get("other_repository")
    return (f"{applied['applied']} of {applied['total']} documents applied"
            + (f" · {other} run row{'s' if other != 1 else ''} from another repository ignored" if other else ""))


# ── orchestration ───────────────────────────────────────────────────────────

def check_and_heal(docs_dir: Path = DOCS_DIR, force: bool = False, *, only: str = "",
                   requested_by: str = "") -> dict:
    """Check every batch and heal the missing ones, in declared order.

    force=True re-runs every batch regardless of canary state. It exists for the
    admin "run everything" action and is deliberately NOT the default: for a
    batch with idempotent=false a forced re-run duplicates relationships and
    takes the Survey Definition out of service, so callers must opt in
    explicitly and surface a confirmation to the user.

    only=<batch id> checks and heals that ONE batch (the Admin press), whatever its opt-in setting says, never
    forced (ValueError with force), past the consecutive-failure guard; UnknownBatch when no such batch exists.
    `requested_by` is recorded on the runner's rows. An opt-in batch that is off is never healed by a pass that
    does not name it, forced or not.
    """
    global _reinitializing

    if only and force:
        raise ValueError("a one-batch run is never forced")
    if only and only not in {b.batch_id for b in discover_batches(docs_dir)}:
        raise UnknownBatch(only)

    # One pass at a time in this process, whoever calls (the route, the automatic loop, the CLI). Non-blocking: a
    # pass that finds it held does nothing and says so, and must not touch `_reinitializing`, which belongs to the
    # winner (the loser used to clear it in its finally).
    if not _heal_lock.acquire(blocking=False):
        return {"batches": {}, "running": True}
    try:
        return _check_and_heal_locked(docs_dir, force, only=only, requested_by=requested_by)
    finally:
        _heal_lock.release()


def _check_and_heal_locked(docs_dir: Path, force: bool, *, only: str = "", requested_by: str = "") -> dict:
    global _reinitializing, _healing_batch

    every = discover_batches(docs_dir)
    batches = [b for b in every if not only or b.batch_id == only]
    results: dict[str, dict] = {}
    #: Decision 4: each batch's state as THIS pass left it (present | missing | opted_out | unknown | failed |
    #: blocked), so a dependent batch is healed only once its requirement is present in the same pass.
    pass_state: dict[str, str] = {}
    _reinitializing = True
    try:
        for batch in batches:
            with _status_lock:
                st = _status.setdefault(batch.batch_id, BatchStatus())

            opted_out = not batch.opted_in and batch.batch_id != only
            # An opted-out batch is still READ (so RE can say it is missing), never forced, never healed.
            batch_force = force and not opted_out
            if st.consecutive_failures >= MAX_CONSECUTIVE_FAILURES and not force and not only and not opted_out:
                results[batch.batch_id] = {"action": "skipped", "reason": "too many consecutive failures"}
                pass_state[batch.batch_id] = "failed"
                continue

            # Tri-state: True/False are verified answers, None means the check
            # could not reach Egeria. None MUST be handled explicitly — a bare
            # `if present:` would treat it as falsy and heal during an outage,
            # precisely the behaviour failing open exists to prevent.
            state = False if batch_force else canary_present(batch)
            now = _now()
            with _status_lock:
                st.last_checked_at = now
                if state is None:
                    st.last_check_error = "could not reach Egeria"
                    # Leave st.present untouched: the previous verified answer
                    # is still the best information available, and overwriting
                    # it with a guess is what made a wiped catalog look healthy.
                else:
                    st.last_check_error = ""
                    st.last_verified_at = now
                    if not batch_force:
                        st.present = state
                    if batch_force:
                        verified_missing_at = ""
                    else:
                        verified_missing_at = now if state is False else ""

            if state is None:
                results[batch.batch_id] = {"action": "unknown", "reason": (
                    "could not check Egeria: could not reach Egeria" if batch.batch_id == only
                    else "could not reach Egeria")}
                pass_state[batch.batch_id] = STATE_UNKNOWN
                continue

            if opted_out:
                results[batch.batch_id] = {
                    "action": STATE_OPTED_OUT,
                    "reason": f"{batch.opt_in} is off · canary {'present' if state else 'missing'} · not healed"}
                pass_state[batch.batch_id] = STATE_PRESENT if state else STATE_OPTED_OUT
                continue

            # Decision 4: a batch that would WRITE (heal a missing canary, or complete a present one from the press)
            # runs only when every batch it requires is present, in this pass or, for a one-batch run, by a live
            # read. Otherwise nothing of it runs: its executor links would target an engine that is not there.
            if batch.requires and (not state or batch.batch_id == only):
                blocker = _blocking_requirement(batch, pass_state, every)
                if blocker:
                    req, req_state = blocker
                    reason = (f"blocked by {req} ({req_state}): its steps link to what {req} declares, so nothing of "
                              f"this batch was run")
                    log.info("bootstrap: %s %s", batch.batch_id, reason)
                    with _status_lock:
                        st.last_heal_result = reason
                    results[batch.batch_id] = {"action": "blocked", "blocked_by": req, "reason": reason}
                    pass_state[batch.batch_id] = "blocked"
                    continue

            if state:
                if batch.batch_id == only:
                    # F55: a present canary no longer only refuses — the documents with no ok row whose elements are
                    # verified absent are run (the rest skipped and named); `present` when nothing is left or it
                    # could not be verified.
                    _healing_batch = batch.batch_id
                    try:
                        action, words = complete_batch(batch, requested_by=requested_by)
                    finally:
                        _healing_batch = ""
                    if action != "present":
                        with _status_lock:
                            st.last_healed_at = _now()
                            st.last_heal_result = "ok" if action == ACTION_COMPLETED else words
                    results[batch.batch_id] = {"action": action, "reason": words}
                else:
                    results[batch.batch_id] = {"action": "ok", "reason": "canary present"}
                pass_state[batch.batch_id] = STATE_PRESENT
                continue

            try:
                heal_identity()
            except NoDrEgeriaIdentity as exc:
                # Nothing to heal as: say so on the status the endpoint returns, and do not count it as a heal that
                # ran and failed (that would trip the consecutive-failure guard on a configuration gap).
                reason = f"no service account: {exc}"
                log.warning("bootstrap: %s missing but not healed — %s", batch.batch_id, reason)
                with _status_lock:
                    st.last_healed_at = _now()
                    st.last_heal_result = reason
                results[batch.batch_id] = {"action": "failed", "reason": reason}
                pass_state[batch.batch_id] = STATE_MISSING
                continue
            log.info("bootstrap: %s missing — healing (%d file(s))", batch.batch_id, len(batch.files))
            qn = (batch.canary or {}).get("qualified_name") or (batch.canary or {}).get("display_name") or "?"
            waiver = (f"canary {qn} verified missing at {verified_missing_at}"
                      + (f" · pressed by {requested_by}" if requested_by else " · automatic heal")
                      if verified_missing_at else "")
            _healing_batch = batch.batch_id
            try:
                ok, detail = heal_batch(batch, waiver=waiver, requested_by=requested_by) if batch.runner \
                    else heal_batch(batch)
            finally:
                _healing_batch = ""
            n_files = len(batch.files)
            files_word = f"{n_files} file" if n_files == 1 else f"{n_files} files"
            # Re-check rather than assuming the heal worked: a canary that never
            # resolves is exactly how an infinite heal loop starts.
            recheck = canary_present(batch) if ok else False
            words = detail if detail and detail != "ok" else ""
            if not ok:
                log.warning("bootstrap: %s heal failed · %s", batch.batch_id, detail)
            elif recheck is True:
                log.info("bootstrap: %s healed · %s%s · canary verified", batch.batch_id, files_word,
                         f" · {words}" if words else "")
            elif recheck is False:
                log.warning("bootstrap: %s heal ran but the canary is still missing%s",
                            batch.batch_id, f" · {words}" if words else "")
            else:
                log.info("bootstrap: %s healed · %s · not verified (could not reach Egeria)%s",
                         batch.batch_id, files_word, f" · {words}" if words else "")
            with _status_lock:
                st.last_healed_at = _now()
                st.last_heal_result = "ok" if ok else detail
                # The guard has to key off the *verified* outcome (recheck),
                # not whether dr_egeria's process exited zero (ok) — those are
                # different questions. A batch can heal "successfully" every
                # cycle (ok=True) while its canary never actually resolves
                # (recheck=False), which is precisely the infinite-heal-loop
                # case this counter exists to catch (module docstring). Keying
                # on `ok` instead reset the counter to 0 on every such cycle
                # and the guard never fired — confirmed live 2026-09-07 on a
                # deployment where foundations/survey-definitions/governance-
                # metrics re-healed every ~10 minutes for 6+ hours straight,
                # each cycle re-running all 10 (idempotent=false) Survey
                # Definition documents, relying entirely on post_heal dedup to
                # clean up the resulting duplicate step links every time.
                # recheck is None (heal ran, but Egeria was unreachable for
                # the verification call) is deliberately left unchanged —
                # matching this module's tri-state policy that "could not
                # determine" is not evidence of success or failure.
                if recheck is True:
                    st.consecutive_failures = 0
                elif recheck is False:
                    st.consecutive_failures += 1
                if recheck is None:
                    st.last_check_error = "could not reach Egeria"
                else:
                    st.last_check_error = ""
                    st.last_verified_at = _now()
                    st.present = recheck
            if not ok:
                results[batch.batch_id] = {"action": "failed", "reason": detail}
            elif recheck is True:
                results[batch.batch_id] = {"action": "healed", "reason": detail}
            elif recheck is False:
                results[batch.batch_id] = {"action": "failed", "reason": f"heal ran but the canary is still missing{f' · {words}' if words else ''}"}
            else:
                results[batch.batch_id] = {"action": "healed", "reason": f"{words} · not verified (could not reach Egeria)" if words else "not verified (could not reach Egeria)"}
            pass_state[batch.batch_id] = (STATE_PRESENT if ok and recheck is True
                                          else STATE_UNKNOWN if ok and recheck is None else "failed")
    finally:
        _reinitializing = False
        _healing_batch = ""

    return {"batches": results}


def _blocking_requirement(batch: Batch, pass_state: dict[str, str], every: list[Batch]) -> tuple[str, str] | None:
    """The first requirement of `batch` that is not present, with its state, or None when all are present. A
    requirement this pass has already decided is taken from `pass_state`; one it has not (a one-batch run) is read
    live by its canary (`canary_present`, tri-state: None is "unknown", never present)."""
    by_id = {b.batch_id: b for b in every}
    for req in batch.requires:
        state = pass_state.get(req)
        if state is None:
            other = by_id.get(req)
            if other is None:
                return req, "no such batch on disk"
            answer = canary_present(other)
            state = {True: STATE_PRESENT, False: STATE_MISSING}.get(answer, STATE_UNKNOWN)
            if state == STATE_MISSING and not other.opted_in:
                state = STATE_OPTED_OUT
        if state != STATE_PRESENT:
            if state == STATE_OPTED_OUT:
                other = by_id.get(req)
                state = f"opted_out: {other.opt_in if other else '?'} is off and it is missing"
            return req, state
    return None


def _state_of(batch: Batch, st: BatchStatus) -> str:
    """present | missing | unknown from the last verified answer; opted_out for an opt-in batch that is off and has
    no verified answer yet. The engine-host batch also weighs the engine host's own sweep (newest answer wins)."""
    present = st.present
    if batch.batch_id == ENGINE_HOST_BATCH:
        try:
            from resource_explorer import engine_host

            present = engine_host.engine_declared()
        except Exception:  # noqa: BLE001 - fall back to this module's own answer
            present = st.present
    if present is True:
        return STATE_PRESENT
    if present is False:
        return STATE_MISSING
    return STATE_OPTED_OUT if not batch.opted_in else STATE_UNKNOWN


SOURCE_BOOTSTRAP_CHECK = "bootstrap check"
SOURCE_ENGINE_HOST = "engine host"


def _checked_of(batch: Batch, st: BatchStatus) -> tuple[str, str]:
    """When the state was last verified, and by whom (Architect ruling Q4): ("", "") when nothing has answered."""
    mine = (st.last_verified_at, SOURCE_BOOTSTRAP_CHECK) if st.present is not None else ("", "")
    if batch.batch_id != ENGINE_HOST_BATCH:
        return mine
    try:
        from resource_explorer import engine_host

        sweep = engine_host.last_engine_answer()
    except Exception:  # noqa: BLE001
        return mine
    if sweep.get("present") is not None and (sweep.get("at") or "") >= (mine[0] or ""):
        return sweep["at"], SOURCE_ENGINE_HOST
    return mine


def _engine_host_fields() -> dict:
    """The engine-host batch's extra status: when the engine host's sweep last answered, and whether it runs."""
    try:
        from resource_explorer import engine_host

        answer = engine_host.last_engine_answer()
        return {"last_sweep_at": answer.get("at") or "", "engine_host_on": engine_host.engine_host_enabled()}
    except Exception:  # noqa: BLE001
        return {"last_sweep_at": "", "engine_host_on": None}


def get_status(docs_dir: Path = DOCS_DIR) -> dict:
    """Status for the admin banner / status endpoint.

    `present` is the last *verified* answer and may be stale; `reachable` says
    whether the most recent attempt could actually reach Egeria, and
    `last_verified_at` says when `present` was last known to be true of the
    real server. Consumers must show a stale answer as stale rather than as
    fact — reporting an unreachable check as healthy is the specific bug this
    shape exists to prevent.
    """
    out = {}
    any_unreachable = False
    for batch in discover_batches(docs_dir):
        with _status_lock:
            st = _status.get(batch.batch_id, BatchStatus())
        reachable = not st.last_check_error
        any_unreachable = any_unreachable or not reachable
        state = _state_of(batch, st)
        checked_at, source = _checked_of(batch, st)
        out[batch.batch_id] = {
            "display_name": batch.display_name,
            "state": state,
            "checked_at": checked_at,
            "source": source,
            "opt_in": ({"key": batch.opt_in, "on": batch.opted_in} if batch.opt_in else None),
            "healing": _healing_batch == batch.batch_id,
            "present": st.present,
            "reachable": reachable,
            "last_checked_at": st.last_checked_at,
            "last_verified_at": st.last_verified_at,
            "last_check_error": st.last_check_error,
            "last_healed_at": st.last_healed_at,
            "last_heal_result": st.last_heal_result,
            "consecutive_failures": st.consecutive_failures,
            "idempotent": batch.idempotent,
            "file_count": len(batch.files),
        }
        if batch.batch_id == ENGINE_HOST_BATCH:
            out[batch.batch_id].update(_engine_host_fields())
    with _prefect_pool_status_lock:
        pool_st = _prefect_pool_status

    from resource_explorer.investigation_purposes import status as _purposes_status
    from resource_explorer.surveyors.database.bootstrap_data_classes import status as _dc_status

    return {
        "reinitializing": _reinitializing,
        "healing": _healing_batch,
        "egeria_reachable": not any_unreachable,
        "batches": out,
        # The data-class seed's last outcome ("data classes: present, 6 sets" / "created, …" /
        # "could not check · why").
        "data_classes": _dc_status(),
        # The investigation-purpose seed's last outcome (`investigation_purposes.py`).
        "investigation_purposes": _purposes_status(),
        # 2026-09-28 — resource-explorer-pool worker liveness, reported
        # alongside the Dr.Egeria batch status the admin banner already
        # reads, so a missing/offline Prefect worker is a monitored
        # condition rather than something discovered by a confusing run
        # failure or silent local fallback.
        # 2026-11-13: live vs registered; `worker_count` is the deprecated alias of live_count.
        # Counts are None until a check has reached Prefect, so an unread or unreachable pool is
        # never shown as an empty one.
        "prefect_pool": {
            "reachable": pool_st.reachable,
            "live_count": pool_st.live_count if pool_st.reachable else None,
            "registered_count": pool_st.registered_count if pool_st.reachable else None,
            "never_heard_from": pool_st.never_heard_from if pool_st.reachable else None,
            # False: the server answered the pool does not exist. None: not known (unread or unreachable).
            "pool_exists": False if pool_st.pool_exists is False else (True if pool_st.reachable else None),
            "worker_count": pool_st.worker_count if pool_st.reachable else None,
            "summary": pool_st.summary,
            "runs_locally_instead": list(pool_st.runs_locally_instead),
            "parity_unchecked": list(pool_st.parity_unchecked),
            "dispatch_to": pool_st.dispatch_to,
            "dispatch_refused": pool_st.dispatch_refused,
            "workers_elsewhere": list(pool_st.workers_elsewhere),
            "workers_elsewhere_error": pool_st.workers_elsewhere_error,
            "runs_locally_words": (unreachable_words(pool_st.runs_locally_instead)
                                   if pool_st.reachable is False
                                   else runs_locally_words(pool_st.runs_locally_instead)),
            # With Prefect off every step runs locally by configuration: nothing to warn about.
            "enabled": _prefect_enabled(),
            # Just started and no usable worker yet: "checking", not a warning.
            "starting": _prefect_starting(pool_st),
            "last_heartbeat": pool_st.last_heartbeat,
            "last_checked_at": pool_st.last_checked_at,
            "last_check_error": pool_st.last_check_error,
        },
    }


# ── data classes ────────────────────────────────────────────────────────────

def _data_class_pass(registry=None):
    """RE's data-class seed (`surveyors/database/bootstrap_data_classes.py`): its own canary (one
    typed read), healed only when absent, outcome logged and recorded as an activity row when it
    changes. Never raises."""
    try:
        from resource_explorer.surveyors.database.bootstrap_data_classes import (
            check_and_heal_data_classes,
        )

        return check_and_heal_data_classes(registry=registry)
    except Exception:  # pragma: no cover - check_and_heal_data_classes never raises
        log.exception("bootstrap: data-class pass failed")
        return None


def _purposes_pass(registry=None):
    """The investigation-purposes list (`investigation_purposes.py`): Egeria holds it (owner ruling
    2026-10-13); this pass creates the set and its values when missing, under its own canary, and refreshes
    the reader's cache. Never raises."""
    try:
        from resource_explorer.investigation_purposes import check_and_heal_purposes

        return check_and_heal_purposes(registry=registry)
    except Exception:  # pragma: no cover - check_and_heal_purposes never raises
        log.exception("bootstrap: investigation-purposes pass failed")
        return None


# ── scheduler ───────────────────────────────────────────────────────────────

def _loop(docs_dir: Path, interval: int, stop: threading.Event) -> None:
    from resource_explorer.egeria_clients import Daemon, DaemonReason, NoServiceAccount, acting_as

    global _monitor_started_at
    _monitor_started_at = time.monotonic()
    while not stop.is_set():
        try:
            with acting_as(Daemon(DaemonReason.BOOTSTRAP)):
                check_and_heal(docs_dir)
        except NoServiceAccount as exc:
            log.warning("bootstrap: check pass skipped: %s", exc)      # a setting to fill in, not a fault to trace
        except Exception:
            # Never let a bad pass kill the loop — the next tick should still
            # get a chance to notice and repair a reset.
            log.exception("bootstrap: check pass failed")
        # After the Dr.Egeria batches: the data-class seed. Leader-elected with this loop
        # (LOCK_BOOTSTRAP), so it runs at start and after every Egeria reset, once per deployment.
        _data_class_pass()
        _purposes_pass()
        try:
            check_prefect_pool_workers()
        except Exception:
            # Same tolerance as the batch-heal pass above — a worker-liveness
            # check that itself throws must not stop future ticks either.
            log.exception("bootstrap: Prefect pool worker check failed")
        _wait_for_next_pass(interval, stop)


def _wait_for_next_pass(interval: int, stop: threading.Event) -> None:
    """Wait out `interval`, asking the Prefect pool alone again every PREFECT_RECHECK_SECONDS while its last answer
    is a warning. The full pass keeps its own interval, and a state that lasts is logged once
    (`check_prefect_pool_workers`). Returns as soon as `stop` is set."""
    deadline = time.monotonic() + interval
    while True:
        remaining = deadline - time.monotonic()
        recheck = prefect_pool_needs_recheck(_prefect_pool_status) and remaining > PREFECT_RECHECK_SECONDS
        if stop.wait(PREFECT_RECHECK_SECONDS if recheck else max(0, remaining)) or not recheck:
            return
        try:
            check_prefect_pool_workers()
        except Exception:
            log.exception("bootstrap: Prefect pool worker check failed")
            stop.wait(max(0, deadline - time.monotonic()))
            return


def start_scheduler(docs_dir: Path = DOCS_DIR, interval: int = CHECK_INTERVAL_SECONDS) -> None:
    """Start the background check loop. Never blocks or fails startup.

    A daemon thread rather than an asyncio task, matching scheduler.py's
    existing precedent for request-independent background work in this codebase,
    and because the heal itself is blocking subprocess work.
    """
    global _stop_event, _thread
    if _thread is not None and _thread.is_alive():
        return
    _stop_event = threading.Event()
    _thread = threading.Thread(
        target=_loop,
        args=(docs_dir, interval, _stop_event),
        daemon=True,
        name="resource-explorer-bootstrap",
    )
    _thread.start()
    log.info("bootstrap: monitor started (every %ss)", interval)


def stop_scheduler() -> None:
    global _stop_event, _thread
    if _stop_event is not None:
        _stop_event.set()
    _thread = None
