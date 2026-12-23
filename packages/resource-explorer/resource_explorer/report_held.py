"""Does Egeria still hold a survey report that Resource Explorer once read back?

A stored GUID says only that the report was there when it was read. Egeria's metadata can be replaced since, with or without
a recorded reset. Three answers, and a failed read is never either of the others:

- THERE: Egeria returned the report just now;
- GONE: a reset is recorded after the report was read, or Egeria answered that it holds no such element;
- UNREAD: it could not be asked, or gave no usable answer.
"""
from __future__ import annotations

import logging
import threading
import time

log = logging.getLogger(__name__)

THERE, GONE, UNREAD = "there", "gone", "unread"
#: An answer is kept this long, per person and report: one page asks for the same report from several places.
KEEP_SECONDS = 30.0
_answers: dict[tuple[str, str], tuple[float, str]] = {}
_lock = threading.Lock()


def _ask(guid: str) -> bool:
    """One read of the element by GUID, as the person asking. Raises when Egeria gives no answer. Tests substitute it."""
    from resource_explorer import catalog_and_survey as cas
    from resource_explorer import native_survey_run as nsr

    with nsr.port_session(cas.PyegeriaRegistrationPort()) as port:
        return port.asset_exists(guid)


def forget() -> None:
    with _lock:
        _answers.clear()


def held(registry, entity_type: str, slug: str, guid: str, at: str) -> str:
    """THERE, GONE or UNREAD for the report `guid`, which was read back (or written) at `at`."""
    from resource_explorer.catalogue_commit import pre_reset_claim
    from resource_explorer.run_queue import requested_by

    if not guid:
        return UNREAD
    reset = registry.filesystem_reset_at(slug) if entity_type == "filesystem" else registry.get_egeria_reset_at(slug)
    if pre_reset_claim(reset, at):
        return GONE
    key = (requested_by() or "", guid)
    now = time.monotonic()
    with _lock:
        kept = _answers.get(key)
    if kept and now - kept[0] < KEEP_SECONDS:
        return kept[1]
    try:
        answer = THERE if _ask(guid) else GONE
    except Exception as exc:  # noqa: BLE001 -- said as "couldn't check", never as an absence
        log.info("%s: could not check whether Egeria holds report %s: %s", slug, guid, exc)
        answer = UNREAD
    with _lock:
        if len(_answers) > 500:
            _answers.clear()
        _answers[key] = (time.monotonic(), answer)
    return answer
