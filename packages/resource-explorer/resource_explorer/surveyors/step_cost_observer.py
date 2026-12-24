"""What a step actually cost, against what it declared.

Three cost mis-declarations turned up in one week, and no test could have
caught any of them because every one was a *declaration* that disagreed with
*behaviour*:

  * `repo_classification` declared `fetch_cost="none"` and called the GitHub
    API — ~10 minutes per repo against a tier whose defining property is zero
    fetch (CLAUDE.md rule 17). It was found by noticing a corpus run had done
    3 repos in 10 minutes, not by any check.
  * `repo_manifest_parse` declared `compute_cost="medium"` and measures like
    `repo_file_inventory`, which is `low` — so `max_compute_cost="low"` runs
    excluded it from the very tier it was added to serve.
  * A timing was reported for `resolve_doc_locations()` when the thing that
    runs is `build_report()` — out by 8x, in the flattering direction.

The common cause is that a cost tier is a guess made when a step is authored
and nothing measures it afterwards. `tests/test_analysis_catalog_reader.py`'s
zero-fetch guard checks `requires_resources`, not `fetch_cost`, and a step can
satisfy it while opening sockets — a guard that can be satisfied by declaring
one thing and doing another is not a guard.

**This reports; it never corrects.** Auto-updating a declaration from an
observation would have silently absorbed the `repo_classification` bug: a step
that suddenly starts fetching is sometimes a regression worth seeing, not a
label worth rewriting. Observed and declared are recorded side by side and the
disagreement is surfaced; deciding which is wrong is a person's job, because
sometimes it is the code.

**A first observation is loud on purpose.** For a step nobody has ever
measured, "no disagreement recorded" and "never checked" are the same silence —
the shape of most of what went wrong this week.

Socket counting is deliberately crude: `socket.socket.connect` is wrapped for
the duration of a step. Under concurrent surveys in one process the count can
attribute another thread's connection to this step, so a NON-ZERO count on a
step declared zero-fetch is a prompt to look, not a proof. A zero count is the
trustworthy direction, and that asymmetry is stated rather than hidden.

**And there is a second asymmetry, found while verifying §17.2 live against a
real database (2026-09-23): the zero is NOT trustworthy for a step that
connects through libpq.** `psycopg2` opens its socket inside the C client, so
`socket.socket.connect` is never called and `connects` comes back 0 for a
`postgres_schema_and_stats` run that demonstrably opened a connection. The
`fetch_cost='none'` disagreement check therefore cannot fire for ANY database
step, which is worth knowing before reading a clean board as evidence. The
database family's real fetch signal is `api_calls`/`bytes_fetched` over HTTP
(Egeria) plus, when it is built, §17.2's `source_queries` — the optional,
sampled axis this phase deliberately does not build.

**Seconds are one axis of a vector (2026-09-23, design §17.2).** Wall time is
what the user waits and is not what the funnel's argument is about: a step
that waits on the network is cheap in CPU and slow in wall time, and for
repositories the scarce resource is the GitHub rate budget rather than either.
`observe()` now also captures CPU time, bytes fetched, API and Egeria calls,
cache hits, LLM tokens and the step's own yield, and `record()` writes the
whole vector as one `step_runs` row instead of two per-step metrics scattered
across project rows. The old `project_analysis_metrics` write is KEPT — the
`funnel-cost-measured.md` measurement and every existing reader query it, and
a migration that moved the numbers on the same day the vector arrived would
have made a gap in the history look like a change in the costs.
"""
from __future__ import annotations

import logging
import resource
import socket
import threading
import time
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger(__name__)

KIND = "step_cost"

#: Wall-clock ceilings for each declared compute tier, in seconds. Derived from
#: measurements rather than chosen: repo_file_inventory 0.2-0.3s and
#: repo_manifest_parse 0.0-0.6s are both `low`; repo_classification's ~25s
#: median and the arch coupling passes are the medium/high end. Generous on
#: purpose — this exists to catch order-of-magnitude errors, not to police
#: seconds, and a noisy check gets switched off.
_COMPUTE_CEILING = {"low": 5.0, "medium": 60.0, "high": float("inf")}

