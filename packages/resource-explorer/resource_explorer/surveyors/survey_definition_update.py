"""Bring the surveys already in Egeria up to this version's documents, by sending only what is missing.

Resource Explorer creates its surveys in an Egeria that has none (`bootstrap.py`), and only checks that they are there
after that. An Egeria kept through an upgrade therefore keeps the older surveys: a step added since never runs, and a
new survey is never offered. Running a whole document again is not the answer, because Dr.Egeria's link commands add a
second link each time. So each command of a document is kept only when what it makes is not in Egeria, and the rest are
left out. A second run finds nothing to send.

`plan_definition` reads and decides; `apply_plan` sends, removes the step links the document no longer has
(`reconcile_step_links`), and reads everything again: the words it returns say what Egeria holds afterwards."""
from __future__ import annotations

import logging
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from resource_explorer.surveyors import survey_definition_docs as docs

log = logging.getLogger(__name__)

LINK_FIRST = "## Link First Process Step"
LINK_EXECUTOR = "## Link Action to Action Executor"
_KINDS = {docs.CREATE_STEP: "step", docs.CREATE_PROCESS: "survey", LINK_FIRST: "first step link", docs.LINK_NEXT: "step order link",
          LINK_EXECUTOR: "engine link", docs.LINK_SCOPE: "question link"}


class CannotUpdate(RuntimeError):
    """The survey could not be compared or safely updated. Its words are for the person running the command."""


@dataclass
class Plan:
    survey: str                                     # the survey's name, e.g. DatabaseAnalysisSurvey
    display_name: str
    blocks: list[tuple[str, str]] = field(default_factory=list)     # (kind, the command's text), in document order
    new_steps: list[str] = field(default_factory=list)              # display names
    questions: list[str] = field(default_factory=list)              # questions a missing link points at
    stale_links: int = 0                            # step links in Egeria the document does not have
    is_new: bool = False
    guid: str = ""

    @property
    def nothing_to_do(self) -> bool:
        return not self.blocks and not self.stale_links

    def words(self) -> str:
        if self.nothing_to_do:
            return "up to date"
        if self.is_new:
            return f"not in Egeria yet: {len(self.new_steps)} step{'' if len(self.new_steps) == 1 else 's'}"
        kinds = [k for k, _ in self.blocks]
        bits = [f"new step{'' if len(self.new_steps) == 1 else 's'}: {', '.join(self.new_steps)}"] if self.new_steps else []
        for kind in ("first step link", "step order link", "engine link", "question link"):
            if kinds.count(kind):
                bits.append(f"{kinds.count(kind)} {kind}{'' if kinds.count(kind) == 1 else 's'} to add")
        if self.stale_links:
            bits.append(f"{self.stale_links} old step link{'' if self.stale_links == 1 else 's'} to remove")
        return " · ".join(bits)


def split_commands(text: str) -> list[tuple[str, str]]:
    """[(heading line, the command's text)] for a document. A heading this module does not know is refused: leaving a
    command out without saying so would call a half-made survey up to date."""
    out = []
    for block in re.split(r"(?m)^___\s*$", text):
        at = re.search(r"(?m)^## .+$", block)
        if not at:
            continue
        heading = at.group(0).strip()
        if heading not in _KINDS:
            raise CannotUpdate(f"the document holds a command this update does not know: {heading[3:]}")
        out.append((heading, block[at.start():].strip()))
    return out


def _value(block: str, name: str) -> str:
    return docs._section_value(block.splitlines(), 0, f"### {name}")


def missing_commands(text: str, *, survey_present: bool, steps_present: set, first_step: str, edges: set,
                     executors: set, scopes: set) -> list[tuple[str, str]]:
    """Pure: the document's commands whose result is not in Egeria, as (kind, text). `edges` are (step, next step, guard),
    `executors` the steps already linked to Resource Explorer's engine, `scopes` the questions already linked."""
    out, seen = [], set()
    for heading, block in split_commands(text):
        if heading == docs.CREATE_STEP:
            have = _value(block, "Qualified Name") in steps_present
        elif heading == docs.CREATE_PROCESS:
            have = survey_present
        elif heading == LINK_FIRST:
            wanted = _value(block, "Governance Action Process Step")
            if first_step and first_step != wanted:
                raise CannotUpdate(f"it starts with another step in Egeria ({first_step.rsplit('::', 1)[-1]}), and "
                                   "this command does not change where a survey starts")
            have = bool(first_step)
        elif heading == docs.LINK_NEXT:
            have = (_value(block, "Governance Action Process Step"), _value(block, "Next Governance Action Process Step"),
                    _value(block, "Guard") or docs.UNCONDITIONAL_GUARD) in edges
        elif heading == LINK_EXECUTOR:
            have = _value(block, "Governance Action Type") in executors
        else:
            have = _value(block, "Scope Reference") in scopes
        if not have and block not in seen:
            seen.add(block)
            out.append((_KINDS[heading], block))
    return out


