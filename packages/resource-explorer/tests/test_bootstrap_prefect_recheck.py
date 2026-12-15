"""While the Prefect pool is in a warning state, the monitor asks the pool alone again every minute. A restart used to
leave a false warning on the banner until the next full pass, ten minutes later."""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from resource_explorer import bootstrap as bs
from tests.test_bootstrap_prefect_pool_liveness import (  # noqa: F401 -- two are autouse fixtures
    ON_SHA,
    _clear_pool_status,
    _client,
    _fake_worker,
    _own_sha,
)

OLD = "re-worker-ffffffffffff-host"     # the worker from before the restart: still live, other code


class _Clock:
    """A stop event and a monotonic clock in one: waiting moves the clock, and the loop ends at `until`."""

    def __init__(self, until):
        self.now, self.until, self.waits, self.stopped = 0.0, until, [], False

    def monotonic(self):
        return self.now

    def is_set(self):
        return self.stopped

    def wait(self, seconds):
        self.waits.append(seconds)
        self.now += seconds
        self.stopped = self.stopped or self.now >= self.until
        return self.stopped


@pytest.fixture
def run(monkeypatch, tmp_path):
    """Run the monitor for `until` seconds; `workers(now)` is what Prefect lists (an exception is raised)."""
    seen = SimpleNamespace(passes=[], checks=[], clock=None)
    monkeypatch.setattr(bs, "_prefect_enabled", lambda: True)
    monkeypatch.setattr(bs, "_monitor_started_at", None)
    real = bs.check_prefect_pool_workers

    def go(workers, until, interval=600):
        clock = seen.clock = _Clock(until)
        monkeypatch.setattr(bs, "time", SimpleNamespace(monotonic=clock.monotonic))
        for name in ("check_and_heal", "_data_class_pass", "_purposes_pass"):
            monkeypatch.setattr(bs, name, lambda *a, _n=name, **k: seen.passes.append((_n, clock.now)))

        def check(*_a, **_k):
            seen.checks.append(clock.now)
            listed = workers(clock.now)
            client = _client([] if isinstance(listed, Exception) else listed)
            if isinstance(listed, Exception):
                client.read_workers_for_work_pool.side_effect = listed
            with patch("resource_explorer.surveyors.prefect_adapter.re_prefect_client", return_value=client):
                return real(pool="resource-explorer-pool")

        monkeypatch.setattr(bs, "check_prefect_pool_workers", check)
        bs._loop(tmp_path, interval, clock)
        return seen

    return go


def _live(name):
    return _fake_worker(name, datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))


def _warnings(caplog):
    return [r for r in caplog.records if "Prefect work pool" in r.getMessage() and r.levelno >= logging.WARNING]


def test_a_worker_that_registers_after_the_first_check_clears_the_warning_a_minute_later(run, caplog):
    caplog.set_level(logging.INFO, logger=bs.log.name)
    seen = run(lambda now: [_live(OLD)] if now < 30 else [_live(OLD), _live(ON_SHA)], until=600)
    assert seen.checks == [0, 60], "asked again once, then back to the normal interval"
    assert seen.clock.waits == [60, 540]
    pool = bs.get_status()["prefect_pool"]
    assert pool["dispatch_refused"] == "" and pool["dispatch_to"]
    assert len(_warnings(caplog)) == 1


@pytest.mark.parametrize("listed", [[], [_fake_worker(OLD, "2026-01-01T00:00:00Z")], "wrong code",
                                    ConnectionError("down")], ids=["none", "stale", "other code", "unreachable"])
def test_a_lasting_problem_keeps_its_warning_is_logged_once_and_adds_no_full_pass(run, caplog, listed):
    caplog.set_level(logging.INFO, logger=bs.log.name)
    seen = run(lambda now: [_live(OLD)] if listed == "wrong code" else listed, until=1800)
    assert [p for p in seen.passes if p[0] == "check_and_heal"] == [("check_and_heal", t) for t in (0, 600, 1200)]
    assert len(seen.passes) == 9, "the seeds run with the pass, no more often"
    assert seen.checks == list(range(0, 1800, 60))
    assert len(_warnings(caplog)) == 1
    assert bs.prefect_pool_needs_recheck(bs._prefect_pool_status)
    assert bs.get_status()["prefect_pool"]["starting"] is False


def test_a_healthy_pool_and_one_switched_off_are_not_asked_again(run, monkeypatch):
    assert run(lambda now: [_live(ON_SHA)], until=600).checks == [0]
    monkeypatch.setattr(bs, "_prefect_enabled", lambda: False)
    seen = run(lambda now: [], until=600)
    assert seen.checks == [0, 0] and seen.clock.waits == [600]


def test_stop_ends_the_loop_without_another_check(run):
    seen = run(lambda now: [], until=60)
    assert seen.checks == [0] and seen.clock.waits == [60]


def test_just_after_the_start_a_missing_worker_is_said_as_checking(monkeypatch):
    monkeypatch.setattr(bs, "_prefect_enabled", lambda: True)
    now = [1000.0]
    monkeypatch.setattr(bs, "time", SimpleNamespace(monotonic=lambda: now[0]))
    none = bs.PrefectPoolStatus(reachable=True)
    monkeypatch.setattr(bs, "_monitor_started_at", None)
    assert not bs._prefect_starting(none), "the monitor has not started in this process"
    monkeypatch.setattr(bs, "_monitor_started_at", 1000.0)
    assert bs._prefect_starting(none)
    assert not bs._prefect_starting(bs.PrefectPoolStatus(reachable=True, live_count=1))
    assert not bs._prefect_starting(bs.PrefectPoolStatus(reachable=False)), "a server that is down is said at once"
    assert not bs._prefect_starting(bs.PrefectPoolStatus(reachable=True, pool_exists=False))
    now[0] += bs.PREFECT_STARTING_SECONDS
    assert not bs._prefect_starting(none)
