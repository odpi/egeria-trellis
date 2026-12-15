"""The decision trace, D0: a local record of every choice a person makes in RE (the project owner's word 2026-12-14).

One row per choice in the ``decisions`` table (``registry.DECISIONS_DDL``): who, when, in which root (an investigation,
a work list, or ``unfiled``), about which resource and stage, what was offered and what was chosen.

**Same transaction.** ``decision(...)`` opens the registry's ambient transaction (``ProjectRegistry.
ambient_transaction``): every registry write the action makes on this thread joins it, and the decision row is written
last, on the same connection, then everything commits together. So:

- the action fails (raises) → no decision row. What the action had already written stays exactly as it would have
  without the trace (each write sits on its own savepoint, as it had its own connection before);
- the decision row fails → the action's writes roll back with it, and the request fails.

**The root** comes from the request, never from membership (a resource held by several investigations is not in one
root): an investigation-scoped route passes its own; any other route takes the screen's ``X-RE-Root`` header
(``investigation:<slug>`` or ``work_list:<slug>``), set by ``re-api.js`` from the open investigation or work list.
A root the caller cannot see, or none, is ``unfiled``.

**The offer** is by reference only: ids, names, versions, counts, the proposed and alternative values shown. Never file
or column contents (``_check_values`` refuses long strings as a backstop). Where a route does not receive what the
screen showed, the offer is ``NOT_RECORDED``, never ``{}``.

**Visibility** is the root's: a private investigation's decisions are its owner's (``visible_to``), and the stored
``visibility`` answers for a root that no longer exists.
"""
from __future__ import annotations

import contextvars
import json
import logging
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime

from resource_explorer import disposition_reasons

logger = logging.getLogger(__name__)

#: Bumped when what goes into offer_json / choice_json changes shape (no migration needed for that).
#: 2: a disposition's reason is kept, so a blank one means none was given (disposition_reasons.REASON_VERSION).
SCHEMA_VERSION = 2

#: The offer when the route does not receive what the screen showed. Absence is said, never an empty offer.
NOT_RECORDED = {"not_recorded": True}

ROOT_TYPES = ("investigation", "work_list", "unfiled")
UNFILED = "unfiled"
SHARED, CREATOR_ONLY = "shared", "creator-only"

KINDS = ("disposition", "proposal", "publish", "override", "promote", "remove", "feedback", "dismiss_rfa", "scope",
         "define",
         # Check for changes flagged a resource as changed at its source (change_check.py): what was noticed, by whom
         "change_check")
ACTIONS = ("set", "change", "clear", "confirm", "reject", "not_now", "edit_confirm", "publish", "withhold", "remove",
           "promote", "give", "dismiss",
           # kind "define": how an investigation or work list itself is defined
           "create", "edit", "add_member", "remove_member", "close", "suspend", "reopen", "reclassify", "delete", "link",
           "attach", "hide", "set_owner",
           # kind "change_check": the resource was flagged as changed; nothing was re-surveyed or re-imported
           "flag")

#: Kinds whose routes write outside RE (Egeria): never in the shared transaction (``route(..., external=True)``).
EXTERNAL_KINDS = ("publish", "promote", "remove")

#: The actor of a choice made with no signed-in person (a script, the CLI without a session).
SERVICE_ACTOR = "re-service"

#: The request header the screens send: "investigation:<slug>", "work_list:<slug>", or absent.
ROOT_HEADER = "X-RE-Root"

#: The raw header value for this request (set by the web middleware).
REQUEST_ROOT: contextvars.ContextVar = contextvars.ContextVar("decision_request_root", default="")

#: A string longer than this in an offer or choice is refused: they hold references, not contents.
MAX_VALUE_CHARS = 300


class DecisionValueRefused(ValueError):
    """An offer or choice held something that is not a reference (too long to be an id, name or enum value)."""


@dataclass
class Root:
    root_type: str = UNFILED
    root_slug: str = ""
    visibility: str = SHARED


