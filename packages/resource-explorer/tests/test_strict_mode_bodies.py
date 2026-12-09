"""Strict property validation (Egeria 6.4-SNAPSHOT, commit 298e4ec1): Egeria rejects any property a properties class does not
declare, with OPEN-METADATA-400-028, even when the value is null. Before, it dropped them silently.

For each body RE built with a key the server rejected (S1, S3, S4 of the strict-mode audit), this builds the real body and
checks every key against the keys the class accepts. Each check is also run on the OLD body, which must fail it, so the
test can fail.

The accepted-key lists are names only. They are read from Egeria 35dd41699b's own properties classes: each class's setters
plus its superclass chain and @JsonSubTypes aliases. Nothing here contacts Egeria.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from resource_explorer.open_data import publish
from resource_explorer.surveyors.database import column_matching as cm
from resource_explorer.surveyors.annotation_props import RELATED_ENTITY_NAME_KEY, build_annotation_props
from resource_explorer.surveyors.database import column_profile_step as cps
from resource_explorer.surveyors.egeria_reader import _parse_annotation
from resource_explorer.surveyors.survey_report import AnnotationType, RelationshipAnnotation

#: DigitalResourceOriginProperties > ClassificationBeanProperties > ClassificationProperties (9 keys).
DIGITAL_RESOURCE_ORIGIN = frozenset({
    "businessCapability", "businessCapabilityPropertyName", "effectiveFrom", "effectiveTo", "extendedProperties",
    "organization", "organizationPropertyName", "otherOriginValues", "typeName"})

#: RelationshipAdviceAnnotationProperties > DataFieldAnnotationProperties > AnnotationProperties >
#: AuthoredReferenceableProperties > ReferenceableProperties > OpenMetadataRootProperties > EntityProperties (39 keys),
#: plus the four odpi/egeria #9500 (b66fa79c) added to AnnotationProperties: annotationSubject, measurementScope,
#: measurementState and measurementTime (AnnotationProperties.java setters, lines 139-207).
RELATIONSHIP_ADVICE_ANNOTATION = frozenset({
    "annotationSubject", "measurementScope", "measurementState", "measurementTime",
    "absoluteUncertainty", "additionalProperties", "analysisStep", "annotationType", "authors", "category", "confidence",
    "contentStatus", "dataType", "description", "displayName", "effectiveFrom", "effectiveTo", "explanation", "expression",
    "extendedProperties", "fingerprint", "fingerprintAlgorithm", "hash", "hashAlgorithm", "identifier", "jsonProperties",
    "legal", "matchingValues", "nonMatchingValues", "qualifiedName", "relatedEntityGUID", "relationshipProperties",
    "relationshipTypeName", "relativeUncertainty", "samplePercent", "sampleSize", "samplingMethod", "summary", "typeName",
    "units", "url", "userDefinedContentStatus", "versionIdentifier"})

#: ValidValueMemberProperties > RelationshipBeanProperties > RelationshipProperties (6 keys).
VALID_VALUE_MEMBER = frozenset({
    "effectiveFrom", "effectiveTo", "extendedProperties", "isDefaultValue", "ordinal", "typeName"})


def undeclared(properties: dict, accepted: frozenset) -> list[str]:
    """The keys of a body's `properties` (apart from the `class` discriminator) the class does not accept."""
    return sorted(k for k in properties if k != "class" and k not in accepted)


# ── S1: DigitalResourceOriginProperties (open_data/publish.py origin_body) ─────────────────────────────────────

def test_s1_the_origin_body_sends_only_declared_keys():
    body = publish.origin_body({"publisher": "Example Data Office"})
    props = body["properties"]
    assert props["class"] == "DigitalResourceOriginProperties"
    assert undeclared(props, DIGITAL_RESOURCE_ORIGIN) == []
    # The intent-preserving values: the publisher string names the organization, by its name.
    assert props["organization"] == "Example Data Office" and props["organizationPropertyName"] == "name"
    assert body["class"] == "NewClassificationRequestBody"


def test_s1_the_old_origin_body_fails_the_same_check():
    old = {"class": "DigitalResourceOriginProperties", "owner": "Example Data Office", "ownerTypeName": "Organization",
           "ownerPropertyName": "name"}
    assert undeclared(old, DIGITAL_RESOURCE_ORIGIN) == ["owner", "ownerPropertyName", "ownerTypeName"]


def test_s1_no_publisher_sends_no_origin():
    assert publish.origin_body({"publisher": ""}) is None


# ── S3: RelationshipAdviceAnnotationProperties (annotation_props, two producers) ────────────────────────────

def _matched_reference_row() -> dict:
    return {"schema_name": "sales", "table_name": "orders", "column_name": "status", "question": "reference_data_match",
            "verdict": cm.MATCH_MATCHED, "confidence": 96, "matched_guid": "vvs-guid-1",
            "matched_qualified_name": "VVS::OrderStatus", "matched_display_name": "Order Status",
            "sampled_conformance": None, "value_coverage": None, "privacy_relevant": 0, "not_established_reason": "",
            "detail_json": {}, "sample_json": None, "matched_element_is_draft": 0}