_counter_lock = threading.Lock()
_connect_count = 0
_patched = False
_real_connect = socket.socket.connect


def _counting_connect(self, address):  # noqa: ANN001
    global _connect_count
    with _counter_lock:
        _connect_count += 1
    return _real_connect(self, address)


@dataclass
class Observation:
    step_key: str
    elapsed: float
    connects: int
    declared_fetch: str
    declared_compute: str
    #: What the step actually produced — WITHOUT this, a duration is
    #: uninterpretable. repo_data_profiling measured 0.0s median across 21
    #: repos, and a step that correctly found nothing and a step that never
    #: reached its input produce exactly that same number. Duration alone
    #: cannot separate "fast because there was nothing to do" from "fast
    #: because it did nothing", which is the absence-looks-like-zero shape
    #: relocated into the measuring instrument.
    annotations: int = -1          # -1 = not captured
    #: The step's own StepOutcome labels, when it emits them (step_outcome.py).
    #: `no_signal` means it looked and there was nothing; `unverified` means it
    #: could not look. That is exactly the distinction a duration cannot make.
    outcomes: tuple[str, ...] = ()
    #: Empty when observation and declaration agree.
    disagreement: str = ""

    # ── the rest of §17.2's vector ───────────────────────────────────────
    #: Process CPU time consumed inside the step, in ms — *compute*, which is
    #: what tier placement actually claims. -1 = not captured.
    cpu_ms: float = -1.0
    #: Bytes that arrived over the network into RE during the step.
    bytes_fetched: int = 0
    #: True when every counted request could be sized. False makes
    #: `bytes_fetched` a floor, and a reader must not add it up as a total.
    bytes_complete: bool = True
    api_calls: int = 0
    api_calls_by_host: dict = field(default_factory=dict)
    egeria_calls: int = 0
    llm_tokens_in: int = 0
    llm_tokens_out: int = 0
    #: `SourceCache` hits/misses within the step, and the three-state label
    #: `cold`/`warm`/`not-consulted` — so a warm run is not mistaken for a
    #: cheap step (22.6s cold vs 1.3s warm is one step's real range), and a
    #: database survey that consults no cache at all is not filed as "warm".
    cache_hits: int = 0
    cache_misses: int = 0
    #: ...and a fourth, `reused`: the step read a resource an earlier step of
    #: the same run had already acquired (F-AB-2, `attribute_acquisition`).
    acquisition: str = "not-consulted"
    #: Wall time of the run-level resource acquisition this step is charged
    #: with (`attribute_acquisition`), in ms. Kept out of `wall_ms`, which
    #: stays the step's own run time: 0 for a step that fetched nothing.
    acquisition_ms: float = 0.0
    #: How many catalog questions this step's analyses answer — yield's
    #: denominator. -1 = could not be determined (the catalog did not load),
    #: which is not 0.
    questions_answered: int = -1
    #: local / prefect / egeria / remote, and whose engine's numbers these are.
    executor: str = "local"
    source: str = "local"
    #: Where a Prefect-routed step ACTUALLY ran (TR-11 F-AB-3, Architect R1): "worker", "in-process", or
    #: "in-process (fallback: <reason>)" (step_dispatch_policy). Stored in `metrics` (no new column); "" for a
    #: step Prefect had no part in, which keeps it out of the vector.
    placement: str = ""
    #: Prefect flow-run id or Egeria engine-action GUID, for linking out.
    executor_ref: str = ""
    #: §17.1's attribution: "" for a directly-requested step, the requesting
    #: step's key for an auto-run prerequisite.
    demanded_by: str = ""
    #: Prefect dispatch honesty (2026-09-28). Mirrors `executor_ref` for a
    #: genuine Prefect dispatch (kept as its own field, not folded into
    #: `executor_ref`, per the step_runs schema migration's own reasoning —
    #: see registry.py::record_step_run). Empty unless `executor=='prefect'`
    #: and the dispatch actually happened.
    flow_run_id: str = ""
    #: Non-empty only when a Prefect dispatch was attempted and fell back to
    #: local execution — the exception text `run_prefect_step` caught. Empty
    #: for a step that was never routed to Prefect at all, which is a
    #: different, unremarkable case this field must not conflate with a
    #: failure.
    dispatch_failed: str = ""
    #: R21: the OpenLineage run id and how delivery went
    #: (`openlineage.RunState.summary()`), so a run's event can be found from
    #: its `step_runs` row and a lost event is visible, not inferred. Empty
    #: only for an Observation built by hand.
    openlineage: dict = field(default_factory=dict)

    def vector(self) -> dict:
        """The cost vector as it is stored, one key per §17.2 axis.

        `annotations`/`questions_answered` carry -1 for "not captured", never
        0 — a step that produced nothing and a step whose yield was never
        looked at must not read alike, which is the whole reason this module
        records yield beside duration at all.
        """
        return {
            "wall_ms": round(self.elapsed * 1000.0, 1),
            "cpu_ms": round(self.cpu_ms, 1),
            "bytes_fetched": self.bytes_fetched,
            "bytes_complete": self.bytes_complete,
            "api_calls": self.api_calls,
            "api_calls_by_host": dict(self.api_calls_by_host),
            "egeria_calls": self.egeria_calls,
            "llm_tokens_in": self.llm_tokens_in,
            "llm_tokens_out": self.llm_tokens_out,
            "cache_hits": self.cache_hits,
            "cache_misses": self.cache_misses,
            "acquisition": self.acquisition,
            "acquisition_ms": round(self.acquisition_ms, 1),
            "connects": self.connects,
            "annotations": self.annotations,
            "questions_answered": self.questions_answered,
            "outcomes": list(self.outcomes),
            "interpretable": self.interpretable,
            **({"openlineage": dict(self.openlineage)} if self.openlineage else {}),
            **({"placement": self.placement} if self.placement else {}),
        }

    def declared_vector(self) -> dict:
        return {"fetch_cost": self.declared_fetch, "compute_cost": self.declared_compute}

    @property
    def interpretable(self) -> bool:
        """Can this timing be reasoned about at all?

        A fast run says nothing about a cost tier unless we know the step had
        real work to do. `unverified` is the giveaway that it did not.
        """
        if "unverified" in self.outcomes:
            return False
        return self.annotations != 0

    @property
    def agrees(self) -> bool:
        return not self.disagreement


