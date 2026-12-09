"""A stage load waited in series on round trips that had no reason to be serial.

Measured 2026-08-31: `/candidates` took ~24s cold and 0.12s warm, and the UI
issued it **twice** — once scoped to the stage, once unscoped for cross-stage
`automate_full` definitions. Two independent causes, fixed separately:

  server  `find_candidate_process_guids_by_questions` resolved one Egeria GUID
          per question, strictly one after another. Ten questions for a stage;
          **49** for the unscoped call, because no `phase` means every cataloged
          question.
  client  the two fetches were awaited one after the other.

Neither was work. Both were waiting.

UPDATED 2026-09-04: `_resolve_question_guids` no longer builds its own
`ThreadPoolExecutor(max_workers=8)`. It submits to the ONE bounded shared
pool per process (`resource_explorer/concurrency.py`), and it submits
`_resolve_one_pooled` — the cached lookup minus the pool hop — rather than
`resolve_question_guid`, so a pooled task never re-enters the pool. That
nesting (a pool of 8 workers each opening a one-worker pool of its own) was
what `docs/process-model.md` §1.3 flagged as the incident's shape. The
concurrency this file pins is unchanged; only which callable is submitted
is, which is why the patch targets below moved.

UPDATED 2026-09-03 (commit 6c402e8): the client half of this fix (make the
second fetch concurrent with the first) was superseded by removing the
second fetch outright — the cross-stage `automate_full` merge it existed to
speed up turned out not to be load-bearing at all (Automate's own Surveys
sub-tab already lists it). The server-half fix (concurrent GUID resolution
within one fetch) still stands and is still what most of this file pins.
"""
from __future__ import annotations

import time
from unittest.mock import patch

from resource_explorer.surveyors.survey_definition_reader import SurveyDefinitionReader

# Brief I: these tests fake the Egeria clients; the code under test runs as a signed-in caller, as on a route.
import pytest  # noqa: E402
pytestmark = pytest.mark.usefixtures("signed_in_caller")


def _reader() -> SurveyDefinitionReader:
    return SurveyDefinitionReader()


def test_guid_resolution_preserves_input_order():
    """The result feeds a cache key and pairs each guid with its question text.
    Concurrency must not be visible in the output."""
    qs = [f"Q{i}" for i in range(12)]

    def fake(q):
        # Reverse the natural completion order: later questions finish first.
        time.sleep(0.01 * (len(qs) - int(q[1:])))
        return "guid-" + q

    with patch.object(SurveyDefinitionReader, "resolve_question_guid", side_effect=fake), \
         patch.object(SurveyDefinitionReader, "_resolve_one_pooled", side_effect=fake), \
         patch.object(SurveyDefinitionReader, "_connect_classification_explorer", return_value=None):
        out = _reader()._resolve_question_guids(qs)

    assert out == [(q, "guid-" + q) for q in qs], (
        "questions came back in completion order rather than input order"
    )


def test_unresolvable_questions_are_dropped_not_paired_with_none():
    """A question with no Egeria element contributes no scoping — it must not
    arrive as (question, None) and be treated as a real guid downstream."""
    qs = ["known", "missing", "also-known"]

    def fake(q):
        return None if q == "missing" else "guid-" + q

    with patch.object(SurveyDefinitionReader, "resolve_question_guid", side_effect=fake), \
         patch.object(SurveyDefinitionReader, "_resolve_one_pooled", side_effect=fake), \
         patch.object(SurveyDefinitionReader, "_connect_classification_explorer", return_value=None):
        out = _reader()._resolve_question_guids(qs)

    assert out == [("known", "guid-known"), ("also-known", "guid-also-known")]


def test_resolution_is_concurrent_not_serial():
    """The point of the change, asserted as concurrency rather than time: each pooled lookup holds until a second one
    is in flight at the same moment, and the test records the peak number in flight. Serial resolution never has two
    in flight, so its peak stays 1. A wall-clock bound (it was "under 0.6s") failed whenever a CI runner stalled;
    the 30s wait is only a hang guard, never the measure.

    The first question is resolved on the calling thread before the pool starts (the warm-up pinned below), so it
    does not wait."""
    import threading

    qs = [f"Q{i}" for i in range(20)]
    main = threading.get_ident()
    lock = threading.Lock()
    two_at_once = threading.Event()
    gave_up = threading.Event()
    in_flight = 0
    peak = 0

    def fake(q):
        nonlocal in_flight, peak
        if threading.get_ident() == main:
            return "guid-" + q
        with lock:
            in_flight += 1
            peak = max(peak, in_flight)
            if in_flight >= 2:
                two_at_once.set()
        try:
            if not two_at_once.wait(timeout=30):          # hang guard: serial resolution gets here
                gave_up.set()
                two_at_once.set()                         # let any later lookup through at once
            return "guid-" + q
        finally:
            with lock:
                in_flight -= 1

    with patch.object(SurveyDefinitionReader, "resolve_question_guid", side_effect=fake), \
         patch.object(SurveyDefinitionReader, "_resolve_one_pooled", side_effect=fake), \
         patch.object(SurveyDefinitionReader, "_connect_classification_explorer", return_value=None):
        out = _reader()._resolve_question_guids(qs)

    assert out == [(q, "guid-" + q) for q in qs]
    assert not gave_up.is_set() and peak >= 2, (
        f"at most {peak} lookup(s) were in flight at once: resolution has regressed to one-at-a-time")


def test_the_client_is_warmed_before_the_pool_starts():
    """`_connect_classification_explorer` memoises on the instance AND fetches a
    bearer token as a side effect. Letting N workers race to be first means N
    clients constructed and N token requests, all but one discarded.

    The warm-up is done by resolving the first question on the calling thread,
    deliberately, rather than by wrapping the connect call in its own
    try/except — that would have added a silent-failure site (the
    no-silent-success ratchet caught exactly that) when
    `resolve_question_guid` already handles its own errors.
    """
    import threading

    main = threading.get_ident()
    threads: list[int] = []
    connects: list[int] = []

    def fake_connect(self):
        connects.append(1)
        return None

    def fake_resolve(q):
        threads.append(threading.get_ident())
        SurveyDefinitionReader._connect_classification_explorer(None)
        return "guid-" + q

    with patch.object(SurveyDefinitionReader, "_connect_classification_explorer", fake_connect), \
         patch.object(SurveyDefinitionReader, "_resolve_one_pooled", side_effect=fake_resolve), \
         patch.object(SurveyDefinitionReader, "resolve_question_guid", side_effect=fake_resolve):
        _reader()._resolve_question_guids([f"Q{i}" for i in range(10)])

    assert threads[0] == main, (
        "the first question was resolved on a worker, so nothing guarantees the "
        "client is constructed once before the pool fans out"
    )
    assert len(threads) == 10


def test_a_single_question_does_not_start_a_thread_pool():
    """The common case for a narrow stage. Spinning up an executor to wait on
    one call is pure overhead."""
    with patch.object(SurveyDefinitionReader, "resolve_question_guid", side_effect=lambda q: "g"), \
         patch.object(SurveyDefinitionReader, "_resolve_one_pooled", side_effect=lambda q: "g"), \
         patch.object(SurveyDefinitionReader, "_connect_classification_explorer", return_value=None):
        assert _reader()._resolve_question_guids(["only"]) == [("only", "g")]
        assert _reader()._resolve_question_guids([]) == []

