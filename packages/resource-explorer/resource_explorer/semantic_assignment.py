"""A confirmed glossary term on a column that Egeria lists, as a `SemanticAssignment`: the column at end 1, the term at end 2.

The same rules make the `DataValueAssignment` from a data file's column to its data class (`Kind`, `file_column_links`).

The column is any element with a GUID (a RelationalColumn, a TabularColumn). Reads and read-backs are
`data_value_assignment`'s, which a confirmed data class uses for the same job:

* the column's links to the term are read first, to the end of the list; a list that can't be read writes nothing;
* at most one write, then every property sent is read back and compared;
* **only a link Resource Explorer made is ever changed.** Its `source` starts with the kind's own. A link anyone else
  made is left as it is, whatever its status;
* a withdrawal sets DEPRECATED, never deletes.

No `confidence` is sent: a person decided, and there is no number to give."""
from __future__ import annotations

from dataclasses import dataclass

from resource_explorer.surveyors.database import data_value_assignment as dva
from resource_explorer.surveyors.database.data_value_assignment import (
    AssignmentFailed,
    CouldNotCheck,
)

RELATIONSHIP_TYPE = "SemanticAssignment"
STATUS, STATUS_ENUM_TYPE = "termAssignmentStatus", "TermAssignmentStatus"
VALIDATED, DEPRECATED = "VALIDATED", "DEPRECATED"
#: Every link RE makes names itself first in `source`.
SOURCE = "Resource Explorer glossary term suggestions"


@dataclass(frozen=True)
class Kind:
    """One type of link from a column (end 1) to what it was confirmed as (end 2)."""
    relationship: str
    status: str
    status_enum: str
    what: str
    #: Set again, with the status, when a person confirms a withdrawn link.
    said_again: tuple[str, ...]
    #: Every link RE makes names itself first in `source`.
    source: str
    #: pyegeria's method, and whether it takes the target before the column.
    create: str
    target_first: bool


TERM_LINK = Kind(RELATIONSHIP_TYPE, STATUS, STATUS_ENUM_TYPE, "glossary terms", ("steward", "source", "notes"), SOURCE,
                 "setup_semantic_assignment", target_first=True)

# What happened to one link
LINKED, KEPT, VALIDATED_AGAIN, OTHERS, OTHERS_DEPRECATED, WITHDRAWN, ALREADY_WITHDRAWN, NOTHING_TO_WITHDRAW = (
    "linked", "already linked by Resource Explorer", "validated again", "already linked by someone else",
    "deprecated by someone else", "withdrawn", "already withdrawn", "nothing to withdraw")


class NotReadBack(AssignmentFailed):
    """Egeria took the change, but what it holds now could not be read back or does not match: it may have landed."""


def link_properties(*, steward: str, source: str, notes: str) -> dict:
    return {"class": "SemanticAssignmentProperties", "typeName": RELATIONSHIP_TYPE, STATUS: VALIDATED, "steward": steward,
            "source": source, "notes": notes}


def _one_line(exc: Exception) -> str:
    return " ".join(str(exc).split())[:300]


def existing(expert, column_guid: str, term_guid: str, kind: Kind = TERM_LINK) -> list[dict]:
    """The column's links to this term or class, oldest first. Raises `CouldNotCheck` when they can't be read to the end."""
    from resource_explorer.egeria_link_once import Unreadable, existing_links

    try:
        found = existing_links(expert, kind.relationship, column_guid, 1, term_guid)
    except Unreadable as exc:
        raise CouldNotCheck(f"the column's links to {kind.what} could not be read: {exc}") from exc
    return sorted(found, key=lambda e: str((e.get("versions") or {}).get("createTime") or "~"))


def _read_back(expert, rel: str, kind: Kind, *, column_guid: str, term_guid: str, expected: dict[str, str]) -> dva.Assignment:
    got = dva.read_assignment(expert, rel)
    wrong = [f"{what} is {has or '(none)'}, not {want}" for what, has, want in (
        ("the type", got.type_name, kind.relationship), ("end 1", got.end1, column_guid), ("end 2", got.end2, term_guid)) if has != want]
    wrong += [f"{k} is {got.properties.get(k)!r}, sent {v!r}" for k, v in expected.items() if got.properties.get(k) != v]
    if wrong:
        raise AssignmentFailed("the read-back does not match what was sent: " + "; ".join(wrong))
    return got


def _set_status(expert, rel: str, kind: Kind, status: str, *, column_guid: str, term_guid: str, words: dict[str, str] | None = None) -> None:
    """Set the status, and with `words` also who confirmed it, which run and why. Every other property stays as it was."""
    before = _read_back(expert, rel, kind, column_guid=column_guid, term_guid=term_guid, expected={})
    words = words or {}
    body = {"class": "UpdatePropertiesRequestBody", "properties": {"class": "ElementProperties", "propertyValueMap": {
        kind.status: {"class": "EnumTypePropertyValue", "typeName": kind.status_enum, "symbolicName": status},
        **{k: {"class": "PrimitiveTypePropertyValue", "typeName": "string", "primitiveTypeCategory": "OM_PRIMITIVE_TYPE_STRING",
               "primitiveValue": v} for k, v in words.items()}}}}
    try:
        expert.update_related_elements_properties(rel, body)
    except Exception as exc:
        raise AssignmentFailed(f"Egeria refused the update: {_one_line(exc)}") from exc
    try:
        _read_back(expert, rel, kind, column_guid=column_guid, term_guid=term_guid, expected={**before.properties, **words, kind.status: status})
    except AssignmentFailed as exc:
        raise NotReadBack(str(exc)) from exc


