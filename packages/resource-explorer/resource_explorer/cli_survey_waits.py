"""A CLI database survey that waits for Egeria: its "pending" row is settled by a close row, never left open.

`resource-explorer survey database` on the hybrid surveyor's Egeria path (no local result) triggers Egeria's native
survey and exits; its activity row says `pending`. Nothing ever wrote a later row for it, so the activity log kept
"pending" with no outcome (the #1248 review: "nothing in Resource Explorer ever settles that row").

The pending row now carries what settles it, in `detail`:
`awaits-egeria-survey · <engine action guid> · <triggered at> · <database guid> · <message>` (`pending_detail`).

The server settles it (the CLI process has exited): `settle`, run by the scheduler's read-back loop, which makes no
Egeria call when nothing is open. Each pending row closes by ONE row written beside it (never an edit or a deletion; the
pending row stays as written), whose id is the pending row's id plus `CLOSE_SUFFIX`, written insert-once
(`registry.write_activity_once`), so two settles racing write one close and the first outcome stands:

- **finished**: the engine action reached a successful terminal status and the report it produced is identified: `ok`,
  with the report and its annotation count;
- **failed**: a terminal failure: `error`, with Egeria's own completion words;
- **not known**: still unresolved after `RE_CLI_SURVEY_WAIT_DAYS` days (default 2), or finished with a report that
  cannot be identified, or a row written before the engine action was recorded (no guid: it cannot be resolved, so it
  closes on the first settle): "outcome not known", status `cancelled`, which is neither live nor failed.

The engine action is read with the existing resolver's polling (`egeria_async_survey_result`, `egeria_delegated_step.
_poll_action_status`) with no wait: one read per open row per pass. Nothing here writes to Egeria.
"""
from __future__ import annotations

import logging
import os
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

log = logging.getLogger(__name__)

#: The setting: days a pending CLI survey waits for Egeria before it closes as "outcome not known". Read on every pass.
WAIT_DAYS_ENV = "RE_CLI_SURVEY_WAIT_DAYS"
#: A database survey engine action finishes in minutes; two days leave room for a platform that was down.
DEFAULT_WAIT_DAYS = 2

PENDING_MARK = "awaits-egeria-survey"
CLOSE_MARK = "survey-settled"
CLOSE_SUFFIX = ":settled"
#: The status each close is written with: none is live (start_summary.LIVE_STATUSES); only `failed` is a failure.
CLOSE_STATUS = {"finished": "ok", "failed": "error", "not_known": "cancelled"}
NOT_KNOWN = "outcome not known"
#: How a row is read: (state, words, report_guid). state is "running" | "finished" | "failed" | "not_known".
Poll = Callable[[dict], tuple[str, str, str]]


def wait_days() -> int:
    """`RE_CLI_SURVEY_WAIT_DAYS` when it is a whole number of at least 1, else 2 (said in the log)."""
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


def pending_detail(results: dict) -> str:
    """The pending row's `detail`: the mark, the engine action, the trigger time, the database's guid, the message."""
    return " · ".join((PENDING_MARK, str(results.get("engine_action_guid") or ""), str(results.get("triggered_at") or ""),
                       str(results.get("database_guid") or ""), str(results.get("message") or "")))


def describe(row: dict) -> dict:
    """A pending row as the settle reads it: {id, slug, name, since, guid, triggered_at, database_guid}. A row written
    before the mark existed has no guid."""
    parts = str(row.get("detail") or "").split(" · ")
    marked = parts[0] == PENDING_MARK

    def at(i: int) -> str:
        return parts[i] if marked and len(parts) > i else ""
    return {"id": str(row.get("id") or ""), "slug": row.get("entity_slug") or "", "name": row.get("entity_name") or "",
            "since": row.get("ts") or "", "guid": at(1), "triggered_at": at(2) or (row.get("ts") or ""),
            "database_guid": at(3)}


def _when(ts) -> datetime | None:
    if not ts:
        return None
    try:
        t = datetime.fromisoformat(str(ts))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def open_rows(registry) -> list[dict]:
    """The CLI database surveys still pending with no close row, newest first, each `describe`d."""
    rows = registry.list_activity(entity_type="database", operation="survey", status="pending", limit=500)
    if not rows:
        return []
    # Asked by id: a close older than any recent window still counts, so a closed row is never polled again.
    closes = registry.activity_ids_present([f"{r.get('id')}{CLOSE_SUFFIX}" for r in rows])
    return [describe(r) for r in rows if f"{r.get('id')}{CLOSE_SUFFIX}" not in closes]