def _cpu_seconds() -> float:
    """Process CPU time (user + system), self and children.

    Children are included because two of the most expensive things a step
    does — `git` and the zipball extraction — run as subprocesses, and a
    measure of "compute" that left them out would report the heaviest steps
    in this package as costing nothing.

    Process-wide, so a concurrent survey in another thread inflates it, the
    same crudeness (and the same direction) the socket counter already
    states about itself: a high number is a prompt to look, a low one is
    trustworthy.
    """
    try:
        me = resource.getrusage(resource.RUSAGE_SELF)
        kids = resource.getrusage(resource.RUSAGE_CHILDREN)
        return me.ru_utime + me.ru_stime + kids.ru_utime + kids.ru_stime
    except Exception:  # pragma: no cover - platform guard
        return float("nan")


#: The Prefect flow run a step is executing inside (TR-21, Architect ruling 2026-11-15): set only by the step flows a
#: worker runs (prefect/flows.py), so every step_runs row written while it is set is that flow run's WORK row
#: (executor=prefect, source=prefect, flow_run_id). "" everywhere else: a local run records executor=local as before.
_FLOW_RUN: ContextVar[str] = ContextVar("re_step_flow_run", default="")
#: The (step_key, demanded_by) of every row `record` persisted inside an `in_flow_run` scope, so the flow can tell
#: whether its runner wrote the work row itself, with or without a flow run id. None outside a scope.
_RECORDED: ContextVar[list | None] = ContextVar("re_step_flow_run_recorded", default=None)