@dataclass
class Decision:
    """The decision being made: a route may fill or change any field inside the ``decision`` block."""
    kind: str
    action: str
    entity_type: str = ""
    entity_slug: str = ""
    stage: str = ""
    offer: dict | None = None
    choice: dict | None = None
    outcome_of: str = ""
    root: Root = field(default_factory=Root)
    skip: bool = False          # the route found nothing was chosen after all (e.g. a no-op): no row
    id: str = ""
    actor: str = ""             # who decided, when it is not the signed-in caller (a schedule); '' = the caller
    reason: str = ""            # what the person said for it; refused when too long (disposition_reasons.check)


# ── the root ────────────────────────────────────────────────────────────────────────────────────────────────────────

def _caller_id() -> str:
    from resource_explorer.registry import current_user_id

    return current_user_id()


def resolve_root(registry, root_type: str, root_slug: str) -> Root:
    """The root as the caller may use it: an investigation or work list they can see, with its visibility; else
    ``unfiled``. Never guessed from membership."""
    root_type, root_slug = (root_type or "").strip(), (root_slug or "").strip()
    uid = _caller_id()
    if root_type == "investigation" and root_slug:
        inv = registry.get_investigation(root_slug, user_id=uid)
        if inv:
            return Root("investigation", inv["slug"], CREATOR_ONLY if registry.is_creator_only(inv) else SHARED)
    if root_type == "work_list" and root_slug:
        from resource_explorer.work_lists import WorkLists

        wl = WorkLists(registry).get(root_slug)
        if wl:
            inv_slug = (wl.get("investigation") or "").strip()
            if not inv_slug:
                return Root("work_list", wl["slug"], SHARED)
            inv = registry.get_investigation(inv_slug, user_id=uid)
            if inv:
                return Root("work_list", wl["slug"], CREATOR_ONLY if registry.is_creator_only(inv) else SHARED)
    return Root()


def request_root(registry, root_type: str = "", root_slug: str = "") -> Root:
    """The root of this request: the route's own when it names one (an investigation-scoped route), else the
    screen's ``X-RE-Root`` header, else ``unfiled``."""
    if not root_type:
        raw = REQUEST_ROOT.get() or ""
        if ":" in raw:
            root_type, root_slug = raw.split(":", 1)
    return resolve_root(registry, root_type, root_slug)


# ── writing ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def _check_values(value, where: str) -> None:
    if isinstance(value, str):
        if len(value) > MAX_VALUE_CHARS:
            raise DecisionValueRefused(f"{where}: a decision holds references, not contents ({len(value)} characters)")
    elif isinstance(value, dict):
        for k, v in value.items():
            _check_values(v, f"{where}.{k}")
    elif isinstance(value, (list, tuple)):
        for i, v in enumerate(value):
            _check_values(v, f"{where}[{i}]")


def record(conn, d: Decision, *, request_id: str = "") -> str:
    """Write one decision row on ``conn`` (the action's own transaction). Returns its id."""
    if d.kind not in KINDS:
        raise ValueError(f"unknown decision kind {d.kind!r}")
    if d.action not in ACTIONS:
        raise ValueError(f"unknown decision action {d.action!r}")
    if not d.offer:
        raise ValueError("a decision's offer is a reference or NOT_RECORDED, never empty")
    if not d.choice:
        raise ValueError("a decision's choice is never empty")
    _check_values(d.offer, "offer")
    _check_values(d.choice, "choice")
    reason = disposition_reasons.check(d.reason)
    d.id = d.id or uuid.uuid4().hex
    conn.execute(
        "INSERT INTO decisions (id, ts, actor, root_type, root_slug, entity_type, entity_slug, stage, kind, action, "
        "offer_json, choice_json, reason_code, reason_text, outcome_of, request_id, visibility, schema_version) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?, ?, ?)",
        (d.id, datetime.now(UTC).isoformat(timespec="microseconds"), d.actor or _caller_id() or SERVICE_ACTOR,
         d.root.root_type, d.root.root_slug, d.entity_type or "", d.entity_slug or "", d.stage or "", d.kind, d.action,
         json.dumps(d.offer, sort_keys=True, default=str), json.dumps(d.choice, sort_keys=True, default=str),
         reason, d.outcome_of or "", request_id or "", d.root.visibility, SCHEMA_VERSION),
    )
    return d.id


