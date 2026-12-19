"""R21 `egeria` transport: run events sent to an integration daemon through RE's own Egeria client.

A fake runtime manager stands in for pyegeria; nothing here reaches a platform."""
from __future__ import annotations

import asyncio
import threading
import time
from types import SimpleNamespace

import pytest

from resource_explorer import egeria_clients
from resource_explorer.observability import openlineage
from resource_explorer.surveyors import step_cost_observer as sco

DB = SimpleNamespace(host="db.example", port=5432, database_name="coco", db_type="postgresql",
                     db_user="surveyor", db_password="hunter2-SECRET", connection_ref="vault://x")
DAEMON_GUID = "1197868a-7d71-4de8-adf0-58817c352fc8"


class _Refused(Exception):
    """Stands for Egeria refusing the token (a 401)."""


class FakeRuntimeManager:
    def __init__(self, servers=None):
        self.servers = [{"elementHeader": {"guid": DAEMON_GUID},
                         "properties": {"qualifiedName": "Integration Daemon::https://p:9443::qs-integration-daemon"}}
                        ] if servers is None else servers
        self.lookups: list[str] = []
        self.published: list[tuple[dict, str]] = []
        self.threads: set[str] = set()
        self.fail_with: Exception | None = None
        self.refuse_once = False
        self.block: threading.Event | None = None

    def get_servers_by_name(self, name):
        self.lookups.append(name)
        return self.servers

    def publish_open_lineage_event(self, event, server_guid=None):
        self.threads.add(threading.current_thread().name)
        if self.block is not None:
            self.block.wait(5)
        if self.refuse_once:
            self.refuse_once = False
            raise _Refused("401")
        if self.fail_with is not None:
            raise self.fail_with
        self.published.append((event, server_guid))


class FakeClients:
    def __init__(self, rm):
        self.rm, self.refreshed = rm, 0

    def of(self, cls):
        assert cls.__name__ == "RuntimeManager"
        return self.rm

    def refresh(self):
        self.refreshed += 1