def plan_definition(reader, path: Path) -> Plan:
    """Compare one document with Egeria. Raises when a read cannot be made: not known is never "missing", because a
    link sent for one that is there would be a second link."""
    from resource_explorer import engine_host
    from resource_explorer.egeria_lookup import guid_by_qualified_name
    from resource_explorer.surveyors.survey_definition_reconciler import (
        diff_links,
        diff_scopes,
        executors_from_related,
        expected_edges_from_document,
        expected_scopes_from_document,
    )

    text = Path(path).read_text()
    doc = docs.parse_document(path)
    if not doc.process or not doc.steps:
        raise CannotUpdate("the document could not be read")
    reader.connect()
    expert = reader._connect_metadata_expert()
    found = reader.lookup_process(f"{docs._PROCESS_PREFIX}{doc.process}")
    if found.errors:
        raise CannotUpdate(f"Egeria could not say whether it has this survey ({found.errors[0]})")
    plan = Plan(survey=doc.process, display_name=doc.display_name or doc.process, guid=found.guid or "",
                is_new=not found.guid)

    present, executors = set(), set()
    for info in doc.step_info.values():
        guid = guid_by_qualified_name(expert, info["qualified_name"])
        if not guid:
            continue
        present.add(info["qualified_name"])
        related = executors_from_related(expert.get_all_related_elements(guid, graph_query_depth=1))
        if any(e.engine_qualified_name == engine_host.ENGINE_QUALIFIED_NAME for e in related):
            executors.add(info["qualified_name"])

    edges, first, scopes = set(), "", set()
    if found.guid:
        links, first = reader.step_links(found.guid)
        expected = expected_edges_from_document(doc.process, doc)
        plan.stale_links = len(diff_links(links, expected, doc.process).to_remove)
        edges = {((x.get("previousProcessStep") or {}).get("uniqueName"), (x.get("nextProcessStep") or {}).get("uniqueName"),
                  x.get("guard") or docs.UNCONDITIONAL_GUARD) for x in links}
        wanted = expected_scopes_from_document(text)
        scopes = wanted - set(diff_scopes(reader.get_live_scopes(found.guid), wanted).missing)

    plan.blocks = missing_commands(text, survey_present=bool(found.guid), steps_present=present, first_step=first,
                                   edges=edges, executors=executors, scopes=scopes)
    names = {i["qualified_name"]: i["display_name"].split(" — ")[-1] for i in doc.step_info.values()}
    plan.new_steps = [names.get(_value(b, "Qualified Name"), "") for k, b in plan.blocks if k == "step"]
    plan.questions = [_value(b, "Scope Reference") for k, b in plan.blocks if k == "question link"]
    return plan


def apply_plan(reader, path: Path, plan: Plan, *, run_document=None) -> Plan:
    """Send the plan's commands, remove the step links the document does not have, and compare again. Returns the plan
    that is left (nothing to do, when it worked). Raises CannotUpdate with Egeria's words when a command failed."""
    if run_document is None:
        from resource_explorer.bootstrap import _run_dr_egeria as run_document
    if plan.blocks:
        with tempfile.TemporaryDirectory(prefix="re-survey-update-") as tmp:
            part = Path(tmp) / Path(path).name
            part.write_text("\n\n___\n\n".join(b for _, b in plan.blocks) + "\n")
            ok, words = run_document(part)
        if not ok:
            raise CannotUpdate(f"Egeria did not take all of it: {words}. Run the command again: it sends only what is "
                               "still missing")
    guid = plan.guid or reader.lookup_process(f"{docs._PROCESS_PREFIX}{plan.survey}").guid
    if guid:
        doc = docs.parse_document(path)
        done = reader.reconcile_step_links(guid, plan.survey, doc.steps)
        if done.error:
            raise CannotUpdate(f"the old step links could not be removed: {done.error}")
    return plan_definition(reader, path)


def survey_documents() -> list[Path]:
    """Every survey document this version ships, in the order start-up creates them."""
    from resource_explorer.bootstrap import discover_batches

    return [b.path / f for b in discover_batches() if b.batch_id.startswith("survey-definitions") for f in b.files]


def missing_questions(reader, plans: list[Plan]) -> list[str]:
    """The questions the plans link to that Egeria does not have. A link to one would fail."""
    asked = list(dict.fromkeys(q for p in plans for q in p.questions))
    return [q for q in asked if not reader.resolve_question_guid(q)]


def add_questions() -> None:
    """Send the shipped questions. Unlike the surveys', their commands can be repeated."""
    from resource_explorer.bootstrap import discover_batches, heal_batch
    from resource_explorer.surveyors import survey_definition_reader as reader_module

    batch = next((b for b in discover_batches() if b.batch_id == "questions"), None)
    if batch is None:
        raise CannotUpdate("the shipped questions were not found")
    ok, words = heal_batch(batch)
    if not ok:
        raise CannotUpdate(f"the questions could not be added: {words}")
    reader_module._question_guid_cache.clear()


def engine_present(reader) -> bool:
    from resource_explorer import engine_host
    from resource_explorer.egeria_lookup import guid_by_qualified_name

    reader.connect()
    return bool(guid_by_qualified_name(reader._connect_metadata_expert(), engine_host.ENGINE_QUALIFIED_NAME))
