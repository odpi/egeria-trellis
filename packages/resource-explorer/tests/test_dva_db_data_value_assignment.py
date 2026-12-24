"""DVA: a confirmed data-class match on a database column becomes a `DataValueAssignment` in Egeria, on Publish only.

The brief (BRIEF-RE-DB-DATA-VALUE-ASSIGNMENT-2026-11-30), STOP-1 and its addendum 1, the Architect's rulings (U1 with a
read-back after every update; partial_match not proposed; a DRAFT class waits; `source` only for a published
SurveyReport), and the project owner's answers of 2026-12-01: UI (B), "Write to egeria when send is pressed".

Every Egeria call is a fake (`FakeExpert`, `FakeDesigner` below): nothing contacts Egeria, and the registry is a temp
SQLite file throughout. The fakes answer in the shapes RE already parses (`egeria_link_once`'s related-element pages);
the by-GUID relationship answer's shape is the one live check to prove (STOP-2's live-check plan).
"""
from __future__ import annotations

import copy

import pytest

from resource_explorer import db_review
from resource_explorer.registry import DatabaseEntity, ProjectRegistry
from resource_explorer.survey_time import egeria_name_time
from resource_explorer.surveyors.database import data_value_assignment as dva
from resource_explorer.surveyors.database.egeria_database_surveyor import (
    EgeriaDatabaseSurveyor,
    EgeriaDatabaseSurveyorError,
)

SLUG = "shop"
BATCH = "2026-11-30T10:00:00"
REPORT_QN = f"SurveyReport::PostgreSQL::{SLUG}::{egeria_name_time(BATCH)}"
#: Nobody chose the schema in these tests.
NOT_CHOSEN = "goes once the schema sales is in Egeria · choose it on Contents, then Publish"
EMAIL_KEY = "sales.customers.email › DataClass::Email"
PHONE_KEY = "sales.customers.phone › DataClass::Phone"
DRAFT_KEY = "sales.customers.zip › DataClass::Zip"


# ── registry fixtures ───────────────────────────────────────────────────────────────────────────────────────────

def _row(column, verdict="matched", *, guid="", qn="", name="", evidence="value_pattern", draft=False, question="data_class_match",
         confidence=97):
    return {"schema_name": "sales", "table_name": "customers", "column_name": column, "question": question,
            "verdict": verdict, "established": verdict in ("matched", "no_match"), "confidence": confidence,
            "matched_guid": guid, "matched_qualified_name": qn, "matched_display_name": name,
            "matched_element_is_draft": draft, "sampled_conformance": 0.99 if evidence == "value_pattern" else None,
            "value_coverage": None, "privacy_relevant": column == "email", "not_established_reason": "",
            "statement": "", "detail_json": {"evidence": evidence}, "sample_json": None, "state": "measured"}


ROWS = [
    _row("email", guid="dc-email", qn="DataClass::Email", name="Email Address"),
    _row("phone", guid="dc-phone", qn="DataClass::Phone", name="Phone Number", evidence="name_and_type", confidence=60),
    _row("zip", guid="dc-zip", qn="DataClass::Zip", name="Zip", draft=True),
    _row("partial", "partial_match", guid="dc-p", qn="DataClass::P", name="P"),          # never proposed
    _row("noguid", guid="", qn="DataClass::NoGuid", name="NoGuid"),                       # never proposed: nothing to send
    _row("ref", guid="vv-1", qn="VVS::Colours", name="Colours", question="reference_data_match"),
    _row("id", "no_match"),
]


@pytest.fixture
def registry(tmp_path):
    r = ProjectRegistry(db_path=str(tmp_path / "dva.db"))
    r.register_database(DatabaseEntity(slug=SLUG, display_name="Shop", db_type="postgresql", host="dbhost", port=5432,
                                       database_name="shop", egeria_asset_guid="db-guid"))
    r.write_detail_rows("database_column_matches", SLUG, BATCH, rows=ROWS)
    _run_published(r, SLUG, BATCH)
    return r


def _run_published(r, slug, at):
    """What a match run leaves when its own survey report went to Egeria."""
    r.record_step_run(slug, "egeria_publish", at, entity_type="database", source="egeria", executor="local",
                      metrics={"report_guid": "report-guid"})


def _db(registry):
    return registry.get_database(SLUG)


# ── the Egeria fakes ────────────────────────────────────────────────────────────────────────────────────────────

def _typed(v):
    if isinstance(v, dict):
        return v
    return {"class": "PrimitiveTypePropertyValue", "primitiveValue": v}


