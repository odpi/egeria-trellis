"""Surveys Resource Explorer does not run, decided from the definition's own links before any step starts.

A link between two steps can carry a guard: the result the earlier step must end with. One link into a step is simple,
and Resource Explorer follows it, mandatory or not. When SEVERAL links lead into one step, Egeria starts that step as
soon as any one of them is satisfied, and waits for the mandatory ones; Resource Explorer's own runners (the local loop
and Prefect's) require every guard and do not read "mandatory". The same survey would then run different steps
depending on who ran it. So such a survey is refused whole: nothing runs, and nothing is recorded as measured or failed.

Links whose guard is "Any" and that are not mandatory carry no condition, so several of those into one step are fine.
Egeria's own runs of a definition never come here: Egeria reads the links itself.
"""
from __future__ import annotations

import logging

from resource_explorer.surveyors.survey_execution_plan import UNCONDITIONAL_GUARD

log = logging.getLogger(__name__)

#: How a person starts the same survey in Egeria: the label of the control beside Run.
_EGERIA_CAN = "Egeria can run it: use “coordinated by Egeria” beside its Run."


def _joins(survey_def) -> list[tuple[str, list[str]]]:
    """(step name, the words for each link into it) for every step this survey cannot be run past here."""
    steps = {s.guid: s for s in survey_def.steps}

    def name(guid: str) -> str:
        step = steps.get(guid)
        return (step.display_name or step.qualified_name) if step else "a step outside this survey"

    into: dict[str, list[tuple[str, str, bool]]] = {}
    for link in getattr(survey_def, "links", None) or []:
        row = (link.previous_guid, link.guard or UNCONDITIONAL_GUARD, bool(link.mandatory_guard))
        rows = into.setdefault(link.next_guid, [])
        if row not in rows:                       # the same link read twice is one link
            rows.append(row)
    out = []
    for step in survey_def.steps:
        rows = into.get(step.guid, [])
        if len(rows) > 1 and any(guard != UNCONDITIONAL_GUARD or mandatory for _, guard, mandatory in rows):
            out.append((name(step.guid), [
                f"after “{name(prev)}”, guard “{guard}”{', mandatory' if mandatory else ''}"
                for prev, guard, mandatory in rows]))
    return out


def refusal_words(survey_def) -> str:
    """Why Resource Explorer does not run this survey, naming the step and its guards; "" when it does."""
    joins = _joins(survey_def)
    if not joins:
        return ""
    where = "; ".join(f"step “{step}” ({'; '.join(links)})" for step, links in joins)
    return ("Not run: several links with guards lead into one step, and Resource Explorer can't follow that. "
            f"It is {where}. No step was started.")


def egeria_offer(registry, entity_type: str, slug: str, process_qn: str) -> str:
    """The sentence offering Egeria's own run, only where the page offers it now; else ""."""
    from resource_explorer.native_survey_run import coordinate_control

    try:
        control = coordinate_control(registry, entity_type, slug, process_qn)
    except Exception as exc:  # noqa: BLE001 - the refusal stands without the offer
        log.warning("whether Egeria can run %s was not checked: %s", process_qn, type(exc).__name__)
        return ""
    return _EGERIA_CAN if control and control.get("available") else ""