@contextmanager
def decision(registry, kind: str, action: str, *, entity_type: str = "", entity_slug: str = "", stage: str = "",
             offer: dict | None = None, choice: dict | None = None, root_type: str = "", root_slug: str = "",
             outcome_of: str = "", root: Root | None = None, actor: str = "", reason: str = ""):
    """The one helper every choice route calls, around the action's local writes (module doc: same transaction).

    ``offer``: what the screen offered, by reference, or ``NOT_RECORDED``. ``choice``: what was chosen. Either can be
    set on the yielded ``Decision`` inside the block (e.g. from the action's result). ``d.skip = True`` writes no row."""
    from resource_explorer.registry import DECISION_SCOPE

    d = Decision(kind=kind, action=action, entity_type=entity_type, entity_slug=entity_slug, stage=stage,
                 offer=offer, choice=choice, outcome_of=outcome_of, actor=actor, reason=reason,
                 root=root if root is not None else request_root(registry, root_type, root_slug),
                 id=uuid.uuid4().hex)
    scope = {"decision_id": d.id, "root_type": d.root.root_type, "root_slug": d.root.root_slug, "activity_ids": []}
    token = DECISION_SCOPE.set(scope)
    try:
        with registry.ambient_transaction() as conn:
            try:
                yield d
            except BaseException:
                conn.keep_on_error = True     # the action failed: no row, and its writes stand as they would have
                raise
            if not d.skip:
                record(conn, d, request_id=(scope["activity_ids"][0] if scope["activity_ids"] else ""))
    finally:
        DECISION_SCOPE.reset(token)


def last_decision_id(registry, kind: str, entity_type: str, entity_slug: str) -> str:
    """The newest decision of ``kind`` on this resource, '' when none: what a change or reversal is the outcome of."""
    with registry._conn() as conn:
        r = conn.execute("SELECT id FROM decisions WHERE kind = ? AND entity_type = ? AND entity_slug = ? "
                         "ORDER BY ts DESC LIMIT 1", (kind, entity_type, entity_slug)).fetchone()
    return (r["id"] if hasattr(r, "keys") else r[0]) if r else ""


def disposition_decision(registry, entity_type: str, entity_slug: str, chosen: str, previous: str, options,
                         *, stage: str = "", root_type: str = "", root_slug: str = "", reason: str = ""):
    """The decision block for a disposition: offered the options with the one in force; chose ``chosen``.
    ``set`` the first time, ``change`` after, ``clear`` back to undecided; the outcome of the last one."""
    previous = previous or ""
    action = "clear" if chosen in ("", "undecided") else ("change" if previous and previous != "undecided" else "set")
    return decision(registry, "disposition", action, entity_type=entity_type, entity_slug=entity_slug, stage=stage,
                    offer={"options": sorted(options), "in_force": previous or "undecided"},
                    choice={"disposition": chosen or "undecided"}, root_type=root_type, root_slug=root_slug, reason=reason,
                    outcome_of=last_decision_id(registry, "disposition", entity_type, entity_slug))


# ── route decoration ────────────────────────────────────────────────────────────────────────────────────────────────

def current_id() -> str:
    """Inside a ``decision`` block: the id its row will have, for the answer to name (a reason may be added to it)."""
    from resource_explorer.registry import DECISION_SCOPE

    return (DECISION_SCOPE.get() or {}).get("decision_id", "")


def recorded(kind: str, action: str):
    """Marks a route that records its decision inline (the scan test reads ``__decision__``)."""
    def deco(fn):
        fn.__decision__ = (kind, action)
        return fn
    return deco


def _call(spec, kwargs, *rest):
    if callable(spec):
        return spec(kwargs, *rest)
    return spec


