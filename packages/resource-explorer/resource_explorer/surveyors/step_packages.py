"""Load the installed Analytic Library packages one by one, so a broken one is left out and the others still load.

`trellis_analytics.discovery.discover()` raises on the first package that does not load. That is right for a generator,
which must not write a file from half the steps, and it stays the library's default. Resource Explorer serves people while
a package is broken, so it asks here instead: every package that loads is returned, and every one that does not is
recorded in `left_out()` with a reason a page can show.

When everything loads, this is `discover()` itself and nothing else.

The reasons never carry an exception's own message: a package's message can hold a path, a password or a token. They say
the kind of failure and the module and line it came from.
"""
from __future__ import annotations

import logging
import re
import threading
from dataclasses import asdict, dataclass

log = logging.getLogger(__name__)

_IDENTIFIER = re.compile(r"[A-Za-z_][\w.]*\Z")
_lock = threading.Lock()
_left_out: tuple["LeftOut", ...] = ()


@dataclass(frozen=True)
class LeftOut:
    """One package entry that did not load: the entry's name (by convention the step's), its package, and why."""
    entry_point: str
    package: str
    version: str
    why: str


class NotAStepDescription(TypeError):
    """An entry point gave something that is not a manifest."""


def _where(exc: BaseException) -> str:
    """`module, line n` of the innermost frame, by module name (never a file path), or ""."""
    tb, where = exc.__traceback__, ""
    while tb is not None:
        module = str(tb.tb_frame.f_globals.get("__name__") or "")
        if _IDENTIFIER.match(module):
            where = f"{module}, line {tb.tb_lineno}"
        tb = tb.tb_next
    return where


def reason(exc: BaseException) -> str:
    """Why a package did not load, in words that never quote the exception's own message."""
    name = str(getattr(exc, "name", "") or "")
    named = name if _IDENTIFIER.match(name) else ""
    if isinstance(exc, NotAStepDescription):
        return "it does not give a step description Resource Explorer can read"
    if isinstance(exc, ModuleNotFoundError) and named:
        return f"it needs the Python module '{named}', which is not installed here"
    if isinstance(exc, ImportError) and named:
        return f"something it needs could not be imported from '{named}'"
    if isinstance(exc, SyntaxError):
        return "its code has a syntax error" + (f" on line {exc.lineno}" if exc.lineno else "")
    if isinstance(exc, SystemExit):
        return "it tried to stop the program while it was loading"
    where = _where(exc)
    return f"{type(exc).__name__} while it was loading" + (f" ({where})" if where else "")


def _entries():
    """Every entry point the library reads, in its order: its own lookup, so the two can never look in different places."""
    from trellis_analytics import discovery

    for _group, ep in discovery._entry_points():
        yield ep


def _manifests_of(ep) -> list:
    """What one entry point provides, read as the library reads it: a manifest, a list, or a callable giving either."""
    from trellis_analytics.manifest import RoutineManifest, StepManifest

    kinds = (RoutineManifest, StepManifest)
    obj = ep.load()
    if callable(obj) and not isinstance(obj, kinds):
        obj = obj()
    items = list(obj) if isinstance(obj, (list, tuple)) else [obj]
    if not all(isinstance(m, kinds) for m in items):
        raise NotAStepDescription()
    return items


def _remember(now: tuple[LeftOut, ...]) -> None:
    """Keep the latest answer; log an entry when it is first left out or its reason changes, not on every read."""
    global _left_out
    with _lock:
        before, _left_out = _left_out, now
    for gone in now:
        if gone not in before:
            log.error("analytic package left out, the others are loaded: %s", sentence(gone))


def sentence(entry: LeftOut) -> str:
    package = f"package {entry.package} {entry.version}".rstrip() if entry.package else "its package"
    return f"'{entry.entry_point}' is not available: {package} could not be loaded: {entry.why}"


def _check(found: dict) -> str:
    """The library's own warnings about the loaded steps' purposes and questions; what went wrong when they could not be
    made, else "". They only warn: they never decide what loads."""
    from trellis_analytics import discovery

    try:
        discovery.check_purposes(found)
        discovery.check_questions(found)
    except Exception as exc:  # noqa: BLE001 - handed back to the caller, which says it
        return type(exc).__name__
    return ""


def load(*, check: bool = True) -> dict:
    """name -> manifest for every installed package that loads. `check` is `discover`'s own."""
    from trellis_analytics import discovery

    try:
        found = discovery.discover() if check else discovery.discover(check=False)
        _remember(())
        return found
    except (Exception, SystemExit):  # noqa: BLE001 - find out which one, below
        pass
    found, gone = {}, []
    for ep in _entries():
        try:
            for m in _manifests_of(ep):
                found[m.name] = m
        except (Exception, SystemExit) as exc:  # noqa: BLE001 - this one is left out, with its reason
            dist = getattr(ep, "dist", None)
            gone.append(LeftOut(ep.name, dist.name if dist else "", dist.version if dist else "", reason(exc)))
    _remember(tuple(gone))
    if check and (why := _check(found)):
        log.warning("step purposes and questions not checked: %s", why)
    return found


def left_out() -> list[dict]:
    """What the last `load()` left out: [{entry_point, package, version, why}]."""
    return [asdict(e) for e in _left_out]


def unavailable_reason(step_key: str, package: str = "") -> str:
    """The sentence for a step whose installed package did not load, else ""."""
    for e in _left_out:
        if e.entry_point == step_key or (package and e.package == package):
            return sentence(e)
    return ""
