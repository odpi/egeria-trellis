"""Who holds the registry's database connections, and what to do when none is free.

The registry's pool has a fixed number of connections. When all are in use:

- a caller on the web server's own thread waits one second at most, never the pool's 30: while that thread waits, the
  server answers nobody. The request gets a 503 that says the database is busy;
- every other thread waits as long as the pool says;
- the log says what holds them: the code that took each one, for how long, and whether its thread still runs. It names code
  only, never a statement, a value or an address.
"""
from __future__ import annotations

import itertools
import logging
import os
import sys
import threading
import time
from collections import defaultdict
from dataclasses import dataclass, replace

from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.pool import QueuePool

log = logging.getLogger(__name__)

BUSY_WORDS = "Every database connection is in use. Try again in a moment."
#: The longest the web server's own thread waits for a connection. After one such wait the next callers on it do not wait
#: at all for a while, or a page's many requests would each stop the server for a second.
SERVER_WAIT_SECONDS = 1.0
NO_WAIT_SECONDS = 5.0
#: A warning names the holders at most this often; the ordinary status line is written at most this often.
REPORT_EVERY_SECONDS = 60.0
STATUS_EVERY_SECONDS = 300.0
#: The warning comes before the pool is empty, so that a slow leak is seen while Resource Explorer still answers.
REPORT_AT = 0.75

_ROOT = os.path.dirname(os.path.abspath(__file__)) + os.sep
_SKIP = (os.path.join(_ROOT, "registry.py"), os.path.abspath(__file__))


@dataclass(frozen=True)
class Holder:
    pool: int
    since: float
    thread: int
    where: str
    #: False while the caller waits for a free connection or for a new one to open.
    has_it: bool


_held: dict[int, Holder] = {}
_keys = itertools.count(1)
_server_thread: int | None = None
_no_wait_until = _last_report = _last_status = float("-inf")


def connect_args(url: str) -> dict:
    """A limit on opening a connection, as the vector store has, unless the address sets its own. The pool counts a place
    as used before its connection is open, so an opening that never ends takes the place for good."""
    from resource_explorer.config import get_config

    return {} if "connect_timeout" in url else {"connect_timeout": get_config().pgvector.connect_timeout_seconds}


def on_server_thread() -> None:
    """Called for each request, on the web server's own thread."""
    global _server_thread
    _server_thread = threading.get_ident()


class RegistryPool(QueuePool):
    """SQLAlchemy's pool, with a wait that depends on the thread. The wait is set here, not by a look at the pool before
    asking it: between the look and the asking another thread can take the last connection."""

    @property
    def _timeout(self) -> float:
        if threading.get_ident() != _server_thread:
            return self._wait
        return 0.0 if time.monotonic() < _no_wait_until else min(SERVER_WAIT_SECONDS, self._wait)

    @_timeout.setter
    def _timeout(self, seconds: float) -> None:
        self._wait = seconds

    def recreate(self) -> RegistryPool:
        """SQLAlchemy builds the new pool with `timeout=self._timeout`, which on the server's own thread is its short wait:
        the new pool gets the real one."""
        new = super().recreate()
        new._wait = self._wait
        return new


def _where() -> str:
    """The code that asked for the connection: `file:line function`, and the registry method it went through."""
    frame, method = sys._getframe(2), ""
    while frame is not None:
        name = frame.f_code.co_filename
        if name in _SKIP:
            if frame.f_code.co_name not in ("_conn", "ambient_transaction"):
                method = frame.f_code.co_name
        elif not name.endswith("contextlib.py"):
            return f"{name.removeprefix(_ROOT) if name.startswith(_ROOT) else os.path.basename(name)}:{frame.f_lineno} {frame.f_code.co_name}" + (f" (registry.{method})" if method else "")
        frame = frame.f_back
    return f"registry.{method}"


def take(engine):
    """(a connection from the engine's pool, the key to give back to `returned`)."""
    global _no_wait_until
    key = next(_keys)
    asking = _held[key] = Holder(id(engine.pool), time.monotonic(), threading.get_ident(), _where(), False)
    try:
        raw = engine.raw_connection()
    except BaseException as exc:
        if isinstance(exc, PoolTimeout):
            if asking.thread == _server_thread:
                _no_wait_until = time.monotonic() + NO_WAIT_SECONDS
            report(engine)
        _held.pop(key, None)
        raise
    _held[key] = replace(asking, since=time.monotonic(), has_it=True)
    if isinstance(engine.pool, RegistryPool):
        if engine.pool.checkedout() >= limit(engine) * REPORT_AT:
            report(engine)
        else:
            _status(engine)
    return raw, key


def returned(key: int) -> None:
    _held.pop(key, None)


def limit(engine) -> int:
    """The most connections the pool hands out at once."""
    return engine.pool.size() + engine.pool._max_overflow


def _mine(engine) -> tuple[list[Holder], list[Holder]]:
    """(those that hold a connection, those that wait for one)."""
    all_ = [h for h in list(_held.values()) if h.pool == id(engine.pool)]
    return [h for h in all_ if h.has_it], [h for h in all_ if not h.has_it]


def _lines(some: list[Holder]) -> list[str]:
    running, now, groups = {t.ident for t in threading.enumerate()}, time.monotonic(), defaultdict(list)
    for h in some:
        groups[(h.where, h.thread in running)].append(now - h.since)
    return [f"{len(ages)} x {where}, the longest for {max(ages):.0f} s{'' if alive else ', by a thread that has ended'}"
            for (where, alive), ages in sorted(groups.items(), key=lambda g: -len(g[1]))]


def _counts(engine) -> str:
    """The pool's own count beside ours. A gap that stays is places the pool counts as used and no code of ours holds."""
    have, ask = _mine(engine)
    out = engine.pool.checkedout()
    return (f"{out} of {limit(engine)} registry database connections are in use: {len(have)} held by code, "
            f"{len(ask)} waiting or opening, {max(0, out - len(have) - len(ask))} not accounted for")


def report(engine) -> None:
    """Log what holds the connections, at most once a minute."""
    global _last_report
    now = time.monotonic()
    if now - _last_report < REPORT_EVERY_SECONDS:
        return
    _last_report = now
    have, ask = _mine(engine)
    log.warning("%s. Held by: %s. Waiting or opening: %s", _counts(engine),
                "; ".join(_lines(have)[:12]) or "nothing recorded", "; ".join(_lines(ask)[:12]) or "nobody")


def _status(engine) -> None:
    """The ordinary line, so that a count that creeps up over an hour can be read back from the log."""
    global _last_status
    now = time.monotonic()
    if now - _last_status < STATUS_EVERY_SECONDS:
        return
    _last_status = now
    log.info("%s", _counts(engine))