def route(kind: str, action, *, entity_type="", entity_slug=lambda kw: kw.get("slug", ""), stage: str = "",
          offer=None, choice=None, root=None, atomic: bool = False, external: bool | None = None, before=None,
          reason=None):
    """Decorate a choice route so it records one decision when it succeeds.

    Each of ``action``, ``entity_type``, ``entity_slug``, ``offer`` and ``root`` is a value or ``f(kwargs)`` of the
    route's own arguments; ``choice`` is ``f(kwargs, result)``. ``offer`` left out is ``NOT_RECORDED``; ``choice`` left
    out is ``{"done": True}``; ``root`` (a ``(type, slug)``) left out is the screen's header.

    A **sync** route runs inside the decision scope: every registry write it makes on its thread, and the decision row,
    commit together, and a route that raises leaves no row. An **async** route is awaited first and its decision is
    written when it has succeeded, in its own transaction: an async route's writes cross awaits and worker threads,
    and holding one transaction open across those would hold its locks against the same request's own writes. Either
    way no row is written for a request that fails. ``atomic=True`` marks an async route that never awaits (its body
    runs in one step on the event loop): it runs inside the scope, as a sync route does.

    ``external``: the route writes outside RE (Egeria). It never runs inside the shared transaction: holding registry
    locks and invisible rows across Egeria round trips would show other readers stale state, and a decision row that
    failed after Egeria was written would roll back RE's own record of what Egeria now holds (a retry would publish
    twice). It is recorded after success, in its own transaction, as an async route is. Defaults to True for the
    ``EXTERNAL_KINDS`` and False otherwise. A decision lost after a successful action is never dropped silently
    (``decision_lost``).

    ``reason``: ``f(kwargs)``, what the person said for the choice.

    ``before``: ``f(kwargs)`` run before the action (e.g. the values an edit replaces); its answer is passed to
    ``choice`` as a third argument."""
    import functools
    import inspect

    def build(kwargs):
        from resource_explorer.registry import ProjectRegistry

        rt = _call(root, kwargs) if root is not None else None
        out = {"registry": ProjectRegistry(), "kind": kind, "action": _call(action, kwargs),
               "entity_type": _call(entity_type, kwargs) or "", "entity_slug": _call(entity_slug, kwargs) or "",
               "stage": stage, "offer": _call(offer, kwargs) if offer is not None else NOT_RECORDED,
               "reason": _call(reason, kwargs) if reason is not None else ""}
        if isinstance(rt, Root):
            out["root"] = rt
        else:
            out["root_type"], out["root_slug"] = (rt or ("", ""))
        return out

    is_external = (kind in EXTERNAL_KINDS) if external is None else external

    def finish(d: Decision, kwargs, result, pre):
        if choice is None:
            made = None
        elif callable(choice):
            made = choice(kwargs, result, pre) if before is not None else choice(kwargs, result)
        else:
            made = choice
        d.choice = made or {"done": True}

    def record_after(kw, result, pre):
        """Record a decision whose action has already committed (its own transaction); a failure is said loudly.
        The builders see the action's answer as ``kw["__result__"]`` (a create's new slug)."""
        kw = {**kw, "__result__": result}
        try:
            b = build(kw)
            with decision(b.pop("registry"), b.pop("kind"), b.pop("action"), **b) as d:
                finish(d, kw, result, pre)
        except Exception as exc:  # noqa: BLE001 -- the action is done; its record must not be lost silently
            try:
                et = _call(entity_type, kw) or ""
            except Exception:  # noqa: BLE001
                et = ""
            decision_lost(kind, kw, exc, entity_type=et)

    def deco(fn):
        sig = inspect.signature(fn)

        def named(args, kwargs):
            bound = sig.bind_partial(*args, **kwargs)
            return dict(bound.arguments)

        def prepare(args, kwargs):
            kw = named(args, kwargs)
            pre = before(kw) if before is not None else None
            kw["__before__"] = pre                   # the builders may read it (e.g. a root resolved before a delete)
            return kw, pre

        if inspect.iscoroutinefunction(fn) and atomic and not is_external:
            @functools.wraps(fn)
            async def wrapper(*args, **kwargs):
                kw, pre = prepare(args, kwargs)
                b = build(kw)
                with decision(b.pop("registry"), b.pop("kind"), b.pop("action"), **b) as d:
                    result = await fn(*args, **kwargs)
                    finish(d, kw, result, pre)
                return result
            mode = "shared"
        elif inspect.iscoroutinefunction(fn):
            @functools.wraps(fn)
            async def wrapper(*args, **kwargs):
                kw, pre = prepare(args, kwargs)
                result = await fn(*args, **kwargs)        # raises (here or on its worker thread): no row
                record_after(kw, result, pre)
                return result
            mode = "after"
        elif is_external:
            @functools.wraps(fn)
            def wrapper(*args, **kwargs):
                kw, pre = prepare(args, kwargs)
                result = fn(*args, **kwargs)              # raises: no row
                record_after(kw, result, pre)
                return result
            mode = "after"
        else:
            @functools.wraps(fn)
            def wrapper(*args, **kwargs):
                kw, pre = prepare(args, kwargs)
                b = build(kw)
                with decision(b.pop("registry"), b.pop("kind"), b.pop("action"), **b) as d:
                    result = fn(*args, **kwargs)
                    finish(d, kw, result, pre)
                return result
            mode = "shared"
        wrapper.__decision_mode__ = mode
        wrapper.__decision_external__ = is_external
        wrapper.__decision__ = (kind, action if isinstance(action, str) else "by-request")
        return wrapper
    return deco