class FakeExpert:
    """MetadataExpert: related-element pages, a relationship by GUID, the U1 update, an element by GUID."""

    def __init__(self, classes=None):
        self.rels: dict[str, dict] = {}
        self.classes = classes if classes is not None else {
            "dc-email": {"type": "DataClass", "contentStatus": "ACTIVE"},
            "dc-phone": {"type": "DataClass", "contentStatus": ""},
            "dc-zip": {"type": "DataClass", "contentStatus": "DRAFT"}}
        self.calls: list[tuple] = []
        self.update_mode = "merge"         # merge | ignore | replace
        self.read_fails = False
        self.list_fails = False
        self.n = 0

    def add(self, end1, end2, props, created="2026-01-01T00:00:00"):
        self.n += 1
        guid = f"rel-{self.n}"
        self.rels[guid] = {"end1": end1, "end2": end2, "props": dict(props), "created": created}
        return guid

    def _props_answer(self, props):
        out = {}
        for k, v in props.items():
            if k == "assignmentStatus":
                out[k] = {"class": "EnumTypePropertyValue", "typeName": "DataValueAssignmentStatus", "symbolicName": v}
            else:
                out[k] = _typed(v)
        return {"class": "ElementProperties", "propertyValueMap": out}

    def get_related_metadata_elements(self, guid, rel_type, body, starting_at_end=0, start_from=0, page_size=0):
        self.calls.append(("related", guid, rel_type, starting_at_end))
        if self.list_fails:
            raise RuntimeError("Egeria is down")
        hits = [(g, r) for g, r in self.rels.items() if r["end1"] == guid] if starting_at_end == 1 else []
        if start_from or not hits:
            return "No elements found"
        return {"elementList": [{"relationshipGUID": g, "versions": {"createTime": r["created"]},
                                 "element": {"elementGUID": r["end2"]},
                                 "relationshipProperties": self._props_answer(r["props"])} for g, r in hits]}

    def get_relationship_by_guid(self, guid):
        self.calls.append(("by-guid", guid))
        if self.read_fails:
            raise RuntimeError("read timed out")
        r = self.rels.get(guid)
        if r is None:
            return "No element found"
        return {"relationshipGUID": guid, "type": {"typeName": "DataValueAssignment"},
                "elementGUIDAtEnd1": r["end1"], "elementGUIDAtEnd2": r["end2"],
                "relationshipProperties": self._props_answer(r["props"])}

    def update_related_elements_properties(self, guid, body):
        self.calls.append(("update", guid, copy.deepcopy(body)))
        if self.update_mode == "ignore":
            return
        status = body["properties"]["propertyValueMap"]["assignmentStatus"]["symbolicName"]
        if self.update_mode == "replace":
            self.rels[guid]["props"] = {"assignmentStatus": status}
        else:
            self.rels[guid]["props"]["assignmentStatus"] = status

    def get_metadata_element_by_guid(self, guid):
        self.calls.append(("element", guid))
        c = self.classes.get(guid)
        if c is None:
            return "No element found"
        strings = {"qualifiedName": guid, **({"contentStatus": c["contentStatus"]} if c["contentStatus"] else {})}
        return {"elementGUID": guid, "type": {"typeName": c["type"]},
                "elementProperties": {"propertiesAsStrings": strings}}

    def writes(self):
        return [c for c in self.calls if c[0] == "update"]


class FakeDesigner:
    """DataDesigner.link_data_value_assignment over FakeExpert's store. `drop` names a property Egeria accepts but does
    not store; `refuse` answers as strict mode does for an undeclared key."""

    def __init__(self, expert):
        self.expert = expert
        self.links: list[tuple] = []
        self.drop = ""
        self.refuse = False

    def link_data_value_assignment(self, element_guid, spec_guid, body):
        self.links.append((element_guid, spec_guid, copy.deepcopy(body)))
        if self.refuse:
            raise RuntimeError("OPEN-METADATA-400-028 The properties ... contain unrecognized property names")
        props = {k: v for k, v in body["properties"].items() if k not in ("class", "typeName") and k != self.drop}
        return self.expert.add(element_guid, spec_guid, props)


COLUMN_GUIDS = {"email": "col-email", "phone": "col-phone", "zip": "col-zip"}


def _surveyor(monkeypatch, expert, designer, *, report=True, columns=COLUMN_GUIDS, lookup_fails=False):
    s = EgeriaDatabaseSurveyor(platform_url="https://egeria.invalid", view_server="view")
    monkeypatch.setattr(s, "_metadata_expert_client", lambda: expert)
    monkeypatch.setattr(s, "_data_designer_client", lambda: designer)
    looked: list[str] = []

    def find(qn):
        looked.append(qn)
        if lookup_fails:
            raise EgeriaDatabaseSurveyorError("lookup could not be made")
        if qn == REPORT_QN:
            return "report-guid" if report else ""
        return columns.get(qn.rsplit("::", 1)[-1], "")

    monkeypatch.setattr(s, "_find_element_guid", find)
    s.looked = looked
    return s


def _send(monkeypatch, registry, expert=None, designer=None, **kw):
    expert = expert or FakeExpert()
    designer = designer or FakeDesigner(expert)
    proof = _surveyor(monkeypatch, expert, designer, **kw).publish_confirmed_data_classes(_db(registry), registry)
    return proof, expert, designer


def _by_key(proof):
    return {r["key"]: r for r in proof["results"]}


# ── 1. the registry kind ────────────────────────────────────────────────────────────────────────────────────────