def test_s3_a_reference_data_match_sends_the_guid_and_only_declared_keys():
    """The column-profile producer holds the matched set's GUID, so Egeria's own field carries it."""
    match = cps.column_match_from_row(_matched_reference_row())
    (ann,) = cps._reference_data_annotations(match)
    props = build_annotation_props(ann, "Annotation::test::1")
    assert props["class"] == "RelationshipAdviceAnnotationProperties"
    assert undeclared(props, RELATIONSHIP_ADVICE_ANNOTATION) == []
    assert props["relatedEntityGUID"] == "vvs-guid-1"
    assert "relatedEntityName" not in props
    # The name is not lost: it rides in jsonProperties, beside what the producer put there.
    carried = json.loads(props["jsonProperties"])
    assert carried[RELATED_ENTITY_NAME_KEY] == "VVS::OrderStatus"
    assert carried["matched_guid"] == "vvs-guid-1"


def test_s3_a_view_dependency_has_only_a_name_so_it_sends_no_guid_and_still_only_declared_keys():
    """The view analysis names a source table parsed from SQL; RE holds no GUID for it. Nothing is made up."""
    ann = RelationshipAnnotation(summary="View 'v' reads from source table 'orders'", analysis_step="SQLViewAnalysis",
                                 confidence=100, related_entity_name="orders", relationship_type_name="LineageMapping",
                                 explanation="x")
    props = build_annotation_props(ann, "Annotation::test::2")
    assert undeclared(props, RELATIONSHIP_ADVICE_ANNOTATION) == []
    assert "relatedEntityGUID" not in props and "relatedEntityName" not in props
    assert json.loads(props["jsonProperties"]) == {RELATED_ENTITY_NAME_KEY: "orders"}
    assert props["relationshipTypeName"] == "LineageMapping"


def test_s3_an_annotation_with_neither_name_nor_guid_sends_neither():
    ann = RelationshipAnnotation(summary="s", analysis_step="a", confidence=1, relationship_type_name="T")
    props = build_annotation_props(ann, "QN")
    assert undeclared(props, RELATIONSHIP_ADVICE_ANNOTATION) == []
    assert "relatedEntityGUID" not in props and "jsonProperties" not in props


def test_s3_the_old_relationship_body_fails_the_same_check():
    assert undeclared({"relatedEntityName": "E", "relationshipTypeName": "T", "summary": "s"},
                      RELATIONSHIP_ADVICE_ANNOTATION) == ["relatedEntityName"]


def test_s3_the_reader_accepts_both_the_new_and_the_old_stored_forms():
    """An annotation published now reads back its GUID and its name; one stored before (name in neither place, or a
    native relatedEntityName) reads back as it always did."""
    header = {"elementGUID": "g", "type": {"typeName": "RelationshipAdviceAnnotation"}}
    new = _parse_annotation(header, {"relatedEntityGUID": "vvs-guid-1", "relationshipTypeName": "T",
                                     "jsonProperties": json.dumps({RELATED_ENTITY_NAME_KEY: "VVS::OrderStatus"})})
    assert new["subtype_data"]["relatedEntityGUID"] == "vvs-guid-1"
    assert new["subtype_data"]["relatedEntityName"] == "VVS::OrderStatus"
    old = _parse_annotation(header, {"relatedEntityName": "E", "relationshipTypeName": "T"})
    assert old["subtype_data"]["relatedEntityName"] == "E" and "relatedEntityGUID" not in old["subtype_data"]
    bare = _parse_annotation(header, {"relationshipTypeName": "T"})
    assert "relatedEntityName" not in bare["subtype_data"]


def test_s3_the_relationship_type_is_registered_with_the_new_field():
    from resource_explorer.surveyors.survey_report import ANNOTATION_TYPES_REGISTRY

    entry = next(t for t in ANNOTATION_TYPES_REGISTRY if t["type"] == "RelationshipAnnotation")
    assert "related_entity_guid (str)" in entry["properties"]
    assert AnnotationType.RELATIONSHIP.value  # the enum still names it


# ── S4: ValidValueMemberProperties (scripts/create_measure_definitions.py _link_member) ─────────────────────────

def _script():
    path = Path(__file__).resolve().parents[1] / "scripts" / "create_measure_definitions.py"
    spec = importlib.util.spec_from_file_location("create_measure_definitions_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _RecordingClient:
    def __init__(self):
        self.linked = []

    def link_valid_value_definition(self, set_guid, member_guid, body):
        self.linked.append((set_guid, member_guid, body))


def test_s4_the_member_link_body_sends_only_declared_keys():
    client = _RecordingClient()
    _script()._link_member(client, "set-guid", "member-guid", is_default=True)
    ((set_guid, member_guid, body),) = client.linked
    assert (set_guid, member_guid) == ("set-guid", "member-guid")
    assert body["class"] == "NewRelationshipRequestBody"
    props = body["properties"]
    assert props["class"] == "ValidValueMemberProperties" and props["isDefaultValue"] is True
    assert undeclared(props, VALID_VALUE_MEMBER) == []


def test_s4_the_old_member_body_fails_the_same_check():
    old = {"class": "ValidValueMemberProperties", "isDefaultValue": False, "label": "L", "description": ""}
    assert undeclared(old, VALID_VALUE_MEMBER) == ["description", "label"]


def test_s4_a_dry_run_sends_nothing(capsys):
    client = _RecordingClient()
    _script()._link_member(client, "set-guid", "member-guid", is_default=False, dry_run=True)
    assert client.linked == []


@pytest.mark.parametrize("bad_kwargs", [{"label": "x"}])
def test_s4_the_unused_label_parameter_is_gone(bad_kwargs):
    with pytest.raises(TypeError):
        _script()._link_member(_RecordingClient(), "s", "m", is_default=False, **bad_kwargs)
