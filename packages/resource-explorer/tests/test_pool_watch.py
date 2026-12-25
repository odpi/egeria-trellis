"""When every registry connection is in use: the web server keeps answering, Resource Explorer works again once connections
are free, and the log names what holds them without any value."""
from __future__ import annotations

import asyncio
import logging
import threading
import time

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import TimeoutError as PoolTimeout

from resource_explorer import pool_watch
from resource_explorer.registry import ProjectRegistry
from resource_explorer.web import app as web

PLACES = 3


@pytest.fixture
def small(tmp_path, monkeypatch):
    """A registry whose pool has three places, handed to every caller in the app."""
    reg = ProjectRegistry(db_path=str(tmp_path / "pool.db"))
    reg.engine = create_engine(reg.database_url, poolclass=pool_watch.RegistryPool, pool_size=2, max_overflow=1, pool_timeout=30,
                               connect_args={"check_same_thread": False})
    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry", lambda *a, **k: reg)
    for name in ("_no_wait_until", "_last_report", "_last_status"):
        monkeypatch.setattr(pool_watch, name, float("-inf"))
    monkeypatch.setattr(pool_watch, "_server_thread", None)
    monkeypatch.setattr(web, "_ready_probe", None)
    monkeypatch.setattr(web, "READY_SECONDS", 0.5)
    return reg


def _hold_every_place(reg):
    """Hold all the places from another thread; the result lets them go."""
    let_go, holding = threading.Event(), threading.Semaphore(0)

    def hold():
        with reg._conn() as conn:
            conn.execute("SELECT 'a private value'")
            holding.release()
            let_go.wait(30)

    threads = [threading.Thread(target=hold, daemon=True) for _ in range(PLACES)]
    for t in threads:
        t.start()
    for _ in threads:
        assert holding.acquire(timeout=5)

    def end():
        let_go.set()
        for t in threads:
            t.join(5)

    return end


def test_with_the_pool_empty_the_server_answers_and_recovers_without_a_restart(small):
    end = _hold_every_place(small)

    async def run():
        transport = httpx.ASGITransport(app=web.app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            began, longest, stop = time.monotonic(), [0.0], False

            async def others():
                """The rest of the server: how long was its thread away at most?"""
                while not stop:
                    t = time.monotonic()
                    assert (await client.get("/health")).status_code == 200
                    longest[0] = max(longest[0], time.monotonic() - t)
                    await asyncio.sleep(0.01)

            beside = asyncio.create_task(others())
            full = await client.get("/health/ready")
            took = time.monotonic() - began
            again = await client.get("/health/ready")
            await asyncio.to_thread(end)
            until = time.monotonic() + 5
            while (after := await client.get("/health/ready")).status_code != 200 and time.monotonic() < until:
                await asyncio.sleep(0.05)
            stop = True
            await beside
            return full, took, again, after, longest[0]

    full, took, again, after, longest = asyncio.run(run())
    assert full.status_code == again.status_code == 503 and full.json()["database"] == "no answer"
    assert took < 2, "the answer does not wait for the pool's 30 seconds"
    assert longest < 0.4, "the check never kept the server's own thread"
    assert after.status_code == 200 and after.json()["database"] == "ok"
    assert small.engine.pool.checkedout() == 0


def test_the_servers_own_thread_waits_a_second_once_and_others_the_pools_time(small):
    end = _hold_every_place(small)
    small.engine.pool._timeout = 1.6
    try:
        waits = []
        for server in (True, True, False):
            pool_watch._server_thread = threading.get_ident() if server else None
            began = time.monotonic()
            with pytest.raises(PoolTimeout), small._conn():
                pass
            waits.append(time.monotonic() - began)
    finally:
        end()
    assert 0.9 < waits[0] < 1.5 and waits[1] < 0.3 and waits[2] > 1.5
    pool_watch.on_server_thread()
    with small._conn() as conn:
        assert conn.execute("SELECT 1").fetchone()[0] == 1, "a free connection is given at once, also just after a refusal"


def test_a_route_with_no_free_connection_says_the_database_is_busy():
    answer = web._database_busy(None, PoolTimeout("QueuePool limit of size 15 overflow 25 reached"))
    assert answer.status_code == 503 and pool_watch.BUSY_WORDS.encode() in answer.body and b"QueuePool" not in answer.body
    assert web.app.exception_handlers[PoolTimeout] is web._database_busy


def test_the_log_names_the_holders_and_no_values(small, caplog):
    small.engine.pool._timeout = 0.1
    end = _hold_every_place(small)
    caplog.clear()
    pool_watch._last_report = float("-inf")
    try:
        with caplog.at_level(logging.INFO, logger=pool_watch.__name__):
            for _ in range(2):
                with pytest.raises(PoolTimeout), small._conn():
                    pass
    finally:
        end()
    said = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING and "3 of 3" in r.getMessage()]
    assert len(said) == 1, "at most once a minute"
    assert "3 held by code" in said[0] and "test_pool_watch.py" in said[0] and " hold, the longest for" in said[0]
    assert "a private value" not in said[0] and "sqlite" not in said[0] and "/" not in said[0] and "SELECT" not in said[0]
    assert not [h for h in pool_watch._held.values() if h.pool == id(small.engine.pool)], "nothing stays on the list afterwards"


def test_a_place_nobody_holds_is_counted_apart(small):
    record = small.engine.pool._do_get()
    try:
        assert "0 held by code, 0 waiting or opening, 1 not accounted for" in pool_watch._counts(small.engine)
    finally:
        small.engine.pool._do_return_conn(record)


def test_opening_a_connection_has_a_time_limit():
    assert pool_watch.connect_args("postgresql://h/d")["connect_timeout"] > 0
    assert pool_watch.connect_args("postgresql://h/d?connect_timeout=3") == {}, "the address's own limit stands"


def test_a_pool_made_again_on_the_servers_thread_keeps_the_real_wait(small, monkeypatch):
    monkeypatch.setattr(pool_watch, "_server_thread", threading.get_ident())
    assert small.engine.pool._timeout == pool_watch.SERVER_WAIT_SECONDS
    small.engine.dispose()
    monkeypatch.setattr(pool_watch, "_server_thread", None)
    assert small.engine.pool._timeout == 30
