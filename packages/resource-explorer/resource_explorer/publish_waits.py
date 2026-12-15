"""A publish that waits for a private investigation's owner: shown as a wait, and closed by a rule, never left open.

`private_publish.record_waiting` writes a `catalog` activity row with status `pending` ("waits for <owner> to
publish ...") when someone other than a private investigation's signed-in owner publishes one of its members, or when
the platform would anchor private findings to the resource (`PrivateAwaitsAnchorRule`). Nothing ever closed those
rows, and Start counted `pending` as a run in flight: a card with one polled every 10 seconds and kept its "Survey
again" disabled, for ever (27 such rows from 2026-10-14 held 14 cards on one host).

Now a wait is not a run (`start_summary.LIVE_STATUSES` has no `pending`), and every wait closes, by one of three
rows written to the activity log beside it (never a deletion; the wait row stays as written):

- **published**: the awaited publish happened, a successful `catalog` row for the same resource after the wait;
- **withdrawn**: the person it ran as, the owner, or an admin or curator withdrew it (the card's press);
- **expired**: it waited longer than `RE_PUBLISH_WAIT_DAYS` days (default 5, the project owner's 2026-12-14
  choice): "expired · not published".

A close row is `catalog`, carries `CLOSE_MARK · <wait id> · <how>` in `detail` (the link to the wait), and has a
status that is neither live nor failed. Closes are written when a card is read (`sweep`), so rows already older than
the limit expire on the first read after this ships, with no data fix.
"""
from __future__ import annotations

import logging
import os
from datetime import UTC, datetime, timedelta

log = logging.getLogger(__name__)

#: The setting: days a publish waits for its owner before it expires. Read on every sweep (no restart needed).
WAIT_DAYS_ENV = "RE_PUBLISH_WAIT_DAYS"
DEFAULT_WAIT_DAYS = 5

#: The first part of a wait row's `detail` (private_publish.record_waiting: "<wait_kind> · <owner> · <source> · ...").
WAIT_KINDS = ("awaits-owner", "awaits-anchor-rule")
#: The first part of a close row's `detail`: "wait-closed · <wait id> · published|withdrawn|expired".
CLOSE_MARK = "wait-closed"
#: The status each close is written with: none is live (start_summary.LIVE_STATUSES) or failed.
CLOSE_STATUS = {"published": "ok", "withdrawn": "cancelled", "expired": "cancelled"}
WAIT_STATUS = "pending"


def wait_days() -> int:
    """`RE_PUBLISH_WAIT_DAYS` when it is a whole number of at least 1, else 5 (said in the log)."""
    raw = (os.environ.get(WAIT_DAYS_ENV) or "").strip()
    if not raw:
        return DEFAULT_WAIT_DAYS
    try:
        days = int(raw)
    except ValueError:
        days = 0
    if days < 1:
        log.warning("%s=%r is not a whole number of days of at least 1; using %d", WAIT_DAYS_ENV, raw,
                    DEFAULT_WAIT_DAYS)
        return DEFAULT_WAIT_DAYS
    return days


def _when(ts) -> datetime | None:
    if not ts:
        return None
    try:
        t = datetime.fromisoformat(str(ts))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def _is_wait(row: dict) -> bool:
    return (row.get("operation") == "catalog" and (row.get("status") or "") == WAIT_STATUS
            and str(row.get("detail") or "").split(" · ", 1)[0] in WAIT_KINDS)


def _closed_ids(rows: list[dict]) -> dict[str, str]:
    """{wait id: how} for every close row among `rows`."""
    out = {}
    for r in rows:
        parts = str(r.get("detail") or "").split(" · ")
        if len(parts) >= 3 and parts[0] == CLOSE_MARK:
            out[parts[1]] = parts[2]
    return out


def _rows(registry, entity_type: str, slug: str) -> list[dict]:
    return registry.list_activity(entity_type=entity_type, entity_slug=slug, operation="catalog", limit=500)


