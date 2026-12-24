"""A steward-confirmed data-class match on a database column, as a `DataValueAssignment` in Egeria (DVA).

**C9** (CONVENTIONS-EGERIA-MODELLING addendum): a discovered data-class match is a `DataClassAnnotation` in the
SurveyReport; a steward-confirmed match on an element that has a schema attribute is a `DataValueAssignment` (end 1 the
element, here the column's `RelationalColumn`; end 2 the `DataClass`), VALIDATED, with steward, method, confidence and
source. A retraction is DEPRECATED, never a delete.

Only `EgeriaDatabaseSurveyor.publish_confirmed_data_classes` (the Send press) calls this module; a confirm or a reject
never does. Every call here is pyegeria 6.3.2's:

* create: `DataDesigner.link_data_value_assignment(element_guid, spec_guid, body)`, the bean body below. Egeria
  6.4-SNAPSHOT's strict mode refuses an undeclared key on this path (OPEN-METADATA-400-028), so `LINK_KEYS` is exactly
  the declared fields this module sends;
* update (the Architect's U1): `MetadataExpert.update_related_elements_properties(relationship_guid, body)` with an
  `ElementProperties` holding `assignmentStatus` only, as an `EnumTypePropertyValue` (STOP-1 addendum 1). This path is
  NOT strict (`ignoreUnknown`), and this body leaves `mergeUpdate` unset (Egeria's default, true, merges), so
* the read-back after EVERY create and update is the guard: `MetadataExpert.get_relationship_by_guid` must show the
  type, both ends and every property, equal. A mismatch is a FAILURE: no retry, no detach and re-link.
* the existing assignments: `egeria_link_once.existing_links` (the column at end 1), paged to the end; a list that
  cannot be read to the end writes nothing.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

log = logging.getLogger(__name__)

RELATIONSHIP_TYPE = "DataValueAssignment"
STATUS_ENUM_TYPE = "DataValueAssignmentStatus"
VALIDATED, DEPRECATED = "VALIDATED", "DEPRECATED"
METHOD = "Resource Explorer data-class match, confirmed by a steward"
#: column_matching.VALUE_MATCH_THRESHOLD (0.95) as Egeria's integer threshold; sent only for a value-tested match.
THRESHOLD = 95
#: The evidence kinds whose verdict rested on the threshold (column_matching: `evidence`).
THRESHOLD_EVIDENCE = ("value_pattern",)
#: Every key the link body's properties may carry: DataValueAssignmentProperties' own declared fields that this module
#: sends, plus the discriminator and typeName (odpi/egeria 35dd4169). stewardTypeName / stewardPropertyName are
#: declared but never sent: RE knows no Egeria type for its user.
LINK_KEYS = frozenset({"class", "typeName", "assignmentStatus", "confidence", "threshold", "method", "steward",
                       "source"})
#: The properties the read-back compares (everything sent except the discriminator and typeName).
COMPARED = ("assignmentStatus", "confidence", "threshold", "method", "steward", "source")

# Outcomes for one key
ASSIGNED, ALREADY, UPDATED, DEPRECATED_NOW, ALREADY_DEPRECATED, NOTHING_TO_DEPRECATE = (
    "assigned", "already assigned", "updated to validated", "deprecated", "already deprecated", "nothing to deprecate")
#: Left as Egeria has it: a link a person deprecated there (on a confirm), or one somebody else made (on a reject).
LEFT_DEPRECATED, OTHERS_LINK = "left deprecated", "made by someone else"
#: On a reject: a link somebody else made, that only our confirm had made valid, is back to the status it had.
PUT_BACK = "put back"
#: The statuses that take a link out of use. Resource Explorer only ever sets DEPRECATED.
OUT_OF_USE = (DEPRECATED, "OBSOLETE")
#: How the `source` of every link Resource Explorer makes on a database column begins.
SOURCE_PREFIX = "SurveyReport::PostgreSQL::"


class AssignmentFailed(RuntimeError):
    """The write or its read-back did not show what was sent. Reported as a failure, never retried. `was`: what `assign`
    would have returned as `was`, since the write may have landed."""
    was: dict | None = None


class CouldNotCheck(RuntimeError):
    """A read Egeria could not answer: nothing was written."""


@dataclass(frozen=True)
class Assignment:
    """A DataValueAssignment as read back: its type, its two ends and its properties (values as strings)."""
    relationship_guid: str
    type_name: str
    end1: str
    end2: str
    properties: dict


# ── bodies ──────────────────────────────────────────────────────────────────────────────────────────────────────

def link_properties(*, confidence: int, evidence: str, steward: str, source: str) -> dict:
    """The `DataValueAssignmentProperties` a Send creates (C9)."""
    props = {"class": "DataValueAssignmentProperties", "typeName": RELATIONSHIP_TYPE,
             "assignmentStatus": VALIDATED, "confidence": int(confidence), "method": METHOD,
             "steward": steward, "source": source}
    if evidence in THRESHOLD_EVIDENCE:
        props["threshold"] = THRESHOLD
    extra = set(props) - LINK_KEYS
    if extra:                                    # a programming error: never sent
        raise AssignmentFailed(f"undeclared keys in the link body: {sorted(extra)}")
    return props


def link_body(properties: dict) -> dict:
    return {"class": "NewRelationshipRequestBody", "properties": properties}


def status_update_body(status: str) -> dict:
    """U1 (STOP-1 addendum 1): `assignmentStatus` only, as Egeria's typed enum value. pyegeria 6.3.7 sends
    neither `replaceProperties` nor, as it is unset here, `mergeUpdate`; Egeria's default merge keeps the
    other properties."""
    return {"class": "UpdatePropertiesRequestBody",
            "properties": {"class": "ElementProperties",
                           "propertyValueMap": {"assignmentStatus": {"class": "EnumTypePropertyValue",
                                                                     "typeName": STATUS_ENUM_TYPE,
                                                                     "symbolicName": status}}}}


def expected_strings(properties: dict) -> dict[str, str]:
    """The compared properties of a body, as the strings a read-back is compared with."""
    return {k: str(properties[k]) for k in COMPARED if k in properties}


# ── reading ─────────────────────────────────────────────────────────────────────────────────────────────────────

def _end_guid(end) -> str:
    if isinstance(end, str):
        return end
    if not isinstance(end, dict):
        return ""
    return str(end.get("guid") or end.get("elementGUID") or (end.get("elementHeader") or {}).get("guid") or "")


def _value(pv) -> str | None:
    """One property's value as a string: a typed PropertyValue (primitive or enum) or a plain value."""
    if isinstance(pv, dict):
        for k in ("primitiveValue", "symbolicName"):
            if pv.get(k) is not None:
                return str(pv[k])
        return None
    return None if pv is None else str(pv)


