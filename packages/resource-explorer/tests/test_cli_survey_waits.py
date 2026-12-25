"""A CLI database survey's "pending" row is settled by one close row: finished, failed, or outcome not known.

Synthetic database ("ledger"); Egeria is never reached: the engine action is read through a fake `poll`, and
`egeria_poll` through fakes of the resolver's clients.
"""
from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta

import pytest

from resource_explorer import cli_survey_waits as w
from resource_explorer.activity_logger import log_survey
from resource_explorer.registry import ProjectRegistry

NOW = datetime(2026, 12, 14, 16, 0, tzinfo=UTC)


@pytest.fixture
def registry(tmp_path):
    return ProjectRegistry(db_path=str(tmp_path / "waits.db"))


def _pending(registry, *, guid="ea-1", detail=None, ts=None, slug="ledger"):
    results = {"engine_action_guid": guid, "triggered_at": "2026-12-14T15:00:00+00:00", "database_guid": "db-9",
               "message": "Egeria survey triggered. Results will be available in Egeria after processing."}
    rid = log_survey(registry, entity_type="database", entity_slug=slug, entity_name=slug.title(),
                     entity_location="", intent="assessment", status="pending",
                     summary="Database survey (egeria): 0 tables",
                     detail=w.pending_detail(results) if detail is None else detail)
    if ts:
        with registry._conn() as conn:
            conn.execute("UPDATE activity_log SET ts = ? WHERE id = ?", (ts, rid))
    return rid


def _rows(registry):
    return registry.list_activity(entity_type="database", operation="survey", limit=100)


def _closes(registry, rid):
    return [r for r in _rows(registry) if r["id"] == f"{rid}{w.CLOSE_SUFFIX}"]


def _fixed(state, words="", report=""):
    calls = []

    def poll(wait):
        calls.append(wait["guid"])
        return state, words, report
    poll.calls = calls
    return poll


def test_the_pending_row_carries_what_settles_it(registry):
    rid = _pending(registry)
    d = w.describe(next(r for r in _rows(registry) if r["id"] == rid))
    assert (d["guid"], d["triggered_at"], d["database_guid"]) == ("ea-1", "2026-12-14T15:00:00+00:00", "db-9")
    assert next(r for r in _rows(registry) if r["id"] == rid)["detail"].endswith("after processing.")


def test_finished_closes_ok_with_the_report_and_the_pending_row_stays_as_written(registry):
    rid = _pending(registry)
    before = next(r for r in _rows(registry) if r["id"] == rid)
    assert w.settle(registry, now=NOW, poll=_fixed("finished", "Egeria's survey finished · report abcd1234 · 12 annotations")) == []
    [c] = _closes(registry, rid)
    assert c["status"] == "ok" and "report abcd1234" in c["summary"]
    assert c["detail"] == f"{w.CLOSE_MARK} · {rid} · finished"
    after = next(r for r in _rows(registry) if r["id"] == rid)
    assert (after["status"], after["detail"], after["summary"]) == (before["status"], before["detail"], before["summary"])


def test_failed_closes_as_error_in_egerias_words(registry):
    rid = _pending(registry)
    w.settle(registry, now=NOW, poll=_fixed("failed", "Egeria's survey ended FAILED: connection refused"))
    [c] = _closes(registry, rid)
    assert c["status"] == "error" and c["summary"] == "Egeria's survey ended FAILED: connection refused"


def test_still_running_stays_open_until_the_limit_then_is_not_known(registry, monkeypatch):
    monkeypatch.delenv(w.WAIT_DAYS_ENV, raising=False)
    rid = _pending(registry, ts=(NOW - timedelta(hours=3)).isoformat())
    assert [x["id"] for x in w.settle(registry, now=NOW, poll=_fixed("running"))] == [rid]
    assert _closes(registry, rid) == []
    w.settle(registry, now=NOW + timedelta(days=3), poll=_fixed("running"))
    [c] = _closes(registry, rid)
    assert c["status"] == "cancelled" and c["summary"] == "outcome not known · still unresolved after 2 days"


def test_an_expired_row_never_reads_as_ok_or_failed(registry):
    from resource_explorer.start_summary import FAILED_STATUSES, LIVE_STATUSES

    rid = _pending(registry, ts=(NOW - timedelta(days=9)).isoformat())
    w.settle(registry, now=NOW, poll=_fixed("running"))
    [c] = _closes(registry, rid)
    assert c["status"] not in FAILED_STATUSES | LIVE_STATUSES | {"ok"}
    assert w.CLOSE_STATUS["not_known"] == c["status"]