@contextmanager
def in_flow_run(flow_run_id: str):
    """Rows observed inside this scope are the work of Prefect flow run `flow_run_id`."""
    token = _FLOW_RUN.set(str(flow_run_id or ""))
    recorded: list = []
    rtoken = _RECORDED.set(recorded)
    try:
        yield recorded
    finally:
        _RECORDED.reset(rtoken)
        _FLOW_RUN.reset(token)


#: Why a step dispatched to Prefect is running locally instead (TR-11 F-AB-3, C5), or "".
_FALLBACK: ContextVar[str] = ContextVar("re_step_dispatch_fallback", default="")
#: Where the steps observed in this scope run (TR-11 F-AB-3, R1): "worker" or "in-process", or "".
_PLACEMENT: ContextVar[str] = ContextVar("re_step_placement", default="")


@contextmanager
def placement(where: str):
    """Rows observed inside this scope record `placement=where` in their metrics. A `dispatch_fallback` scope
    inside it wins for its local rows: they record "in-process (fallback: <reason>)"."""
    token = _PLACEMENT.set(str(where or ""))
    try:
        yield
    finally:
        _PLACEMENT.reset(token)


@contextmanager
def dispatch_fallback(reason: str):
    """Rows observed inside this scope ran locally BECAUSE a Prefect dispatch fell back: each local row gets
    `dispatch_failed=reason`, so a fallback can never read as dispatched, nor as a step never routed to Prefect.
    "" is a no-op scope."""
    token = _FALLBACK.set(str(reason or ""))
    try:
        yield
    finally:
        _FALLBACK.reset(token)


def fallback_placement(reason: str) -> str:
    """The placement of a step that was to run on a worker and ran here instead."""
    from resource_explorer.surveyors.step_dispatch_policy import IN_PROCESS

    return f"{IN_PROCESS} (fallback: {reason})"


def current_flow_run() -> str:
    """The flow run a step is executing inside, or ""."""
    return _FLOW_RUN.get()


@contextmanager
def observe(step_key: str, declared_fetch: str, declared_compute: str,
            *, executor: str = "local", source: str = "local",
            executor_ref: str = "", demanded_by: str = "",
            entity_type: str = "", slug: str = "", resource=None,
            job_family: str = "analysis"):
    """Measure a step's whole cost vector, then compare it with what it declared.

    Yields a one-element list that receives the Observation on exit, so a
    caller can read the result without the context manager having to return
    two things.

    The three ContextVar scopes (`acquisition`, `llm_usage`, `external_calls`)
    nest, so wrapping a prerequisite step inside a demanding one attributes
    the cost to BOTH — which is §17.1 condition 3's requirement, not an
    accident: "why did Scouting take three minutes" is answered by the
    demanding step carrying its prerequisite's cost, while `demanded_by` on
    the producer's own row keeps the two separable.
    """
    global _connect_count, _patched
    from resource_explorer.observability import acquisition, external_calls, llm_usage
    from resource_explorer.observability import openlineage

    # R21: every step passes through here, so this is the one place a run
    # event is emitted -- START now, COMPLETE/FAIL/ABORT in the finally below.
    ol_state, ol_token = openlineage.begin(job_family, step_key, entity_type, slug, resource)
    raised: BaseException | None = None

    out: list[Observation] = []
    with _counter_lock:
        start_count = _connect_count
        first = not _patched
        if first:
            socket.socket.connect = _counting_connect  # type: ignore[method-assign]
            _patched = True
    t0 = time.perf_counter()
    cpu0 = _cpu_seconds()
    with ExitStack() as stack:
        calls = stack.enter_context(external_calls.call_scope())
        acquired = stack.enter_context(acquisition.acquisition_scope())
        tokens = stack.enter_context(llm_usage.usage_scope())
        try:
            yield out
        except BaseException as exc:
            raised = exc
            raise
        finally:
            elapsed = time.perf_counter() - t0
            cpu = _cpu_seconds() - cpu0
            with _counter_lock:
                connects = _connect_count - start_count
            obs = Observation(step_key, elapsed, connects, declared_fetch, declared_compute)
            obs.cpu_ms = -1.0 if cpu != cpu else round(cpu * 1000.0, 1)
            obs.bytes_fetched = calls.bytes_fetched
            obs.bytes_complete = calls.bytes_complete
            obs.api_calls = calls.api_calls
            obs.api_calls_by_host = dict(calls.by_host)
            obs.egeria_calls = calls.egeria_calls
            obs.cache_hits = acquired.hits
            obs.cache_misses = acquired.misses
            obs.acquisition = acquired.state
            obs.llm_tokens_in = int(getattr(tokens, "prompt_tokens", 0) or 0)
            obs.llm_tokens_out = int(getattr(tokens, "completion_tokens", 0) or 0)
            obs.executor = executor
            obs.source = source
            obs.executor_ref = executor_ref
            flow_run = _FLOW_RUN.get()
            if flow_run and executor == "local":
                # Executing inside a Prefect flow run (TR-21): this is that run's work, not a local run.
                obs.executor = obs.source = "prefect"
                obs.executor_ref = executor_ref or flow_run
                obs.flow_run_id = flow_run
            obs.placement = _PLACEMENT.get()
            fallback = _FALLBACK.get()
            if fallback and obs.executor == "local":
                obs.dispatch_failed = obs.dispatch_failed or fallback
                obs.placement = fallback_placement(fallback)
            obs.demanded_by = demanded_by
            obs.disagreement = _disagreement(obs)
            openlineage.finish(ol_state, ol_token, raised=raised)
            obs.openlineage = ol_state.summary()
            out.append(obs)
            if obs.disagreement:
                log.warning("step cost: %s — %s", step_key, obs.disagreement)