def properties_of(entry: dict) -> dict[str, str]:
    """A relationship's properties as strings, from whichever form the answer carries: the typed
    `relationshipProperties.propertyValueMap`, its `propertiesAsStrings`, or a bean `properties`."""
    out: dict[str, str] = {}
    rp = entry.get("relationshipProperties")
    if isinstance(rp, dict):
        for k, v in (rp.get("propertiesAsStrings") or {}).items():
            if v is not None:
                out[k] = str(v)
        for k, pv in (rp.get("propertyValueMap") or {}).items():
            v = _value(pv)
            if v is not None:
                out[k] = v
    bean = entry.get("properties")
    if isinstance(bean, dict):
        for k, v in bean.items():
            if k in ("class", "typeName") or isinstance(v, (dict, list)) or v is None:
                continue
            out.setdefault(k, str(v))
    return out


def parse_relationship(answer, relationship_guid: str) -> Assignment:
    """`get_relationship_by_guid`'s answer -> `Assignment`. An answer that is not a relationship raises
    `AssignmentFailed`: a read-back that cannot be read is not a success."""
    if not isinstance(answer, dict):
        raise AssignmentFailed(f"the read-back of {relationship_guid} found no relationship ({str(answer)[:80]})")
    t = answer.get("type") or (answer.get("relationshipHeader") or {}).get("type") or {}
    type_name = str(t.get("typeName") or "") if isinstance(t, dict) else ""
    end1 = _end_guid(answer.get("elementGUIDAtEnd1") or answer.get("end1") or answer.get("elementAtEnd1"))
    end2 = _end_guid(answer.get("elementGUIDAtEnd2") or answer.get("end2") or answer.get("elementAtEnd2"))
    guid = str(answer.get("relationshipGUID") or (answer.get("relationshipHeader") or {}).get("guid") or relationship_guid)
    return Assignment(guid, type_name, end1, end2, properties_of(answer))


def read_assignment(expert, relationship_guid: str) -> Assignment:
    try:
        answer = expert.get_relationship_by_guid(relationship_guid)
    except Exception as exc:
        raise AssignmentFailed(f"the read-back of {relationship_guid} failed: {' '.join(str(exc).split())[:200]}") from exc
    return parse_relationship(answer, relationship_guid)