def test_the_kind_takes_confirm_and_reject_only_and_is_never_scope(registry):
    assert ProjectRegistry.OTHER_CHOICE_KINDS["db_data_class"] == ("confirm", "reject")
    registry.append_resource_scope_event("database", SLUG, locator=EMAIL_KEY, kind="db_data_class", choice="confirm",
                                         author="dan")
    with pytest.raises(ValueError):
        registry.append_resource_scope_event("database", SLUG, locator=EMAIL_KEY, kind="db_data_class",
                                             choice="include", author="dan")
    assert registry.current_resource_scope("database", SLUG) == {}


# ── 2. the proposals ────────────────────────────────────────────────────────────────────────────────────────────

def test_only_a_matched_data_class_with_a_guid_from_the_newest_batch_is_proposed(registry):
    run, items = db_review.class_proposals(registry, SLUG)
    assert run == BATCH
    assert [i["key"] for i in items] == [EMAIL_KEY, PHONE_KEY, DRAFT_KEY]     # no partial_match, no GUID-less, no reference data
    email = items[0]
    assert (email["path"], email["data_class"], email["data_class_guid"], email["confidence"], email["evidence"]) == (
        "sales.customers.email", "Email Address", "dc-email", 97, "value_pattern")


def test_a_verdict_on_a_key_a_newer_batch_does_not_propose_is_kept_as_no_longer_proposed(registry):
    db_review.save_verdict(registry, SLUG, key=PHONE_KEY, verdict="confirm", author="dan")
    registry.write_detail_rows("database_column_matches", SLUG, "2026-12-01T09:00:00", rows=[ROWS[0]])
    review = db_review.build_review(registry, SLUG)
    assert [i["key"] for i in review["items"]] == [EMAIL_KEY]
    assert [(g["key"], g["words"], g["verdict"]["verdict"]) for g in review["gone"]] == [
        (PHONE_KEY, "no longer proposed", "confirm")]


def test_a_verdict_needs_a_key_proposed_now_and_a_known_word(registry):
    with pytest.raises(db_review.ReviewRefused, match="not proposed now"):
        db_review.save_verdict(registry, SLUG, key="sales.customers.partial › DataClass::P", verdict="confirm", author="d")
    with pytest.raises(db_review.ReviewRefused, match="a verdict is one of"):
        db_review.save_verdict(registry, SLUG, key=EMAIL_KEY, verdict="maybe", author="d")
    with pytest.raises(db_review.ReviewRefused, match="not something this review holds"):
        db_review.save_verdict(registry, SLUG, key=EMAIL_KEY, verdict="confirm", author="d", kind="fs_data_class")


# ── Confirm and Reject make no Egeria call (the owner's "on Send"; the Architect's zero-calls test) ─────────────