@dataclass
class AcquisitionCost:
    """What acquiring ONE run-level resource cost, before any step ran (F-AB-2).

    `SurveyOrchestrator.run()` resolves every shared resource (the zipball,
    the clone) up front, outside every step's `observe` scope, so a step's
    own row could never see the download it depended on: on 2026-11-17 all
    four rows of a step recorded bytes 0, api_calls 0 and `not-consulted`
    against a 115 s cold call. This is measured around that resolution and
    charged to the first step that reads the resource (`attribute_acquisition`).
    """

    name: str
    elapsed: float = 0.0
    calls: Any = None          # external_calls.ExternalCalls
    seen: Any = None           # acquisition.Acquisition
    #: Set once a step has been charged with it; every later reader is `reused`.
    claimed: bool = False


@contextmanager
def measure_acquisition(name: str):
    """Measure acquiring resource `name`. The scopes nest, so an enclosing
    step (a Prefect task's own `observe`) still counts it too."""
    from resource_explorer.observability import acquisition, external_calls

    cost = AcquisitionCost(name)
    t0 = time.perf_counter()
    with external_calls.call_scope() as calls, acquisition.acquisition_scope() as seen:
        try:
            yield cost
        finally:
            cost.elapsed = time.perf_counter() - t0
            cost.calls, cost.seen = calls, seen


def attribute_acquisition(obs: Observation, costs) -> None:
    """Charge `obs` with the run-level acquisitions of the resources it reads.

    The first reader of a resource takes its bytes, API calls, cache
    hits/misses and time; a later reader takes nothing and is labelled
    `reused`. A step that reads no resource is left as observed, so
    `not-consulted` keeps meaning the step asked for nothing.
    """
    from resource_explorer.observability import acquisition

    costs = [c for c in costs or () if c is not None]
    if not costs:
        return
    reused = obs.acquisition == "reused"
    for cost in costs:
        if cost.claimed:
            reused = True
            continue
        cost.claimed = True
        calls, seen = cost.calls, cost.seen
        if calls is not None:
            obs.bytes_fetched += calls.bytes_fetched
            obs.bytes_complete = obs.bytes_complete and calls.bytes_complete
            obs.api_calls += calls.api_calls
            obs.egeria_calls += calls.egeria_calls
            for host, n in calls.by_host.items():
                obs.api_calls_by_host[host] = obs.api_calls_by_host.get(host, 0) + n
        if seen is not None:
            obs.cache_hits += seen.hits
            obs.cache_misses += seen.misses
            reused = reused or seen.reused > 0
        obs.acquisition_ms += cost.elapsed * 1000.0
    obs.acquisition = acquisition.state_of(obs.cache_hits, obs.cache_misses, reused)