def check_read_back(got: Assignment, *, column_guid: str, class_guid: str, expected: dict[str, str]) -> None:
    """Raise `AssignmentFailed` unless `got` is a DataValueAssignment from the column to the class holding every
    expected property, equal. A property Egeria dropped or changed is named."""
    wrong = []
    if got.type_name != RELATIONSHIP_TYPE:
        wrong.append(f"type {got.type_name or '(none)'}, not {RELATIONSHIP_TYPE}")
    if got.end1 != column_guid:
        wrong.append(f"end 1 is {got.end1 or '(none)'}, not the column {column_guid}")
    if got.end2 != class_guid:
        wrong.append(f"end 2 is {got.end2 or '(none)'}, not the class {class_guid}")
    for k, v in expected.items():
        if k not in got.properties:
            wrong.append(f"{k} is missing")
        elif got.properties[k] != v:
            wrong.append(f"{k} is {got.properties[k]!r}, sent {v!r}")
    if wrong:
        raise AssignmentFailed("the read-back does not match what was sent: " + "; ".join(wrong))


def existing(expert, column_guid: str, class_guid: str) -> list[dict]:
    """The column's DataValueAssignments to this class (the column at end 1), read to the end of the list, oldest
    first. Raises `CouldNotCheck` when the list cannot be read to the end."""
    from resource_explorer.egeria_link_once import Unreadable, existing_links

    try:
        found = existing_links(expert, RELATIONSHIP_TYPE, column_guid, 1, class_guid)
    except Unreadable as exc:
        raise CouldNotCheck(f"the column's existing assignments could not be read: {exc}") from exc
    return sorted(found, key=lambda e: str((e.get("versions") or {}).get("createTime") or "~"))


def _status(entry: dict) -> str:
    return properties_of(entry).get("assignmentStatus", "")


def _is_ours(entry: dict) -> bool:
    """Whether Resource Explorer made this link: its method or its source says so."""
    props = properties_of(entry)
    return props.get("method") == METHOD or props.get("source", "").startswith(SOURCE_PREFIX)


def _rel_of(entry: dict) -> str:
    rel = str(entry.get("relationshipGUID") or "")
    if not rel:
        raise CouldNotCheck("an existing assignment carries no relationship GUID")
    return rel


# ── writing ─────────────────────────────────────────────────────────────────────────────────────────────────────

def _update_status(expert, rel_guid: str, *, column_guid: str, class_guid: str, status: str) -> Assignment:
    """U1: read every property, set `assignmentStatus` only, read back: every other property unchanged."""
    before = read_assignment(expert, rel_guid)
    check_read_back(before, column_guid=column_guid, class_guid=class_guid, expected={})
    try:
        expert.update_related_elements_properties(rel_guid, status_update_body(status))
    except Exception as exc:
        raise AssignmentFailed(f"Egeria refused the update: {' '.join(str(exc).split())[:300]}") from exc
    after = read_assignment(expert, rel_guid)
    check_read_back(after, column_guid=column_guid, class_guid=class_guid,
                    expected={**before.properties, "assignmentStatus": status})
    return after


def _just_made(expert, column_guid: str, class_guid: str) -> str:
    """The new link's GUID, found the way an earlier one is: Egeria's attach call answers without one (seen live)."""
    try:
        made = existing(expert, column_guid, class_guid)
    except CouldNotCheck as exc:
        raise AssignmentFailed(f"the link was sent, but could not be read back: {exc}") from exc
    if not made:
        raise AssignmentFailed("the link was sent, but Egeria does not show it")
    return _rel_of(made[0])