def describe(row: dict) -> dict:
    """A wait row as the card shows it: {id, owner, since, asked_by, kind}."""
    parts = str(row.get("detail") or "").split(" · ")
    summary = str(row.get("summary") or "")
    asked_by = ""
    if "(this ran as " in summary:
        asked_by = summary.split("(this ran as ", 1)[1].split(")", 1)[0]
        asked_by = "" if asked_by == "nobody signed in" else asked_by
    return {"id": row.get("id") or "", "kind": parts[0], "owner": parts[1] if len(parts) > 1 else "",
            "since": row.get("ts") or "", "asked_by": asked_by}


def open_waits(registry, entity_type: str, slug: str) -> list[dict]:
    """The resource's waits that no close row closes, newest first, each `describe`d."""
    rows = _rows(registry, entity_type, slug)
    closed = _closed_ids(rows)
    return [describe(r) for r in rows if _is_wait(r) and r.get("id") not in closed]


def _close(registry, entity_type: str, slug: str, wait: dict, how: str, words: str, *, name: str = "") -> str:
    from resource_explorer.activity_logger import log_catalog

    return log_catalog(registry, entity_type=entity_type, entity_slug=slug, entity_name=name or slug,
                       entity_location="", status=CLOSE_STATUS[how], summary=words,
                       detail=f"{CLOSE_MARK} · {wait['id']} · {how}")


def sweep(registry, entity_type: str, slug: str, *, now: datetime | None = None) -> list[dict]:
    """Close what is due, then return the waits still open. A wait closes as `published` when a successful publish of
    the resource came after it, else as `expired` once older than `wait_days()`. A read that fails raises (the card
    says it could not be read); a close that fails is logged and its wait stays open."""
    now = now or datetime.now(UTC)
    rows = _rows(registry, entity_type, slug)
    closed = _closed_ids(rows)
    published_at = [t for t in (_when(r.get("ts")) for r in rows
                                if (r.get("status") or "") == "ok" and not str(r.get("detail") or "").startswith(CLOSE_MARK))
                    if t]
    limit = timedelta(days=wait_days())
    still = []
    for r in rows:
        if not _is_wait(r) or r.get("id") in closed:
            continue
        w = describe(r)
        since = _when(w["since"])
        try:
            if since and any(t > since for t in published_at):
                _close(registry, entity_type, slug, w, "published", f"published · the wait for {w['owner']} closed")
                continue
            if since and now - since > limit:
                _close(registry, entity_type, slug, w, "expired",
                       f"expired · not published · waited {limit.days} days for {w['owner']}")
                continue
        except Exception as exc:
            # The wait stays open and SAYS it could not be closed (the card adds the words); the next read tries again.
            log.warning("%s %s: could not close the wait %s", entity_type, slug, w["id"], exc_info=True)
            w["close_failed"] = f"{type(exc).__name__}: {str(exc)[:120]}"
        still.append(w)
    return still


class NotYours(PermissionError):
    """The caller may not withdraw this wait."""


def may_withdraw(wait: dict, identity) -> bool:
    """The person it ran as, the owner it waits for, or an admin or curator."""
    from resource_explorer.workflows.curate import CURATOR_ROLES

    if identity is None or getattr(identity, "auth_source", "") == "anonymous":
        return False
    who = (getattr(identity, "user_id", "") or "").strip()
    if not who:
        return False
    if (getattr(identity, "role", "") or "").lower() in CURATOR_ROLES:
        return True
    return who in {wait.get("asked_by") or "", wait.get("owner") or ""} - {""}


def withdraw(registry, entity_type: str, slug: str, wait_id: str, identity) -> str:
    """Close one open wait as withdrawn, as `identity`. Raises LookupError when it is not open, NotYours when the
    caller may not. Returns the close row's id."""
    wait = next((w for w in open_waits(registry, entity_type, slug) if w["id"] == wait_id), None)
    if not wait:
        raise LookupError(f"no open publish wait {wait_id!r} on {entity_type} {slug!r}")
    if not may_withdraw(wait, identity):
        from resource_explorer.egeria_roles import with_your_role

        raise NotYours(with_your_role("Only the person it ran as, the investigation's owner, or a member of "
                                      "ResourceExplorerCurators or ResourceExplorerAdmins can withdraw this wait.",
                                      identity))
    who = getattr(identity, "user_id", "")
    return _close(registry, entity_type, slug, wait, "withdrawn", f"withdrawn by {who} · not published")