def _disagreement(obs: Observation) -> str:
    """The disagreement between what was declared and what happened, if any.

    Only unambiguous cases. A step declared zero-fetch that opened a connection
    is not arguable; a step slower than its tier's generous ceiling is worth a
    look. Being FASTER than declared is reported too — repo_manifest_parse's
    over-declaration excluded it from the cheap tier it was built for, so
    over-declaring is not the harmless direction it sounds like.
    """
    bits = []
    if obs.declared_fetch == "none" and obs.connects > 0:
        bits.append(
            f"declares fetch_cost='none' but opened {obs.connects} connection(s) — "
            "zero-fetch is the defining property of the Discovery tier, and a "
            "max_fetch_cost='none' run currently believes this step is free"
        )
    # The compute ceiling only applies to a step that made NO connections.
    #
    # Caught by running this against repo_classification: it took 20.1s and got
    # flagged for declaring compute_cost='low', when ~all of that was waiting on
    # five GitHub round trips. Wall clock is a fair proxy for compute only when
    # nothing was fetched; for a fetching step it measures the network and says
    # nothing about the declaration. Emitting that disagreement would have been
    # a false alarm on an honest declaration — and a check that cries wolf is a
    # check that gets switched off, which this module's own docstring warns
    # about. Separating fetch time from compute time properly needs
    # instrumentation inside each step; until then this abstains rather than
    # guesses.
    # An uninterpretable timing is not evidence about a declaration. A step
    # that reported `unverified`, or produced nothing at all, was not exercised
    # — flagging its speed would be reading a number taken while the thing
    # being measured was not happening.
    if not obs.interpretable:
        return "; ".join(bits)
    ceiling = _COMPUTE_CEILING.get(obs.declared_compute, float("inf"))
    if obs.connects == 0 and obs.elapsed > ceiling:
        bits.append(
            f"declares compute_cost='{obs.declared_compute}' (ceiling {ceiling:.0f}s) "
            f"but took {obs.elapsed:.1f}s with no connections, so that is compute"
        )
    elif obs.declared_compute in ("medium", "high") and obs.elapsed < 1.0 and obs.connects == 0:
        bits.append(
            f"declares compute_cost='{obs.declared_compute}' but took {obs.elapsed:.2f}s with "
            "no connections — over-declaring excludes a step from the cheap tiers it "
            "may have been built to serve"
        )
    return "; ".join(bits)


#: record() outcomes. A caller can branch on these; a log line alone cannot be
#: branched on, and "the metric was never written" would otherwise look exactly
#: like "the step was never slow" — which is the failure this whole module
#: exists to catch, so the observer swallowing its own write silently would be
#: the joke writing itself.
RECORDED = "recorded"
FIRST = "first"
NOT_RECORDED = "not_recorded"


def _step_ever_measured(registry, step_key: str) -> bool:
    """Has this step been measured for ANY resource before now?

    Reads the metrics table directly rather than via query_metrics_history,
    which is per-slug by design — the question here is about the step.
    """
    metric = f"{step_key}_elapsed"
    with registry._conn() as conn:
        row = conn.execute(
            "SELECT 1 FROM project_analysis_metrics "
            "WHERE kind = ? AND metric_name = ? LIMIT 1",
            (KIND, metric),
        ).fetchone()
    return row is not None