def test_a_finished_action_whose_report_cannot_be_identified_is_not_known(registry):
    rid = _pending(registry)
    w.settle(registry, now=NOW, poll=_fixed("not_known", "Egeria's survey ended COMPLETED; its report could not be identified"))
    [c] = _closes(registry, rid)
    assert c["status"] == "cancelled" and c["summary"].startswith("outcome not known · Egeria's survey ended COMPLETED")


def test_an_old_row_without_a_guid_closes_once_as_not_known_without_asking_egeria(registry):
    rid = _pending(registry, detail="Egeria survey triggered. Results will be available in Egeria after processing.")
    poll = _fixed("finished")
    w.settle(registry, now=NOW, poll=poll)
    w.settle(registry, now=NOW, poll=poll)
    [c] = _closes(registry, rid)
    assert c["summary"] == "outcome not known · written before the engine action was recorded"
    assert poll.calls == [], "no guid: nothing to read"


def test_egeria_not_answering_leaves_it_open_then_not_known_past_the_limit(registry):
    rid = _pending(registry, ts=(NOW - timedelta(hours=1)).isoformat())

    def down(_wait):
        raise ConnectionError("platform down")
    assert len(w.settle(registry, now=NOW, poll=down)) == 1 and _closes(registry, rid) == []
    w.settle(registry, now=NOW + timedelta(days=5), poll=down)
    assert _closes(registry, rid)[0]["summary"] == "outcome not known · still unresolved after 2 days"


def test_nothing_open_makes_no_egeria_call(registry):
    poll = _fixed("finished")
    assert w.settle(registry, now=NOW, poll=poll) == [] and poll.calls == []
    rid = _pending(registry)
    w.settle(registry, now=NOW, poll=poll)
    w.settle(registry, now=NOW, poll=poll)
    assert poll.calls == ["ea-1"], "a closed row is not read again"
    assert len(_closes(registry, rid)) == 1


def test_two_settles_racing_write_one_close_and_the_first_outcome_stands(registry):
    rid = _pending(registry)
    wait = w.describe(next(r for r in _rows(registry) if r["id"] == rid))
    assert w._close(registry, wait, "finished", "first") is True
    assert w._close(registry, wait, "not_known", "second") is False
    [c] = _closes(registry, rid)
    assert (c["status"], c["summary"]) == ("ok", "first")