def test_confirm_and_reject_record_the_verdict_and_make_no_egeria_call(registry, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("an Egeria client was built on a verdict")

    import pyegeria

    monkeypatch.setattr("resource_explorer.egeria_clients.egeria_client", boom)
    monkeypatch.setattr(pyegeria, "MetadataExpert", boom, raising=False)
    monkeypatch.setattr(EgeriaDatabaseSurveyor, "_clients", boom)
    out = db_review.save_verdict(registry, SLUG, key=EMAIL_KEY, verdict="confirm", author="dan")
    assert out["item"]["verdict"]["verdict"] == "confirm" and out["item"]["egeria"] == NOT_CHOSEN
    out = db_review.save_verdict(registry, SLUG, key=EMAIL_KEY, verdict="reject", author="dan")
    assert out["item"]["verdict"]["verdict"] == "reject" and out["item"]["egeria"] == ""
    assert out["confirmed"] == 0 and out["rejected"] == 1 and out["to_review"] == 2


# ── 3. Send: one link with the exact body ───────────────────────────────────────────────────────────────────────

def test_send_makes_one_link_with_the_exact_declared_body_and_reads_it_back(registry, monkeypatch):
    db_review.save_verdict(registry, SLUG, key=EMAIL_KEY, verdict="confirm", author="dan")
    proof, expert, designer = _send(monkeypatch, registry)
    assert len(designer.links) == 1
    col, cls, body = designer.links[0]
    assert (col, cls) == ("col-email", "dc-email")
    assert body == {"class": "NewRelationshipRequestBody",
                    "properties": {"class": "DataValueAssignmentProperties", "typeName": "DataValueAssignment",
                                   "assignmentStatus": "VALIDATED", "confidence": 97, "threshold": 95,
                                   "method": "Resource Explorer data-class match, confirmed by a steward",
                                   "steward": "dan", "source": REPORT_QN}}
    assert set(body["properties"]) <= dva.LINK_KEYS
    assert isinstance(body["properties"]["confidence"], int)
    assert ("by-guid", "rel-1") in expert.calls, "read back after the create"
    r = _by_key(proof)[EMAIL_KEY]
    assert (r["state"], r["outcome"], r["relationship_guid"]) == ("validated", "assigned", "rel-1")
    assert proof["created"] == 1 and proof["failed"] == 0
    stored = registry.query_step_runs(slug=SLUG, step_key=db_review.STEP_KEY, entity_type="database", limit=1)
    assert stored and stored[0]["metrics"]["assignments"][EMAIL_KEY]["state"] == "validated"
    assert db_review.build_review(registry, SLUG)["items"][0]["egeria"] == "assigned in Egeria (validated)"


def test_no_threshold_for_a_match_that_rested_on_name_and_type(registry, monkeypatch):
    db_review.save_verdict(registry, SLUG, key=PHONE_KEY, verdict="confirm", author="dan")
    _, _, designer = _send(monkeypatch, registry)
    props = designer.links[0][2]["properties"]
    assert "threshold" not in props and props["confidence"] == 60


# ── 4. Send twice: still one; an existing non-validated one is updated (U1), not doubled ────────────────────────

def test_a_second_send_creates_nothing(registry, monkeypatch):
    db_review.save_verdict(registry, SLUG, key=EMAIL_KEY, verdict="confirm", author="dan")
    expert = FakeExpert()
    designer = FakeDesigner(expert)
    _send(monkeypatch, registry, expert, designer)
    proof, _, _ = _send(monkeypatch, registry, expert, designer)
    assert len(designer.links) == 1 and len(expert.rels) == 1
    assert _by_key(proof)[EMAIL_KEY]["outcome"] == "already assigned" and proof["nothing_new"] is True


def test_an_existing_proposed_assignment_is_updated_to_validated_with_the_pinned_u1_body(registry, monkeypatch):
    db_review.save_verdict(registry, SLUG, key=EMAIL_KEY, verdict="confirm", author="dan")
    expert = FakeExpert()
    rel = expert.add("col-email", "dc-email", {"assignmentStatus": "PROPOSED", "confidence": 80, "method": "someone else",
                                               "steward": "erin", "source": "elsewhere"})
    proof, _, designer = _send(monkeypatch, registry, expert)
    assert designer.links == []
    (_, guid, body), = expert.writes()
    assert guid == rel
    assert body == {"class": "UpdatePropertiesRequestBody",
                    "properties": {"class": "ElementProperties",
                                   "propertyValueMap": {"assignmentStatus": {"class": "EnumTypePropertyValue",
                                                                             "typeName": "DataValueAssignmentStatus",
                                                                             "symbolicName": "VALIDATED"}}}}
    assert expert.rels[rel]["props"] == {"assignmentStatus": "VALIDATED", "confidence": 80, "method": "someone else",
                                         "steward": "erin", "source": "elsewhere"}, "merged: the rest unchanged"
    assert _by_key(proof)[EMAIL_KEY]["outcome"] == "updated to validated"


def test_the_u1_body_is_what_pyegeria_puts_on_the_wire():
    """pyegeria 6.3.7 validates the dict into its UpdatePropertiesRequestBody and dumps it: `properties` passes through
    untouched, `replaceProperties` is never sent, and `mergeUpdate` is not sent while unset, so Egeria's default
    (mergeUpdate true) merges: the other properties of the assignment are kept."""
    from pyegeria.models import UpdatePropertiesRequestBody

    wire = UpdatePropertiesRequestBody.model_validate(dva.status_update_body("DEPRECATED")).model_dump(
        by_alias=True, exclude_none=True)
    assert wire["class"] == "UpdatePropertiesRequestBody"
    assert "replaceProperties" not in wire and "mergeUpdate" not in wire
    assert wire["properties"] == dva.status_update_body("DEPRECATED")["properties"]


def test_an_update_egeria_ignores_is_a_failure_and_is_not_retried(registry, monkeypatch):
    db_review.save_verdict(registry, SLUG, key=EMAIL_KEY, verdict="confirm", author="dan")
    expert = FakeExpert()
    expert.add("col-email", "dc-email", {"assignmentStatus": "PROPOSED", "confidence": 80})
    expert.update_mode = "ignore"
    proof, _, designer = _send(monkeypatch, registry, expert)
    r = _by_key(proof)[EMAIL_KEY]
    assert r["state"] == "failed" and "assignmentStatus is 'PROPOSED', sent 'VALIDATED'" in r["why"]
    assert len(expert.writes()) == 1 and designer.links == [], "no retry, no detach and re-link"
    assert proof["failed"] == 1


def test_an_update_that_replaces_the_other_properties_is_a_failure(registry, monkeypatch):
    db_review.save_verdict(registry, SLUG, key=EMAIL_KEY, verdict="confirm", author="dan")
    expert = FakeExpert()
    expert.add("col-email", "dc-email", {"assignmentStatus": "PROPOSED", "confidence": 80, "steward": "erin"})
    expert.update_mode = "replace"
    proof, _, _ = _send(monkeypatch, registry, expert)
    why = _by_key(proof)[EMAIL_KEY]["why"]
    assert "confidence is missing" in why and "steward is missing" in why


# ── 5. Reject after a sent confirm: DEPRECATED on the next Send; reject before any Send: nothing ────────────────

def test_reject_after_a_sent_confirm_says_pending_then_deprecates_on_send_with_a_read_back(registry, monkeypatch):
    db_review.save_verdict(registry, SLUG, key=EMAIL_KEY, verdict="confirm", author="dan")
    expert = FakeExpert()
    designer = FakeDesigner(expert)
    _send(monkeypatch, registry, expert, designer)
    before = list(expert.calls)

    out = db_review.save_verdict(registry, SLUG, key=EMAIL_KEY, verdict="reject", author="dan")
    assert expert.calls == before, "the reject made no Egeria call"
    assert out["item"]["egeria"] == "withdrawn in Egeria on the next Publish"
    assert db_review.build_review(registry, SLUG)["to_send"] == 1

    proof, _, _ = _send(monkeypatch, registry, expert, designer)
    (_, guid, body), = expert.writes()
    assert body["properties"]["propertyValueMap"]["assignmentStatus"]["symbolicName"] == "DEPRECATED"
    assert expert.rels[guid]["props"]["assignmentStatus"] == "DEPRECATED"
    assert expert.rels[guid]["props"]["steward"] == "dan" and expert.rels[guid]["props"]["confidence"] == 97
    assert ("by-guid", guid) in expert.calls[len(before):], "read back after the update"
    r = _by_key(proof)[EMAIL_KEY]
    assert (r["state"], r["outcome"], r["action"]) == ("deprecated", "deprecated", "deprecate")
    assert len(designer.links) == 1, "never deleted, never re-linked"
    review = db_review.build_review(registry, SLUG)
    assert review["items"][0]["egeria"] == "deprecated in Egeria" and review["to_send"] == 0


def test_a_reject_before_any_send_sends_nothing_for_that_match(registry, monkeypatch):
    db_review.save_verdict(registry, SLUG, key=EMAIL_KEY, verdict="reject", author="dan")
    _, to_validate, to_deprecate = db_review.send_plan(registry, SLUG)
    assert to_validate == [] and to_deprecate == []
    db_review.save_verdict(registry, SLUG, key=PHONE_KEY, verdict="confirm", author="dan")
    proof, expert, designer = _send(monkeypatch, registry)
    assert [r["key"] for r in proof["results"]] == [PHONE_KEY]
    assert all(link[0] != "col-email" for link in designer.links) and expert.writes() == []


def test_a_deprecation_that_egeria_ignores_is_a_failure_and_is_tried_again_on_the_next_send(registry, monkeypatch):
    db_review.save_verdict(registry, SLUG, key=EMAIL_KEY, verdict="confirm", author="dan")
    expert = FakeExpert()
    designer = FakeDesigner(expert)
    _send(monkeypatch, registry, expert, designer)
    db_review.save_verdict(registry, SLUG, key=EMAIL_KEY, verdict="reject", author="dan")
    expert.update_mode = "ignore"
    proof, _, _ = _send(monkeypatch, registry, expert, designer)
    assert _by_key(proof)[EMAIL_KEY]["state"] == "failed"
    assert db_review.build_review(registry, SLUG)["items"][0]["egeria"].startswith("deprecate failed:")
    expert.update_mode = "merge"
    proof, _, _ = _send(monkeypatch, registry, expert, designer)
    assert _by_key(proof)[EMAIL_KEY]["state"] == "deprecated"


# ── 6. the class: DRAFT waits, Active at Send goes, no GUID is never proposed ────────────────────────────────────

def test_a_draft_class_is_not_sent_and_says_why(registry, monkeypatch):
    db_review.save_verdict(registry, SLUG, key=DRAFT_KEY, verdict="confirm", author="dan")
    proof, expert, designer = _send(monkeypatch, registry)
    r = _by_key(proof)[DRAFT_KEY]
    assert r["state"] == "not_sent" and r["why"] == "the class is a DRAFT proposal; it is assigned once the class is Active"
    assert designer.links == [] and expert.writes() == []
    assert db_review.build_review(registry, SLUG)["items"][2]["egeria"].startswith("not published: the class is a DRAFT")


def test_a_class_made_active_since_the_match_is_sent(registry, monkeypatch):
    """The row says DRAFT (the match run's read); the class is re-read at Send."""
    db_review.save_verdict(registry, SLUG, key=DRAFT_KEY, verdict="confirm", author="dan")
    expert = FakeExpert()
    expert.classes["dc-zip"]["contentStatus"] = "ACTIVE"
    proof, _, designer = _send(monkeypatch, registry, expert)
    assert _by_key(proof)[DRAFT_KEY]["state"] == "validated" and len(designer.links) == 1


@pytest.mark.parametrize("cls, why", [
    (None, "the data class is not in Egeria"),
    ({"type": "ValidValueDefinition", "contentStatus": ""}, "the matched element is a ValidValueDefinition, not a DataClass"),
    ({"type": "DataClass", "contentStatus": "DEPRECATED"},
     "the class's contentStatus is DEPRECATED; it is assigned once the class is Active"),
])
def test_only_an_active_data_class_is_assigned(registry, monkeypatch, cls, why):
    db_review.save_verdict(registry, SLUG, key=EMAIL_KEY, verdict="confirm", author="dan")
    expert = FakeExpert()
    if cls is None:
        del expert.classes["dc-email"]
    else:
        expert.classes["dc-email"] = cls
    proof, _, designer = _send(monkeypatch, registry, expert)
    assert _by_key(proof)[EMAIL_KEY]["why"] == why and designer.links == []


# ── 7. the column, the report, and reads that fail ──────────────────────────────────────────────────────────────

def test_a_column_egeria_does_not_hold_is_not_sent(registry, monkeypatch):
    db_review.save_verdict(registry, SLUG, key=EMAIL_KEY, verdict="confirm", author="dan")
    proof, _, designer = _send(monkeypatch, registry, columns={})
    assert _by_key(proof)[EMAIL_KEY]["why"] == "Egeria does not list the column yet"
    assert designer.links == []


def test_the_column_is_looked_up_by_the_cataloguers_qualified_name(registry, monkeypatch):
    from resource_explorer.catalogue_gateway import schema_qualified_name, server_name_for

    db_review.save_verdict(registry, SLUG, key=EMAIL_KEY, verdict="confirm", author="dan")
    expert = FakeExpert()
    s = _surveyor(monkeypatch, expert, FakeDesigner(expert))
    s.publish_confirmed_data_classes(_db(registry), registry)
    db = _db(registry)
    assert f"{schema_qualified_name(server_name_for(db), 'shop', 'sales')}::customers::email" in s.looked


def test_a_failed_look_up_is_couldnt_check_and_writes_nothing(registry, monkeypatch):
    db_review.save_verdict(registry, SLUG, key=EMAIL_KEY, verdict="confirm", author="dan")
    proof, expert, designer = _send(monkeypatch, registry, lookup_fails=True)
    assert _by_key(proof)[EMAIL_KEY]["why"].startswith("couldn't check")
    assert designer.links == [] and expert.writes() == []


def test_an_assignment_list_that_cannot_be_read_writes_nothing(registry, monkeypatch):
    db_review.save_verdict(registry, SLUG, key=EMAIL_KEY, verdict="confirm", author="dan")
    expert = FakeExpert()
    expert.list_fails = True
    proof, _, designer = _send(monkeypatch, registry, expert)
    r = _by_key(proof)[EMAIL_KEY]
    assert r["state"] == "not_sent" and r["why"].startswith("couldn't check") and designer.links == []


def test_a_match_run_whose_survey_report_is_not_published_is_not_sent(registry, monkeypatch):
    db_review.save_verdict(registry, SLUG, key=EMAIL_KEY, verdict="confirm", author="dan")
    proof, _, designer = _send(monkeypatch, registry, report=False)
    assert _by_key(proof)[EMAIL_KEY]["why"].startswith("the survey that found this match is not in Egeria")
    assert designer.links == []


# ── 8. guards ───────────────────────────────────────────────────────────────────────────────────────────────────

def test_an_uncatalogued_database_is_refused_before_any_egeria_call(registry, monkeypatch):
    db_review.save_verdict(registry, SLUG, key=EMAIL_KEY, verdict="confirm", author="dan")
    db = _db(registry)
    db.egeria_asset_guid = ""
    expert = FakeExpert()
    s = _surveyor(monkeypatch, expert, FakeDesigner(expert))
    with pytest.raises(EgeriaDatabaseSurveyorError, match="is not cataloged in Egeria — there is nothing to assign to"):
        s.publish_confirmed_data_classes(db, registry)
    assert expert.calls == [] and s.looked == []


def test_a_private_database_is_refused(registry, monkeypatch):
    from resource_explorer import private_publish

    db_review.save_verdict(registry, SLUG, key=EMAIL_KEY, verdict="confirm", author="dan")

    def refuse(*a, **k):
        raise private_publish.PrivateKindNotSupported("database", SLUG, "someone")

    monkeypatch.setattr(private_publish, "refuse_unsupported_private", refuse)
    expert = FakeExpert()
    with pytest.raises(private_publish.PrivateKindNotSupported):
        _surveyor(monkeypatch, expert, FakeDesigner(expert)).publish_confirmed_data_classes(_db(registry), registry)
    assert expert.calls == []


def test_the_send_runs_under_guard_linkage(registry, monkeypatch):
    import contextlib

    from resource_explorer import egeria_linkage

    seen = []

    @contextlib.contextmanager
    def guard(registry_, kind, slug, name, guid):
        seen.append((kind, slug, guid))
        yield

    monkeypatch.setattr(egeria_linkage, "guard_linkage", guard)
    db_review.save_verdict(registry, SLUG, key=EMAIL_KEY, verdict="confirm", author="dan")
    _send(monkeypatch, registry)
    assert seen == [("database", SLUG, "db-guid")]


# ── 9. the read-back ────────────────────────────────────────────────────────────────────────────────────────────

def test_a_property_egeria_accepts_but_does_not_store_fails_loudly(registry, monkeypatch):
    db_review.save_verdict(registry, SLUG, key=EMAIL_KEY, verdict="confirm", author="dan")
    expert = FakeExpert()
    designer = FakeDesigner(expert)
    designer.drop = "steward"
    proof, _, _ = _send(monkeypatch, registry, expert, designer)
    r = _by_key(proof)[EMAIL_KEY]
    assert r["state"] == "failed" and "steward is missing" in r["why"] and proof["validated"] == 0
    assert db_review.build_review(registry, SLUG)["items"][0]["egeria"].startswith("publish failed:")


@pytest.mark.parametrize("change, words", [
    (lambda a: a.update(type={"typeName": "SemanticAssignment"}), "type SemanticAssignment"),
    (lambda a: a.update(elementGUIDAtEnd1="someone-else"), "end 1 is someone-else"),
    (lambda a: a.update(elementGUIDAtEnd2="other-class"), "end 2 is other-class"),
    (lambda a: a["relationshipProperties"]["propertyValueMap"].update(confidence={"primitiveValue": 5}), "confidence is '5'"),
])
def test_a_read_back_with_the_wrong_type_end_or_value_fails(registry, monkeypatch, change, words):
    db_review.save_verdict(registry, SLUG, key=EMAIL_KEY, verdict="confirm", author="dan")
    expert = FakeExpert()
    real = expert.get_relationship_by_guid

    def bent(guid):
        a = real(guid)
        change(a)
        return a

    expert.get_relationship_by_guid = bent
    proof, _, _ = _send(monkeypatch, registry, expert)
    assert words in _by_key(proof)[EMAIL_KEY]["why"]


def test_a_read_back_that_cannot_be_made_is_a_failure_not_a_success(registry, monkeypatch):
    db_review.save_verdict(registry, SLUG, key=EMAIL_KEY, verdict="confirm", author="dan")
    expert = FakeExpert()
    expert.read_fails = True
    proof, _, _ = _send(monkeypatch, registry, expert)
    assert _by_key(proof)[EMAIL_KEY]["state"] == "failed"


#: DataValueAssignmentProperties and its parents' declared fields at odpi/egeria 35dd4169 (STOP-1 §2, the handoff §5).
DECLARED = {"class", "typeName", "method", "assignmentStatus", "confidence", "threshold", "steward", "stewardTypeName",
            "stewardPropertyName", "source", "label", "description", "extendedProperties", "effectiveFrom",
            "effectiveTo"}


def test_the_link_body_carries_only_declared_keys_and_refuses_any_other():
    assert dva.LINK_KEYS <= DECLARED
    for evidence in ("value_pattern", "name_and_type", "value_enumeration", ""):
        assert set(dva.link_properties(confidence=1, evidence=evidence, steward="d", source="s")) <= dva.LINK_KEYS
    assert dva.status_update_body("VALIDATED")["properties"]["propertyValueMap"].keys() == {"assignmentStatus"}


# ── 10. strict mode's refusal is said in Egeria's words and never retried ───────────────────────────────────────

def test_a_strict_mode_refusal_is_reported_in_egerias_words_once(registry, monkeypatch):
    db_review.save_verdict(registry, SLUG, key=EMAIL_KEY, verdict="confirm", author="dan")
    expert = FakeExpert()
    designer = FakeDesigner(expert)
    designer.refuse = True
    proof, _, _ = _send(monkeypatch, registry, expert, designer)
    r = _by_key(proof)[EMAIL_KEY]
    assert r["state"] == "failed" and "OPEN-METADATA-400-028" in r["why"] and len(designer.links) == 1


# ── the routes ──────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def api(registry, monkeypatch):
    from fastapi.testclient import TestClient

    from resource_explorer.auth import create_access_token
    from resource_explorer.web.app import app
    from tests.zone_fakes import open_access

    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **k: setattr(self, "__dict__", registry.__dict__) or None)
    open_access(monkeypatch, caller_if_none="dva-tester")
    headers = {"Authorization": "Bearer " + create_access_token(user_id="dva-tester", egeria_token="tok")}
    return TestClient(app), headers