def withdrawn_place(place: dict, outcome: str) -> dict:
    """The kept record of a link after a withdrawal. One found deprecated already was deprecated by a person, and is theirs to
    restore, unless an earlier withdrawal of ours was sent and could not be read back."""
    theirs = outcome == ALREADY_WITHDRAWN and not place.get("sent")
    return {**{k: v for k, v in place.items() if k != "sent"}, "withdrawn": True, **({"elsewhere": True} if theirs else {})}


def never_landed(place: dict, outcome: str) -> bool:
    """Whether a link that Egeria refused, or whose write failed, turns out never to have been made: there was nothing to withdraw."""
    return outcome == NOTHING_TO_WITHDRAW and not place.get("guid") and not place.get("sent")


def _guid(entry: dict) -> str:
    rel = str(entry.get("relationshipGUID") or "")
    if not rel:
        raise CouldNotCheck("an existing link carries no GUID")
    return rel


def _is_gone(expert, guid: str) -> bool:
    """Whether Egeria says there is no such element. A read that fails says nothing, so it is False."""
    from resource_explorer.egeria_absence import lookup_exception_is_absent

    try:
        return isinstance(expert.get_metadata_element_by_guid(guid), str)
    except Exception as exc:  # noqa: BLE001 -- only a real "not found" counts
        return lookup_exception_is_absent(exc)


def _split(found: list[dict], kind: Kind) -> tuple[list[tuple[dict, dict]], list[tuple[dict, dict]]]:
    """(the links RE made, the others), each with its properties."""
    rows = [(e, dva.properties_of(e)) for e in found]
    mine = [r for r in rows if r[1].get("source", "").startswith(kind.source)]
    return mine, [r for r in rows if r not in mine]


def link(classifier, expert, *, column_guid: str, term_guid: str, properties: dict, withdrawn_here: bool = False,
         kind: Kind = TERM_LINK) -> dict:
    """Make the column's link to the term, once: `{outcome, relationship_guid, mine}`. `classifier` is the pyegeria client that
    has the kind's `create`: a ClassificationExplorer for a term.

    `withdrawn_here`: Resource Explorer itself withdrew its link earlier, so a new confirmation may restore it. Otherwise a link
    of its own found deprecated was deprecated by a person in Egeria, and stays so."""
    mine, others = _split(existing(expert, column_guid, term_guid, kind), kind)
    live = [r for r in others if r[1].get(kind.status) not in (DEPRECATED, "OBSOLETE")]
    if live:
        return {"outcome": OTHERS, "relationship_guid": _guid(live[0][0]), "mine": False}
    if mine:
        rel = _guid(mine[0][0])
        if mine[0][1].get(kind.status) == VALIDATED:
            return {"outcome": KEPT, "relationship_guid": rel, "mine": True}
        status = mine[0][1].get(kind.status)
        if status == "OBSOLETE" or (status == DEPRECATED and not withdrawn_here):       # RE never sets OBSOLETE: a person did
            return {"outcome": OTHERS_DEPRECATED, "relationship_guid": rel, "mine": True}
        # Confirmed again, perhaps by someone else: the link names them, with the run and the reason they saw.
        _set_status(expert, rel, kind, VALIDATED, column_guid=column_guid, term_guid=term_guid,
                    words={k: str(properties[k]) for k in kind.said_again})
        return {"outcome": VALIDATED_AGAIN, "relationship_guid": rel, "mine": True}
    if others:
        return {"outcome": OTHERS_DEPRECATED, "relationship_guid": _guid(others[0][0]), "mine": False}
    try:
        ends = (term_guid, column_guid) if kind.target_first else (column_guid, term_guid)
        getattr(classifier, kind.create)(*ends, {"class": "NewRelationshipRequestBody", "properties": properties})
    except Exception as exc:
        raise AssignmentFailed(f"Egeria refused the link: {_one_line(exc)}") from exc
    # pyegeria's call for a term answers nothing, so the new link is found the way an earlier one is. From here on Egeria has
    # taken the link, so a read that fails is never "nothing was written": the caller keeps where the link would be.
    try:
        made, _ = _split(existing(expert, column_guid, term_guid, kind), kind)
        rel = _guid(made[0][0]) if made else ""
    except CouldNotCheck as exc:
        raise NotReadBack(f"the link was sent, but could not be read back: {exc}") from exc
    if not made:
        raise NotReadBack("the link was sent, but Egeria does not show it")
    try:
        _read_back(expert, rel, kind, column_guid=column_guid, term_guid=term_guid,
                   expected={k: str(v) for k, v in properties.items() if k not in ("class", "typeName")})
    except AssignmentFailed as exc:
        raise NotReadBack(str(exc)) from exc
    return {"outcome": LINKED, "relationship_guid": rel, "mine": True}


def withdraw(expert, *, column_guid: str, term_guid: str, kind: Kind = TERM_LINK) -> dict:
    """Set the link Resource Explorer made to DEPRECATED, and read it back. With none of its own, nothing is written."""
    try:
        found = existing(expert, column_guid, term_guid, kind)
    except CouldNotCheck:
        if not _is_gone(expert, column_guid):
            raise
        found = []                                       # the column's entry is gone, and its links with it
    mine, _ = _split(found, kind)
    if not mine:
        return {"outcome": NOTHING_TO_WITHDRAW, "relationship_guid": "", "mine": False}
    rel = _guid(mine[0][0])
    if mine[0][1].get(kind.status) in (DEPRECATED, "OBSOLETE"):
        return {"outcome": ALREADY_WITHDRAWN, "relationship_guid": rel, "mine": True}
    _set_status(expert, rel, kind, DEPRECATED, column_guid=column_guid, term_guid=term_guid)
    return {"outcome": WITHDRAWN, "relationship_guid": rel, "mine": True}