def completed(annotations, raised: bool) -> bool:
    """True when a step ran to the end: it did not raise and reported no `step_error` (BaseSurveyor._warn,
    which most surveyors use instead of raising). Only a completed step's step_runs row carries the commit
    it read (`survey_commit_sha`): a failed step read nothing a reader should cite."""
    return not raised and not any(getattr(a, "check_name", "") == "step_error" for a in annotations or ())


def describe_work(annotations) -> tuple[int, tuple[str, ...]]:
    """What a step produced, as the observer needs it: how many annotations,
    and any StepOutcome labels they carry.

    Read from the annotations the orchestrator already holds, so no step has to
    cooperate for its timing to become interpretable — a step that has not
    adopted the outcome vocabulary still contributes its count.
    """
    outcomes = []
    for ann in annotations or ():
        props = getattr(ann, "json_properties", None) or {}
        outcome = props.get("outcome")
        if outcome:
            outcomes.append(outcome)
    return len(annotations or ()), tuple(sorted(set(outcomes)))


def count_questions_answered(step_key: str, entity_type: str = "repo") -> int:
    """How many catalog questions this step's analyses answer — §17.2's yield
    denominator, "questions from the catalog's `analysis_ids` inverse".

    Returns -1 when the catalogs cannot be read. That is not 0: a step whose
    questions could not be counted and a step that answers none of them are
    different facts, and cost-per-question divides by this.
    """
    try:
        from resource_explorer.surveyors import question_catalog_reader as qcr

        analyses = _analyses_for_step(step_key, entity_type)
        if analyses is None:
            return -1
        if not qcr.is_authored(entity_type):
            # No questions authored for this resource type at all. Distinct
            # from "authored, and none of them need this step" — the first is
            # a gap in the catalog, the second is a fact about the step.
            return -1
        total = 0
        for entry in qcr.get_questions(entity_type) or ():
            # `get_questions` returns plain dicts (its own `QuestionList`
            # carries `QuestionCatalogEntry` dataclasses only internally);
            # both shapes are read here rather than assuming one, because
            # guessing wrong here reports every step as answering nothing —
            # a yield of 0, which is precisely the number this axis exists to
            # make meaningful.
            answering = entry.get("answering") if isinstance(entry, dict) \
                else getattr(entry, "answering", None)
            ids = set((answering.get("analysis_ids") if isinstance(answering, dict)
                       else getattr(answering, "analysis_ids", ())) or ())
            if ids & analyses:
                total += 1
        return total
    except Exception as exc:
        log.debug("could not count questions answered by %s: %s", step_key, exc)
        return -1


def _analyses_for_step(step_key: str, entity_type: str) -> set[str] | None:
    """The analysis ids this step is the source of, or None when the map for
    this resource type is not declared."""
    from resource_explorer.surveyors.survey_definition_executor import get_adapter

    try:
        adapter = get_adapter(entity_type)
    except Exception:
        return None
    provider = getattr(adapter, "analysis_source_steps", None)
    if provider is None:
        return None
    mapping = provider() or {}
    return {aid for aid, keys in mapping.items() if step_key in (keys or ())}