def verdict_action(verdict: str) -> str:
    """A route's verdict word as a decision action: accepted/confirmed -> confirm, rejected/withdrawn -> reject,
    not-now -> not_now, blank/undecided/cleared -> clear, anything else -> set."""
    v = (verdict or "").strip().lower()
    if v.startswith(("accept", "confirm", "approve", "keep")):
        return "confirm"
    if v.startswith(("reject", "withdraw", "declin", "dismiss")):
        return "reject"
    if v in ("not_now", "not-now", "later", "defer", "deferred"):
        return "not_now"
    if v in ("", "undecided", "clear", "cleared", "none", "pending"):
        return "clear"
    return "set"


#: How much of a long text a choice keeps.
HEAD_CHARS = 200


def _short(value):
    """A value as a choice may hold it: text over 200 characters keeps its first 200 characters and says how much
    more there was, ``{"head": ..., "more": N, "length": total}`` (the project owner, 2026-12-14). Cut on a character
    boundary (a Python string slice counts characters, never bytes). The head fits under ``MAX_VALUE_CHARS``."""
    if isinstance(value, str) and len(value) > HEAD_CHARS:
        return {"head": value[:HEAD_CHARS], "more": len(value) - HEAD_CHARS, "length": len(value)}
    if isinstance(value, (list, tuple)):
        return [_short(v) for v in list(value)[:200]]
    if isinstance(value, dict):
        return {k: _short(v) for k, v in value.items()}
    return value


def changes(old: dict | None, new: dict, keys=None) -> dict:
    """What an edit changed: ``{field: {"old": ..., "new": ...}}`` for each field whose value differs (``keys`` limits
    which). A long text keeps its first 200 characters and says how much more there was (``_short``)."""
    old = old or {}
    out = {}
    for k in (keys if keys is not None else new.keys()):
        if k not in new or new[k] is None:
            continue
        if old.get(k) != new[k]:
            out[k] = {"old": _short(old.get(k)), "new": _short(new[k])}
    return out


def investigation_before(kw) -> dict:
    """An investigation as it stands before a define action, and its root (resolved now: a delete removes it)."""
    from resource_explorer.registry import ProjectRegistry

    slug = kw.get("slug") or ""
    try:
        reg = ProjectRegistry()
        return {"item": reg.get_investigation(slug, user_id=_caller_id()) or {},
                "root": resolve_root(reg, "investigation", slug)}
    except Exception:  # runs before the route's own checks; it must never be what fails the request
        logger.debug("decision trace: could not read investigation %s before the action", slug, exc_info=True)
        return {"item": {}, "root": Root()}