@pytest.mark.usefixtures("signed_in_caller")
def test_the_review_routes_read_and_sign_without_egeria(api, monkeypatch):
    client, headers = api

    def boom(*a, **k):
        raise AssertionError("an Egeria client was built")

    monkeypatch.setattr(EgeriaDatabaseSurveyor, "_clients", boom)
    got = client.get(f"/api/databases/{SLUG}/review", headers=headers)
    assert got.status_code == 200, got.text
    assert got.json()["to_review"] == 3 and got.json()["to_send"] == 0
    r = client.put(f"/api/databases/{SLUG}/review/verdict", headers=headers, json={"key": EMAIL_KEY, "verdict": "confirm"})
    assert r.status_code == 200, r.text
    assert r.json()["item"]["verdict"]["by"] == "dva-tester" and r.json()["item"]["egeria"] == NOT_CHOSEN
    refused = client.put(f"/api/databases/{SLUG}/review/verdict", headers=headers,
                         json={"key": "sales.customers.partial › DataClass::P", "verdict": "confirm"})
    assert refused.status_code == 422
    assert client.get(f"/api/databases/{SLUG}/review", headers=headers).json()["to_send"] == 1


@pytest.mark.usefixtures("signed_in_caller")
def test_send_with_nothing_to_send_is_refused_and_logged(api, registry):
    client, headers = api
    r = client.post(f"/api/databases/{SLUG}/review/send-data-classes", headers=headers)
    assert r.status_code == 409 and "Nothing to send" in r.json()["detail"]