def assign(designer, expert, *, column_guid: str, class_guid: str, properties: dict, withdrawn_here: str = "") -> dict:
    """Make the column's assignment to the class VALIDATED, once. `{outcome, relationship_guid, existing, ours, was}`.

    None exists: one create, read back against every property sent. One is VALIDATED: nothing written. One is DISCOVERED,
    PROPOSED or IMPORTED: U1 to VALIDATED, read back. All are out of use (`OUT_OF_USE`): left alone, unless one is
    DEPRECATED and is `withdrawn_here`, the link Resource Explorer's own record says it withdrew itself. Of several, the
    oldest that fits is the one acted on, and the count is reported. `was`: for a link somebody else made that this made
    valid, `{link, status}` with the status it had, for a later `deprecate` to put back."""
    found = existing(expert, column_guid, class_guid)
    if not found:
        try:
            rel = designer.link_data_value_assignment(column_guid, class_guid, link_body(properties))
        except Exception as exc:
            raise AssignmentFailed(f"Egeria refused the assignment: {' '.join(str(exc).split())[:300]}") from exc
        rel = str(rel or "") or _just_made(expert, column_guid, class_guid)
        got = read_assignment(expert, rel)
        check_read_back(got, column_guid=column_guid, class_guid=class_guid, expected=expected_strings(properties))
        return {"outcome": ASSIGNED, "relationship_guid": rel, "existing": 0, "ours": True}

    def done(outcome: str, entry: dict) -> dict:
        return {"outcome": outcome, "relationship_guid": _rel_of(entry), "existing": len(found), "ours": _is_ours(entry)}

    if valid := [e for e in found if _status(e) == VALIDATED]:
        return done(ALREADY, valid[0])
    usable = [e for e in found if _status(e) not in OUT_OF_USE] or [
        e for e in found if _status(e) == DEPRECATED and withdrawn_here and _rel_of(e) == withdrawn_here]
    if not usable:
        return done(LEFT_DEPRECATED, found[0])
    one = usable[0]
    was = {"link": _rel_of(one), "status": _status(one)} if not _is_ours(one) and _status(one) else None
    try:
        _update_status(expert, _rel_of(one), column_guid=column_guid, class_guid=class_guid, status=VALIDATED)
    except AssignmentFailed as exc:
        exc.was = was
        raise
    return {**done(UPDATED, one), **({"was": was} if was else {})}


def deprecate(expert, *, column_guid: str, class_guid: str, was: dict | None = None) -> dict:
    """Set the assignment Resource Explorer made DEPRECATED (U1, read back). One somebody else made goes back to the status
    it had when `assign` made it valid (`was`), if it is still valid. None exists, or somebody else made the one in use:
    nothing written."""
    found = existing(expert, column_guid, class_guid)
    if was and any(_rel_of(e) == was["link"] and _status(e) == VALIDATED and not _is_ours(e) for e in found):
        _update_status(expert, was["link"], column_guid=column_guid, class_guid=class_guid, status=was["status"])
        return {"outcome": PUT_BACK, "relationship_guid": was["link"], "existing": len(found)}
    if not found:
        return {"outcome": NOTHING_TO_DEPRECATE, "relationship_guid": "", "existing": 0}
    in_use = [e for e in found if _status(e) not in OUT_OF_USE]
    if not in_use:
        return {"outcome": ALREADY_DEPRECATED, "relationship_guid": _rel_of(found[0]), "existing": len(found)}
    ours = [e for e in in_use if _is_ours(e)]
    if not ours:
        return {"outcome": OTHERS_LINK, "relationship_guid": _rel_of(in_use[0]), "existing": len(found)}
    rel = _rel_of(ours[0])
    _update_status(expert, rel, column_guid=column_guid, class_guid=class_guid, status=DEPRECATED)
    return {"outcome": DEPRECATED_NOW, "relationship_guid": rel, "existing": len(found)}


# ── the class ───────────────────────────────────────────────────────────────────────────────────────────────────

def class_state(expert, class_guid: str, type_name: str = "DataClass", what: str = "data class") -> tuple[str, str]:
    """('ok' | 'absent' | 'not_a_class' | 'not_active', the class's contentStatus or the reason), read at Send. The same
    for a glossary term, with its `type_name` and `what` to call it.
    Raises `CouldNotCheck` when the read fails. Only a DataClass whose contentStatus is ACTIVE, or unset, is assigned;
    a DRAFT, or any other status, waits.

    Unset counts as Active (the Architect, STOP-2 choice 2): RE proposes a class as `contentStatus: DRAFT`, and
    egeria_reference_catalog's own refusal tells the steward to "either confirm this set (clear contentStatus) or
    delete it", so a confirmed proposal carries no contentStatus at all."""
    from resource_explorer.catalogue_gateway import _strings_of, _type_of
    from resource_explorer.egeria_absence import lookup_exception_is_absent

    try:
        el = expert.get_metadata_element_by_guid(class_guid)
    except Exception as exc:
        if lookup_exception_is_absent(exc):
            return "absent", ""
        raise CouldNotCheck(f"the {what} could not be read: {' '.join(str(exc).split())[:200]}") from exc
    if isinstance(el, str) or not el:
        return "absent", ""
    if not isinstance(el, dict):
        raise CouldNotCheck(f"the {what} read gave an unreadable answer ({type(el).__name__})")
    if (found := _type_of(el)) != type_name:
        return "not_a_class", found
    status = str(_strings_of(el).get("contentStatus") or "")
    if not status:
        pv = ((el.get("elementProperties") or {}).get("propertyValueMap") or {}).get("contentStatus")
        status = _value(pv) or ""
    if status and status.upper() != "ACTIVE":
        return "not_active", status.upper()
    return "ok", status.upper()