def work_list_before(kw) -> dict:
    """A work list as it stands before a define action, and its root (resolved now: a delete removes it)."""
    from resource_explorer.registry import ProjectRegistry
    from resource_explorer.work_lists import WorkLists

    slug = kw.get("slug") or ""
    try:
        reg = ProjectRegistry()
        return {"item": WorkLists(reg).get(slug) or {}, "root": resolve_root(reg, "work_list", slug)}
    except Exception:  # runs before the route's own checks; it must never be what fails the request
        logger.debug("decision trace: could not read work list %s before the action", slug, exc_info=True)
        return {"item": {}, "root": Root()}


def before_root(kw):
    """The root a ``*_before`` hook resolved before the action."""
    return (kw.get("__before__") or {}).get("root") or Root()


def result_slug(kw) -> str:
    """The slug a create answered."""
    r = kw.get("__result__")
    return (r.get("slug") if isinstance(r, dict) else getattr(r, "slug", "")) or ""


def depth_offer_action(outcome: str) -> str:
    """A depth offer's outcome as an action: accepted -> confirm, chose (an edited set) -> edit_confirm,
    declined -> not_now; anything else -> reject."""
    return {"accepted": "confirm", "chose": "edit_confirm", "declined": "not_now"}.get(outcome or "", "reject")


def working_set_offer() -> dict:
    """An investigation's disposition choices, as offered."""
    from resource_explorer.registry import ProjectRegistry

    return {"options": sorted(ProjectRegistry.WORKING_SET_DISPOSITIONS)}


def decision_lost(kind: str, kwargs: dict, exc: Exception, *, entity_type: str = "") -> None:
    """An async route's action succeeded and its decision row could not be written. The action stands (the request
    answers its result), and the loss is said loudly: an ERROR log line and an error row in the Activity log, which
    is where a person looks. Neither carries the offer or choice, only what was lost and why."""
    where = f"{kind} on {kwargs.get('slug') or kwargs.get('entity_slug') or kwargs.get('run_id') or '-'}"
    logger.error("decision trace: the action succeeded but its decision was NOT recorded (%s): %s: %s",
                  where, type(exc).__name__, exc)
    try:
        from resource_explorer.registry import ActivityEntry, ProjectRegistry

        ProjectRegistry().write_activity(ActivityEntry(
            id=uuid.uuid4().hex, ts=datetime.now(UTC).isoformat(), operation="decision", intent="",
            entity_type=str(entity_type or kwargs.get("entity_type") or ""), entity_slug=str(kwargs.get("slug") or ""),
            status="error", summary=f"Decision not recorded: {where}",
            detail=f"{type(exc).__name__}: {str(exc)[:300]}"))
    except Exception:
        logger.exception("decision trace: could not write the activity row for a lost decision (%s)", where)


def body_of(kwargs, name: str = "body") -> dict:
    """A route's pydantic body as a plain dict ({} when absent)."""
    b = kwargs.get(name)
    if b is None:
        return {}
    return b.model_dump() if hasattr(b, "model_dump") else dict(b)


def refs(result, *keys) -> dict:
    """The named reference fields of a route's answer (counts, ids, names): never the whole answer."""
    if not isinstance(result, dict):
        return {}
    return {k: result[k] for k in keys if k in result and not isinstance(result[k], (dict, list))
            or (k in result and isinstance(result[k], list) and all(isinstance(x, (str, int)) for x in result[k])
                and len(result[k]) <= 200)}