@pytest.mark.usefixtures("signed_in_caller")
def test_send_through_the_route_writes_and_answers_its_words(api, registry, monkeypatch):
    client, headers = api
    expert = FakeExpert()
    designer = FakeDesigner(expert)
    monkeypatch.setattr(EgeriaDatabaseSurveyor, "_metadata_expert_client", lambda self: expert)
    monkeypatch.setattr(EgeriaDatabaseSurveyor, "_data_designer_client", lambda self: designer)
    monkeypatch.setattr(EgeriaDatabaseSurveyor, "_find_element_guid",
                        lambda self, qn: "report-guid" if qn == REPORT_QN else COLUMN_GUIDS.get(qn.rsplit("::", 1)[-1], ""))
    client.put(f"/api/databases/{SLUG}/review/verdict", headers=headers, json={"key": EMAIL_KEY, "verdict": "confirm"})
    r = client.post(f"/api/databases/{SLUG}/review/send-data-classes", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["words"] == "1 assigned" and len(designer.links) == 1
    assert designer.links[0][2]["properties"]["steward"] == "dva-tester"


@pytest.mark.usefixtures("signed_in_caller")
def test_send_on_an_uncatalogued_database_is_refused(api, registry):
    client, headers = api
    client.put(f"/api/databases/{SLUG}/review/verdict", headers=headers, json={"key": EMAIL_KEY, "verdict": "confirm"})
    registry.set_database_egeria_guid(SLUG, "")
    assert not registry.get_database(SLUG).egeria_asset_guid
    r = client.post(f"/api/databases/{SLUG}/review/send-data-classes", headers=headers)
    assert r.status_code == 409 and "not cataloged in Egeria" in r.json()["detail"]


# ── F3: who may give a verdict or Send (the Architect's STOP-2 review) ──────────────────────────────────────────

def _no_egeria(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("Egeria was reached")

    monkeypatch.setattr(EgeriaDatabaseSurveyor, "_clients", boom)
    monkeypatch.setattr(EgeriaDatabaseSurveyor, "publish_confirmed_data_classes", boom)


def test_a_signed_out_verdict_is_401_and_records_nothing(api, registry, monkeypatch):
    client, _ = api
    _no_egeria(monkeypatch)
    r = client.put(f"/api/databases/{SLUG}/review/verdict", json={"key": EMAIL_KEY, "verdict": "confirm"})
    assert r.status_code == 401 and "Sign in to" in r.json()["detail"]
    assert db_review.current_verdicts(registry, SLUG) == {}


def test_a_signed_out_send_is_401_and_reaches_nothing(api, registry, monkeypatch):
    client, _ = api
    db_review.save_verdict(registry, SLUG, key=EMAIL_KEY, verdict="confirm", author="dan")
    _no_egeria(monkeypatch)
    r = client.post(f"/api/databases/{SLUG}/review/send-data-classes")
    assert r.status_code == 401 and "Sign in to" in r.json()["detail"]
    assert registry.query_step_runs(slug=SLUG, step_key=db_review.STEP_KEY, entity_type="database") == []


@pytest.mark.usefixtures("signed_in_caller")
@pytest.mark.parametrize("call", ["verdict", "send"])
def test_a_caller_without_the_databases_write_permission_is_403_and_nothing_changes(api, registry, monkeypatch, call):
    """The same `resource_access` check the file system's review uses (`require_resource_write`): a verdict needs
    "decision", Send needs "publish"."""
    from resource_explorer.workflows.curate import AccessDecision

    client, headers = api
    db_review.save_verdict(registry, SLUG, key=EMAIL_KEY, verdict="confirm", author="dan")
    asked = []

    def deny(registry_, entity_type, slug, write, **k):
        asked.append((entity_type, slug, write))
        return AccessDecision(False, f"not authorized to {write} on this database", "dva-tester")

    monkeypatch.setattr("resource_explorer.workflows.curate.resource_access", deny)
    _no_egeria(monkeypatch)
    if call == "verdict":
        r = client.put(f"/api/databases/{SLUG}/review/verdict", headers=headers, json={"key": EMAIL_KEY, "verdict": "reject"})
        assert asked == [("database", SLUG, "decision")]
    else:
        r = client.post(f"/api/databases/{SLUG}/review/send-data-classes", headers=headers)
        assert asked == [("database", SLUG, "publish")]
    assert r.status_code == 403 and "not authorized" in r.json()["detail"]
    assert db_review.current_verdicts(registry, SLUG)[EMAIL_KEY]["choice"] == "confirm", "the verdict did not change"
    assert registry.query_step_runs(slug=SLUG, step_key=db_review.STEP_KEY, entity_type="database") == []
