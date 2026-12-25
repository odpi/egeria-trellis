"""`resource-explorer repair update-surveys`: bring the surveys in Egeria up to this version (the comparing and sending
are in `surveyors/survey_definition_update.py`). Kept out of the CLI module so it can be run and tested without one."""
from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Callable

log = logging.getLogger(__name__)

OK, MISSING_OR_FAILED = 0, 1


def _record(registry, status: str, summary: str, done: list[dict]) -> None:
    """One activity row for a run that wrote (rule 16). Its loss never hides what the run did."""
    from resource_explorer.registry import ActivityEntry

    try:
        registry.write_activity(ActivityEntry(
            id=str(uuid.uuid4()), ts=datetime.now(timezone.utc).isoformat(), operation="dr_egeria", intent="enrichment",
            entity_type="egeria", entity_slug="surveys", entity_name="Surveys in Egeria", entity_location="",
            status=status, summary=summary, detail=json.dumps({"surveys": done}), items=[]))
    except Exception:  # noqa: BLE001 - said in the log; the surveys are what they are
        log.warning("the survey update could not be written to the activity log", exc_info=True)


def update_surveys(*, check: bool, say: Callable[[str], None], reader=None, registry=None) -> int:
    """Compare every shipped survey with Egeria and, unless `check`, send what is missing. Returns the exit code."""
    from resource_explorer.egeria_clients import Daemon, DaemonReason, acting_as

    with acting_as(Daemon(DaemonReason.BOOTSTRAP)):
        return _update(check, say, reader, registry)


def _update(check: bool, say: Callable[[str], None], reader, registry) -> int:
    from resource_explorer.surveyors import survey_definition_update as update

    if reader is None:
        from resource_explorer.surveyors.survey_definition_reader import SurveyDefinitionReader

        reader = SurveyDefinitionReader()
    try:
        if not update.engine_present(reader):
            say("Egeria does not have Resource Explorer's survey engine yet, which every survey links to. Start Resource "
                "Explorer once so that it can create it, then run this again. Nothing was changed.")
            return MISSING_OR_FAILED
    except Exception as exc:  # noqa: BLE001 - nothing has been written
        say(f"Egeria could not be read: {exc}. Nothing was changed.")
        return MISSING_OR_FAILED

    failed, plans = 0, []
    for path in update.survey_documents():
        try:
            plan = update.plan_definition(reader, path)
        except Exception as exc:  # noqa: BLE001 - one survey that cannot be compared does not stop the others
            failed += 1
            say(f"{path.stem}: could not be compared: {exc}")
            continue
        say(f"{plan.display_name}: {plan.words()}")
        if not plan.nothing_to_do:
            plans.append((path, plan))
    if check or not plans:
        say(_check_words(len(plans), failed))
        return MISSING_OR_FAILED if plans or failed else OK

    try:
        new = update.missing_questions(reader, [p for _, p in plans])
        if new:
            say(f"Adding the shipped questions first: Egeria does not have {len(new)} that these surveys answer")
            update.add_questions()
    except Exception as exc:  # noqa: BLE001 - no survey has been written
        say(f"{exc}. No survey was changed.")
        return MISSING_OR_FAILED

    done: list[dict] = []
    for path, plan in plans:
        try:
            left = update.apply_plan(reader, path, plan)
            words = "updated" if left.nothing_to_do else f"still missing afterwards: {left.words()}"
            good = left.nothing_to_do
        except Exception as exc:  # noqa: BLE001 - said for this survey; the next is still tried
            words, good = f"not updated: {exc}", False
        failed += not good
        done.append({"survey": plan.survey, "words": words})
        say(f"{plan.display_name}: {words}")
    summary = f"{sum(d['words'] == 'updated' for d in done)} of {len(plans)} surveys updated in Egeria"
    if registry is None:
        from resource_explorer.registry import ProjectRegistry

        registry = ProjectRegistry()
    _record(registry, "error" if failed else "ok", summary, done)
    say(summary + ("" if not failed else f" · {failed} not done"))
    return MISSING_OR_FAILED if failed else OK


def _check_words(missing: int, failed: int) -> str:
    if not missing and not failed:
        return "Every survey in Egeria is up to date"
    bits = [f"{missing} survey{'' if missing == 1 else 's'} to update"] if missing else []
    if failed:
        bits.append(f"{failed} could not be compared")
    return " · ".join(bits)