@pytest.fixture
def egeria(monkeypatch):
    for k in ("RE_OPENLINEAGE_TRANSPORT", "RE_OPENLINEAGE_DIR", "RE_OPENLINEAGE_URL", "RE_OPENLINEAGE_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("RE_OPENLINEAGE_TRANSPORT", "egeria")
    monkeypatch.setenv("RE_OPENLINEAGE_DAEMON", "qs-integration-daemon")
    monkeypatch.setenv("RE_OPENLINEAGE_TIMEOUT_S", "2")
    rm = FakeRuntimeManager()
    clients = FakeClients(rm)
    made = []

    def fake_daemon(reason, requested_by=None):
        made.append(("daemon", reason))
        return SimpleNamespace(kind="daemon", reason=reason)

    def fake_client(identity, *, purpose, shared=True, **_kw):
        made.append(("client", purpose, shared))
        return clients

    monkeypatch.setattr(egeria_clients, "Daemon", fake_daemon)
    monkeypatch.setattr(egeria_clients, "egeria_client", fake_client)
    monkeypatch.setattr(egeria_clients, "is_person_token_refused", lambda exc: isinstance(exc, _Refused))
    sender = openlineage._EgeriaSender()
    monkeypatch.setattr(openlineage, "_EGERIA", sender)
    st = SimpleNamespace(rm=rm, clients=clients, made=made, sender=sender)
    yield st
    if rm.block is not None:
        rm.block.set()


def _step(step="s1", *, raise_=None, note=None):
    result = {}
    try:
        with sco.observe(step, "none", "low", entity_type="database", slug="coco", resource=DB,
                         job_family="analysis") as obs:
            if note:
                openlineage.note_failure(note)
            result["value"] = 42
            if raise_ is not None:
                raise raise_
    except BaseException as exc:  # noqa: BLE001 - the tests check what the step raised
        if raise_ is None or type(exc) is not type(raise_):
            raise
    return obs[0], result


def test_start_and_complete_go_to_the_daemon_as_res_service_account(egeria):
    obs, result = _step()
    assert result == {"value": 42}
    assert [e["eventType"] for e, _g in egeria.rm.published] == ["START", "COMPLETE"]
    assert {g for _e, g in egeria.rm.published} == {DAEMON_GUID}
    assert obs.openlineage["transport"] == "egeria"
    assert (obs.openlineage["emitted"], obs.openlineage["failed"]) == (2, 0)
    assert egeria.rm.published[1][0]["run"]["runId"] == obs.openlineage["run_id"]
    # RE's own service account, for this named use, on a client the worker thread owns.
    assert ("daemon", egeria_clients.DaemonReason.OPENLINEAGE) in egeria.made
    assert ("client", "openlineage run events", False) in egeria.made
    assert egeria.rm.threads and all(t.startswith("re-openlineage") for t in egeria.rm.threads)


def test_daemon_guid_is_looked_up_once_and_cached(egeria):
    _step("a")
    _step("b")
    assert egeria.rm.lookups == ["qs-integration-daemon"]
    assert len(egeria.rm.published) == 4


def test_a_step_that_raises_ends_in_fail(egeria):
    _step(raise_=ValueError("boom password=hunter2"))
    start, fail = (e for e, _g in egeria.rm.published)
    assert (start["eventType"], fail["eventType"]) == ("START", "FAIL")
    assert "hunter2" not in fail["run"]["facets"]["errorMessage"]["message"]


def test_a_cancelled_step_ends_in_abort(egeria):
    _step(raise_=asyncio.CancelledError())
    assert [e["eventType"] for e, _g in egeria.rm.published] == ["START", "ABORT"]


def test_a_send_that_raises_is_counted_and_the_step_is_unchanged(egeria, caplog):
    egeria.rm.fail_with = RuntimeError("Egeria said no")
    obs, result = _step()
    assert result == {"value": 42}
    assert (obs.openlineage["emitted"], obs.openlineage["failed"]) == (0, 2)
    assert "Egeria said no" in obs.openlineage["last_error"]
    assert "not delivered via egeria" in caplog.text


def test_a_send_that_hangs_is_cut_off_at_the_timeout_and_counted(egeria, monkeypatch):
    monkeypatch.setenv("RE_OPENLINEAGE_TIMEOUT_S", "0.2")
    egeria.rm.block = threading.Event()
    t0 = time.perf_counter()
    obs, result = _step()
    elapsed = time.perf_counter() - t0
    assert result == {"value": 42}
    assert elapsed < 1.5          # two events, each waited on for at most 0.2 s
    assert obs.openlineage["failed"] == 2 and obs.openlineage["emitted"] == 0
    assert "within 0.2s" in obs.openlineage["last_error"]


def test_events_past_the_backlog_limit_fail_at_once(egeria, monkeypatch):
    monkeypatch.setenv("RE_OPENLINEAGE_TIMEOUT_S", "0.1")
    monkeypatch.setattr(openlineage, "_EGERIA_MAX_PENDING", 1)
    egeria.rm.block = threading.Event()
    obs, _ = _step()
    assert obs.openlineage["failed"] == 2
    assert "already waiting for Egeria" in obs.openlineage["last_error"]


def test_a_missing_daemon_is_counted_and_looked_up_again_next_time(egeria):
    egeria.rm.servers = []
    obs, result = _step()
    assert result == {"value": 42}
    assert obs.openlineage["failed"] == 2
    assert "integration daemon 'qs-integration-daemon' not found" in obs.openlineage["last_error"]
    egeria.rm.servers = FakeRuntimeManager().servers
    obs2, _ = _step()
    assert (obs2.openlineage["emitted"], obs2.openlineage["failed"]) == (2, 0)
    assert len(egeria.rm.lookups) == 3      # one failed lookup per event of the first step, then one that is cached


def test_several_servers_with_the_name_pick_the_exact_qualified_name(egeria):
    other = {"elementHeader": {"guid": "other"}, "properties": {"qualifiedName": "x::qs-integration-daemon-2"}}
    egeria.rm.servers = [other] + egeria.rm.servers
    obs, _ = _step()
    assert obs.openlineage["failed"] == 0
    assert {g for _e, g in egeria.rm.published} == {DAEMON_GUID}


def test_several_servers_with_the_name_and_no_exact_match_are_refused(egeria):
    egeria.rm.servers = [{"elementHeader": {"guid": g}, "properties": {"qualifiedName": f"x::{g}"}} for g in ("one", "two")]
    obs, result = _step()
    assert result == {"value": 42}
    assert obs.openlineage["failed"] == 2 and egeria.rm.published == []
    assert "2 servers named 'qs-integration-daemon'" in obs.openlineage["last_error"]


def test_a_timed_out_event_not_yet_started_is_dropped(egeria, monkeypatch):
    monkeypatch.setenv("RE_OPENLINEAGE_TIMEOUT_S", "0.1")
    egeria.rm.block = threading.Event()
    obs, _ = _step()              # START is in flight and blocked; COMPLETE waits behind it and times out
    assert obs.openlineage["failed"] == 2
    egeria.rm.block.set()
    deadline = time.time() + 5
    while egeria.sender._pending and time.time() < deadline:
        time.sleep(0.02)
    assert egeria.sender._pending == 0
    assert [e["eventType"] for e, _g in egeria.rm.published] == ["START"]   # COMPLETE was cancelled, not sent late


def test_no_daemon_setting_is_a_counted_failure(egeria, monkeypatch):
    monkeypatch.delenv("RE_OPENLINEAGE_DAEMON")
    obs, _ = _step()
    assert obs.openlineage["failed"] == 2
    assert "RE_OPENLINEAGE_DAEMON is not set" in obs.openlineage["last_error"]
    assert egeria.rm.published == []


def test_a_refused_token_is_renewed_and_the_event_sent_once_more(egeria):
    egeria.rm.refuse_once = True
    obs, _ = _step()
    assert egeria.clients.refreshed == 1
    assert (obs.openlineage["emitted"], obs.openlineage["failed"]) == (2, 0)


def test_work_egeria_dispatched_sends_nothing(egeria):
    with openlineage.suppressed():
        obs, _ = _step()
    assert egeria.rm.published == [] and egeria.made == []
    assert obs.openlineage["transport"] == "off"


def test_a_step_on_an_event_loop_still_sends(egeria):
    async def main():
        return _step()

    obs, _ = asyncio.run(main())
    assert (obs.openlineage["emitted"], obs.openlineage["failed"]) == (2, 0)