# ── reading ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def visible_to(registry, row: dict, user_id: str) -> bool:
    """May ``user_id`` see this decision? Its actor always may. Otherwise the root decides: an investigation or work
    list the caller can see; a root that no longer exists answers by the row's stored visibility."""
    from resource_explorer.registry import SHARED_USER_ID

    if user_id == SHARED_USER_ID:
        return True                                    # the shared/service identity sees every investigation
    if row.get("actor") == user_id:
        return True
    rt, rs = row.get("root_type"), row.get("root_slug") or ""
    if rt == "investigation":
        if registry.get_investigation(rs, user_id=SHARED_USER_ID) is not None:
            return registry.get_investigation(rs, user_id=user_id) is not None
    elif rt == "work_list":
        from resource_explorer.work_lists import WorkLists

        wl = WorkLists(registry).get(rs)
        if wl is not None:
            inv = (wl.get("investigation") or "").strip()
            return not inv or registry.get_investigation(inv, user_id=user_id) is not None
    return row.get("visibility") != CREATOR_ONLY


def _row(r) -> dict:
    d = dict(r)
    for k in ("offer_json", "choice_json"):
        try:
            d[k[:-5]] = json.loads(d.pop(k) or "null")
        except ValueError:
            d[k[:-5]] = None
    if d.get("kind") == "disposition":
        # the caller may see this row (the readers filter first), so its reason is never withheld here
        d.update(disposition_reasons.said(d.get("reason_text") or "", d.get("schema_version")))
    return d


def _visibility_clause(registry, uid: str) -> tuple[str, list]:
    """``visible_to`` as SQL, so the database filters and pages (not Python over every row): the caller's own rows;
    rows whose root is an investigation or work list the caller can see; and rows whose root no longer exists (or is
    unfiled), by their stored visibility."""
    from resource_explorer.registry import SHARED_USER_ID
    from resource_explorer.work_lists import WorkLists

    vis_inv = [i["slug"] for i in registry.list_investigations(include_closed=True, user_id=uid)] or [""]
    all_inv = [i["slug"] for i in registry.list_investigations(include_closed=True, user_id=SHARED_USER_ID)] or [""]
    lists = WorkLists(registry)
    vis_wl = [w["slug"] for w in lists.list_all(user_id=uid)] or [""]
    all_wl = [w["slug"] for w in lists.list_all(user_id=SHARED_USER_ID)] or [""]

    def marks(xs):
        return ",".join("?" * len(xs))

    sql = (f"(actor = ? OR (root_type = 'investigation' AND root_slug IN ({marks(vis_inv)}))"
           f" OR (root_type = 'work_list' AND root_slug IN ({marks(vis_wl)}))"
           f" OR (visibility <> '{CREATOR_ONLY}' AND ("
           f"(root_type = 'investigation' AND root_slug NOT IN ({marks(all_inv)}))"
           f" OR (root_type = 'work_list' AND root_slug NOT IN ({marks(all_wl)}))"
           f" OR root_type NOT IN ('investigation', 'work_list'))))")
    return sql, [uid, *vis_inv, *vis_wl, *all_inv, *all_wl]


def list_decisions(registry, *, root_type: str = "", root_slug: str = "", entity_type: str = "", entity_slug: str = "",
                   actor: str = "", since: str = "", limit: int = 100, offset: int = 0,
                   user_id: str | None = None) -> list[dict]:
    """Decisions newest first, filtered, restricted to the rows the caller may see (``visible_to``, in SQL), paged by
    the database."""
    from resource_explorer.registry import SHARED_USER_ID

    where, params = [], []
    for col, val in (("root_type", root_type), ("root_slug", root_slug), ("entity_type", entity_type),
                     ("entity_slug", entity_slug), ("actor", actor)):
        if val:
            where.append(f"{col} = ?")
            params.append(val)
    if since:
        where.append("ts >= ?")
        params.append(since)
    from resource_explorer.registry import viewer_user_id

    uid = viewer_user_id() if user_id is None else user_id   # signed out is never the service
    if uid != SHARED_USER_ID:
        clause, more = _visibility_clause(registry, uid)
        where.append(clause)
        params.extend(more)
    sql = ("SELECT * FROM decisions" + (" WHERE " + " AND ".join(where) if where else "")
           + " ORDER BY ts DESC, id LIMIT ? OFFSET ?")
    params.extend([max(0, int(limit)), max(0, int(offset))])
    with registry._conn() as conn:
        return [_row(r) for r in conn.execute(sql, tuple(params)).fetchall()]