def record(registry, slug: str, obs: Observation, surveyed_at: str | None = None,
           entity_type: str = "repo", survey_commit_sha: str | None = None, survey_ref: dict | None = None) -> str:
    """Persist one observation. Returns FIRST when this is the first ever for
    this step, RECORDED normally, NOT_RECORDED when persistence failed.

    For a step nobody has measured, "no disagreement" and "never checked" are
    the same silence — and that silence is the shape of most of what this
    module exists to catch. Which is exactly why the failure path returns a
    distinguishable value rather than only logging: an observer whose own
    writes fail quietly stops being evidence and starts being decoration.
    """
    # The vector first (§17.2). It comes BEFORE the legacy per-project metric
    # write below because that write is repo-only by construction:
    # `project_analysis_metrics` carries a foreign key to `projects(slug)`, so
    # `upsert_metric` refuses a database or filesystem slug outright. Written
    # second, its refusal returned NOT_RECORDED and the vector — the
    # entity-type-agnostic thing this whole section exists to store — was
    # never attempted, which is how the first live database run produced no
    # row at all.
    from resource_explorer.database_logins import current_record

    vector_recorded = True
    try:
        if obs.questions_answered < 0:
            obs.questions_answered = count_questions_answered(obs.step_key, entity_type)
        login = current_record()
        scope = _RECORDED.get()
        if scope is not None:
            scope.append((obs.step_key, obs.demanded_by or ""))
        registry.record_step_run(
            slug, obs.step_key, surveyed_at or "",
            entity_type=entity_type,
            source=obs.source, executor=obs.executor,
            executor_ref=obs.executor_ref, demanded_by=obs.demanded_by,
            # TR-132 C1: which repository ref this run read (surveyed_ref, ref_kind, surveyed_commit); nothing added when it read none.
            metrics={**obs.vector(), **(survey_ref or {})},
            # The login of a database run that did not use the stored one (no password): the step's result is labelled with it.
            declared={**obs.declared_vector(), **({"ran_as": login} if login else {})},
            disagreement=obs.disagreement,
            flow_run_id=obs.flow_run_id, dispatch_failed=obs.dispatch_failed,
            survey_commit_sha=survey_commit_sha,
        )
    except Exception as exc:
        vector_recorded = False
        log.warning("could not record the step_runs row for %s: %s", obs.step_key, exc)

    if entity_type != "repo":
        # No legacy metrics for a non-repo resource — there never were any,
        # and `project_analysis_metrics` cannot hold them. The FIRST-ever
        # check below reads that same table, so it cannot answer for a
        # database step either; RECORDED is the honest return, not FIRST.
        return RECORDED if vector_recorded else NOT_RECORDED

    first = False
    history_read = True
    try:
        # Across ALL resources, not just this one. Scoped per-slug it fired for
        # every repo in a corpus run — 189 "FIRST" lines in 21 repos, on track
        # for ~540 — and a check that shouts on every row is one that gets
        # switched off, which this module's own docstring warns about. "Nobody
        # has ever measured this step" is a fact about the step, not about a
        # repo, so it should be said once.
        first = not _step_ever_measured(registry, obs.step_key)
    except Exception as exc:
        # first stays False, so a genuinely-first observation would be reported
        # as routine — the caller needs to know the difference.
        history_read = False
        log.warning("could not read step-cost history for %s: %s", obs.step_key, exc)
    try:
        registry.upsert_metric(
            slug, KIND,
            {f"{obs.step_key}_elapsed": round(obs.elapsed, 3),
             f"{obs.step_key}_connects": float(obs.connects)},
            detail={"step": obs.step_key,
                    "declared_fetch": obs.declared_fetch,
                    "declared_compute": obs.declared_compute,
                    "observed_connects": obs.connects,
                    "observed_elapsed": round(obs.elapsed, 3),
                    "observed_annotations": obs.annotations,
                    "observed_outcomes": list(obs.outcomes),
                    "interpretable": obs.interpretable,
                    "disagreement": obs.disagreement,
                    "first_observation": first},
            surveyed_at=surveyed_at,
        )
    except Exception as exc:
        # Never fail a survey over its own instrumentation — but say so in the
        # return value, not only in a log line nobody is reading.
        log.warning("could not record step cost for %s: %s", obs.step_key, exc)
        return NOT_RECORDED
    # The vector is written at the top of this function, before the legacy
    # metric above — see the comment there for why the order matters.
    if not vector_recorded:
        return NOT_RECORDED
    if not history_read:
        return NOT_RECORDED
    if first:
        log.warning(
            "step cost: FIRST measurement of %s — %.1fs, %d connection(s), "
            "declared fetch=%s compute=%s%s",
            obs.step_key, obs.elapsed, obs.connects,
            obs.declared_fetch, obs.declared_compute,
            f" — {obs.disagreement}" if obs.disagreement else " (agrees)",
        )
    return FIRST if first else RECORDED