def _close(registry, wait: dict, how: str, words: str) -> bool:
    """One close row for `wait`, keyed on its id. True when this call wrote it; False when another settle did."""
    from resource_explorer.activity_logger import _now
    from resource_explorer.registry import ActivityEntry

    return registry.write_activity_once(ActivityEntry(
        id=f"{wait['id']}{CLOSE_SUFFIX}", ts=_now(), operation="survey", intent="assessment", entity_type="database",
        entity_slug=wait["slug"], entity_name=wait["name"] or wait["slug"], entity_location="",
        status=CLOSE_STATUS[how], summary=words, detail=f"{CLOSE_MARK} · {wait['id']} · {how}"))


def egeria_poll(wait: dict) -> tuple[str, str, str]:
    """Read the engine action once, with the resolver's polling and no wait. Still active, or its state unreadable
    ("UNKNOWN"): ("running", ...).
    Successful and its report identified: ("finished", words, report guid). A failure: ("failed", Egeria's words, "").
    Successful but the report cannot be identified: ("not_known", the resolver's reason, "")."""
    from resource_explorer.surveyors.database.egeria_database_surveyor import EgeriaDatabaseSurveyor
    from resource_explorer.surveyors.egeria_async_survey_result import (
        EgeriaEngineActionTimeoutError,
        SurveyReportAttributionError,
        resolve_triggered_survey_report,
    )
    from resource_explorer.surveyors.egeria_delegated_step import (
        _SUCCESS_STATUSES,
        _get_clients,
        _poll_action_status,
    )

    _curation, metadata_expert = _get_clients()
    try:
        status, message = _poll_action_status(metadata_expert, wait["guid"], 0, 0)
    except EgeriaEngineActionTimeoutError:
        return "running", "", ""
    if status == "UNKNOWN":
        # No activityStatus could be read (pyegeria answered with no element, or not a dict): the outcome is not known
        # yet, so the row stays open and closes as not known only when it expires. Never a permanent failure.
        return "running", "Egeria's survey state could not be read", ""
    if status not in _SUCCESS_STATUSES:
        return "failed", f"Egeria's survey ended {status}" + (f": {message}" if message else ""), ""
    if not wait["database_guid"]:
        return "not_known", f"Egeria's survey ended {status}; the database's Egeria guid was not recorded", ""
    surveyor = EgeriaDatabaseSurveyor()
    triggered = _when(wait["triggered_at"]) or datetime.now(UTC)
    try:
        report = resolve_triggered_survey_report(surveyor.get_survey_reports_by_guid(wait["database_guid"]),
                                                 triggered_at=triggered)
    except SurveyReportAttributionError as exc:
        return "not_known", f"Egeria's survey ended {status}; its report could not be identified: {exc}", ""
    guid = str(report.get("guid") or "")
    n = len(surveyor.get_annotations_by_report_guid(guid) or [])
    return "finished", f"Egeria's survey finished · report {guid[:8]} · {n:,} annotation{'' if n == 1 else 's'}", guid


def settle(registry, *, now: datetime | None = None, poll: Poll | None = None) -> list[dict]:
    """Close what is due; return the rows still open. A row with no engine action closes as not known at once; one
    whose action finished or failed closes so; one still running past `wait_days()` closes as not known. A read that
    fails leaves the row open (logged) until it is past the limit, when it closes as not known."""
    now = now or datetime.now(UTC)
    poll = poll or egeria_poll
    limit = timedelta(days=wait_days())
    still = []
    for w in open_rows(registry):
        since = _when(w["since"])
        overdue = bool(since and now - since > limit)
        if not w["guid"]:
            _close(registry, w, "not_known", f"{NOT_KNOWN} · written before the engine action was recorded")
            continue
        try:
            state, words, _report = poll(w)
        except Exception as exc:  # Egeria not answering is a row still open, not a failed pass
            log.warning("database %s: could not read engine action %s for its pending survey", w["slug"], w["guid"],
                        exc_info=True)
            state, words = "running", f"{type(exc).__name__}: {str(exc)[:120]}"
        if state in ("finished", "failed", "not_known"):
            _close(registry, w, state, words if state != "not_known" else f"{NOT_KNOWN} · {words}")
            continue
        if overdue:
            _close(registry, w, "not_known", f"{NOT_KNOWN} · still unresolved after {limit.days} days")
            continue
        still.append(w)
    return still