def test_two_settles_in_threads_write_one_close(registry):
    rid = _pending(registry)
    barrier = threading.Barrier(2)

    def slow(_wait):
        barrier.wait(timeout=5)
        return "finished", "Egeria's survey finished · report r · 1 annotation", "r"
    threads = [threading.Thread(target=w.settle, args=(registry,), kwargs={"now": NOW, "poll": slow}) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert len(_closes(registry, rid)) == 1


def test_wait_days_reads_the_setting_and_falls_back_when_invalid(monkeypatch, caplog):
    monkeypatch.setenv(w.WAIT_DAYS_ENV, "7")
    assert w.wait_days() == 7
    monkeypatch.setenv(w.WAIT_DAYS_ENV, "soon")
    assert w.wait_days() == w.DEFAULT_WAIT_DAYS and w.WAIT_DAYS_ENV in caplog.text
    monkeypatch.setenv(w.WAIT_DAYS_ENV, "0")
    assert w.wait_days() == w.DEFAULT_WAIT_DAYS


def test_other_pending_survey_rows_of_other_kinds_are_not_touched(registry):
    log_survey(registry, entity_type="filesystem", entity_slug="lake", entity_name="Lake", entity_location="",
               intent="scouting", status="pending", summary="x", detail="y")
    poll = _fixed("finished")
    assert w.settle(registry, now=NOW, poll=poll) == [] and poll.calls == []


# ── egeria_poll: the resolver's polling, one read, no wait ──────────────────────────────────────────────────────────

class _Surveyor:
    def __init__(self, reports, annotations=3):
        self.reports, self.n = reports, annotations

    def get_survey_reports_by_guid(self, guid):
        assert guid == "db-9"
        return self.reports

    def get_annotations_by_report_guid(self, guid):
        return [{}] * self.n


def _patch_egeria(monkeypatch, status, reports=(), raise_timeout=False):
    # Imported before the stand-ins are set: this module keeps its own names for them from its first import, so one that is
    # first imported while they are set would hold them for every later test.
    import resource_explorer.surveyors.egeria_async_survey_result  # noqa: F401
    from resource_explorer.surveyors import egeria_delegated_step as eds
    from resource_explorer.surveyors.database import egeria_database_surveyor as eds_db

    def poll(_me, guid, interval, timeout):
        assert (interval, timeout) == (0, 0), "one read, no wait"
        if raise_timeout:
            raise eds.EgeriaEngineActionTimeoutError(f"{guid} still IN_PROGRESS")
        return status, "the words Egeria wrote"
    monkeypatch.setattr(eds, "_get_clients", lambda: (object(), object()))
    monkeypatch.setattr(eds, "_poll_action_status", poll)
    monkeypatch.setattr(eds_db, "EgeriaDatabaseSurveyor", lambda: _Surveyor(list(reports)))


WAIT = {"id": "x", "slug": "ledger", "name": "Ledger", "since": "", "guid": "ea-1",
        "triggered_at": "2026-12-14T15:00:00+00:00", "database_guid": "db-9"}


def test_egeria_poll_still_active_is_running(monkeypatch):
    _patch_egeria(monkeypatch, "", raise_timeout=True)
    assert w.egeria_poll(WAIT)[0] == "running"


def test_egeria_poll_success_names_the_report_made_after_the_trigger(monkeypatch):
    reports = [{"guid": "old-report", "surveyed_at": "2026-12-01T00:00:00+00:00"},
               {"guid": "new-report-guid", "surveyed_at": "2026-12-14T15:05:00+00:00"}]
    _patch_egeria(monkeypatch, "COMPLETED", reports)
    state, words, report = w.egeria_poll(WAIT)
    assert (state, report) == ("finished", "new-report-guid")
    assert words == "Egeria's survey finished · report new-repo · 3 annotations"


def test_egeria_poll_failure_is_failed_in_egerias_words(monkeypatch):
    _patch_egeria(monkeypatch, "FAILED")
    assert w.egeria_poll(WAIT)[:2] == ("failed", "Egeria's survey ended FAILED: the words Egeria wrote")


def test_egeria_poll_success_with_no_report_after_the_trigger_is_not_known(monkeypatch):
    _patch_egeria(monkeypatch, "COMPLETED", [{"guid": "old", "surveyed_at": "2026-12-01T00:00:00+00:00"}])
    state, words, _ = w.egeria_poll(WAIT)
    assert state == "not_known" and "could not be identified" in words


def test_egeria_poll_unknown_status_is_running_not_a_failure(monkeypatch):
    # pyegeria answering with no element (e.g. "No elements found") reads back as no activityStatus: "UNKNOWN".
    _patch_egeria(monkeypatch, "UNKNOWN")
    state, words, report = w.egeria_poll(WAIT)
    assert state == "running" and report == "" and "could not be read" in words


def test_an_unknown_state_stays_open_then_closes_as_not_known_when_it_expires(registry, monkeypatch):
    monkeypatch.delenv(w.WAIT_DAYS_ENV, raising=False)
    _patch_egeria(monkeypatch, "UNKNOWN")
    rid = _pending(registry, ts=(NOW - timedelta(hours=3)).isoformat())
    assert [x["id"] for x in w.settle(registry, now=NOW, poll=w.egeria_poll)] == [rid]
    assert _closes(registry, rid) == []
    w.settle(registry, now=NOW + timedelta(days=3), poll=w.egeria_poll)
    [c] = _closes(registry, rid)
    assert c["status"] == w.CLOSE_STATUS["not_known"] and "ended UNKNOWN" not in c["summary"]


def test_a_close_older_than_any_recent_window_still_counts(registry):
    from resource_explorer.activity_logger import _now
    from resource_explorer.registry import ActivityEntry

    rid = _pending(registry, ts="2026-01-01T00:00:00+00:00")
    w.settle(registry, now=NOW, poll=_fixed("finished", "done", "r"))
    with registry._conn() as conn:
        conn.execute("UPDATE activity_log SET ts = ? WHERE id = ?", ("2026-01-01T00:00:01+00:00", f"{rid}{w.CLOSE_SUFFIX}"))
    for i in range(2100):   # newer survey rows push the close out of any newest-N window
        registry.write_activity_once(ActivityEntry(
            id=f"later-{i}", ts=_now(), operation="survey", intent="assessment", entity_type="database",
            entity_slug="other", entity_name="Other", entity_location="", status="ok", summary="", detail=""))
    poll = _fixed("running")
    assert w.settle(registry, now=NOW, poll=poll) == [] and poll.calls == []
