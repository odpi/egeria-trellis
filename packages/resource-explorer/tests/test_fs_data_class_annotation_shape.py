"""A file system's confirmed data-class match as a DataClassAnnotation, and the shape it is published in:

- the file is named by its DataFile element when Egeria holds one (the annotation is linked to it and carries no
  path), otherwise by its path relative to the file system's root, never an absolute one;
- `jsonProperties` hold the verdict, the conformance and coverage fractions and how the match sampled: never a sampled
  value, never the person who confirmed it;
- no `matchingValues` or `nonMatchingValues`.

The body pyegeria puts on the wire is pinned, and every key is checked against Egeria 6.2's bean. Every Egeria call is a
fake (tests/fs_egeria_fake.py, plus the DataFile look-up and link of the fingerprint tests); synthetic fixtures only.
"""
from __future__ import annotations

import json

from pyegeria.models import NewElementRequestBody

from resource_explorer import fs_review
from tests.egeria_annotation_beans import egeria_keeps
from tests.test_c3_fs_publish_and_curate import _class_run, _walk_with_narratives
from tests.test_files_walk_extensions import registry  # noqa: F401 - fixture reused
from tests.test_fs_physical_status_and_fingerprints import _install_with_data_files

RUN = "2026-11-19T02:00:00"
SECRET_VALUES = ["ann.example@example.com", "bob.example@example.com"]


def _match(file="data/people.csv", column="email"):
    """A stored match row as the matcher keeps it, sampled values included: none of them may leave."""
    return {"file_path": file, "column": column, "verdict": "matched", "established": True,
            "matched_qualified_name": "DataClass::Email Address", "matched_display_name": "Email Address",
            "matched_guid": "dc-1", "confidence": 90, "privacy_relevant": True,
            "sampled_conformance": 0.95, "value_coverage": 0.9,
            "unmatched_values": SECRET_VALUES[:1], "proposed_values": SECRET_VALUES[1:],
            "evidence": [f"value {SECRET_VALUES[0]} did not conform"],
            "sample": {"strategy": "head", "sample_rows": 200, "total_rows": 1000, "sampled_at": "2026-11-19T01:59:00",
                       "envelope": "head 200 of 1,000 rows"}}


def _confirm(registry, tmp_path, *matches, author="pat.example"):
    _walk_with_narratives(registry, tmp_path, [])
    _class_run(registry, list(matches or [_match()]), ran_at=RUN)
    for m in matches or [_match()]:
        key = f"{m['file_path']}::{m['column']}::DataClass::Email Address"
        fs_review.save_verdict(registry, "walkme", kind=fs_review.KIND_CLASS, key=key, verdict="confirm", author=author)


def _publish(registry):
    from resource_explorer.surveyors.filesystem.egeria_filesystem_surveyor import EgeriaFileSystemSurveyor

    run, confirmed = fs_review.confirmed_classes(registry, "walkme")
    return EgeriaFileSystemSurveyor().publish_confirmed_data_classes(registry.get_filesystem("walkme"), run, confirmed,
                                                                     registry)


def _only_body(egeria) -> dict:
    (ann,) = egeria.annotations.values()
    return ann["body"]


def test_with_a_data_file_the_annotation_is_linked_to_it_and_carries_no_path(registry, tmp_path, monkeypatch):
    _confirm(registry, tmp_path)
    egeria = _install_with_data_files(monkeypatch, {"/x/walkme/data/people.csv": "df-people"})
    proof = _publish(registry)
    body = _only_body(egeria)
    props = body["properties"]
    assert props["class"] == "DataClassAnnotationProperties" and props["candidateDataClassGUIDs"] == ["dc-1"]
    assert props["summary"] == "column email matches the data class Email Address"
    assert props["qualifiedName"].endswith("::data_class_match::df-people › email")
    held = json.loads(props["jsonProperties"])
    assert "file" not in held
    sent = json.dumps(body) + json.dumps(egeria.link_bodies)
    assert "people.csv" not in sent and "/x/walkme" not in sent
    assert egeria.links == [(next(iter(egeria.annotations.values()))["guid"], "df-people")]
    assert proof["attached_to_data_files"] == 1 and proof["links"]["linked"] == 1


def test_without_a_data_file_the_file_is_named_relative_to_the_root(registry, tmp_path, monkeypatch):
    _confirm(registry, tmp_path)
    egeria = _install_with_data_files(monkeypatch, {})
    proof = _publish(registry)
    props = _only_body(egeria)["properties"]
    assert json.loads(props["jsonProperties"])["file"] == "data/people.csv"
    assert props["summary"] == "data/people.csv › email matches the data class Email Address"
    assert "/x/walkme" not in json.dumps(props)
    assert egeria.links == [] and proof["attached_to_data_files"] == 0


def test_the_fractions_and_the_sampling_go_and_no_value_and_no_person_does(registry, tmp_path, monkeypatch):
    _confirm(registry, tmp_path, author="pat.example")
    egeria = _install_with_data_files(monkeypatch, {"/x/walkme/data/people.csv": "df-people"})
    _publish(registry)
    body = _only_body(egeria)
    held = json.loads(body["properties"]["jsonProperties"])
    assert held["matchVerdict"] == "matched"
    assert held["sampledConformance"] == 0.95 and held["valueCoverage"] == 0.9
    assert held["sample"] == {"strategy": "head", "sampleRows": 200, "totalRows": 1000, "sampledAt": "2026-11-19T01:59:00"}
    assert held["matchRun"] == RUN and held["confirmedAt"] and held["column"] == "email"
    sent = json.dumps(body)
    assert "confirmedBy" not in sent and "pat.example" not in sent
    for value in SECRET_VALUES:
        assert value not in sent
    for field in ("matchingValues", "nonMatchingValues", "specification", "dataType"):
        assert field not in body["properties"]


def test_egeria_keeps_every_key_and_the_body_is_what_pyegeria_sends(registry, tmp_path, monkeypatch):
    _confirm(registry, tmp_path)
    egeria = _install_with_data_files(monkeypatch, {"/x/walkme/data/people.csv": "df-people"})
    _publish(registry)
    body = _only_body(egeria)
    assert egeria_keeps(body["properties"])[1] == []
    wire = NewElementRequestBody.model_validate(body).model_dump(by_alias=True, exclude_none=True)
    held = json.loads(body["properties"]["jsonProperties"])
    assert wire == {
        "class": "NewElementRequestBody", "anchorGUID": body["parentGUID"], "isOwnAnchor": False,
        "parentGUID": body["parentGUID"], "parentRelationshipTypeName": "ReportedAnnotation",
        "forLineage": False, "forDuplicateProcessing": False,
        "properties": {
            "class": "DataClassAnnotationProperties",
            "qualifiedName": f"Annotation::FileSystem::walkme::class_match::{RUN}::data_class_match::df-people › email",
            # A finding: its check and item, no run (one measure, one history), so a later match run updates it.
            "annotationSubject": "data_class_match::df-people › email",
            "measurementTime": body["properties"]["measurementTime"],
            "annotationType": "DataClassMatch", "summary": "column email matches the data class Email Address",
            "analysisStep": "data_class_match", "confidence": 90,
            "explanation": f"Confirmed on {held['confirmedAt']} from Resource Explorer's match run {RUN}.",
            "jsonProperties": body["properties"]["jsonProperties"],
            "candidateDataClassGUIDs": ["dc-1"]}}
    assert list(held) == ["column", "dataClass", "matchVerdict", "sampledConformance", "valueCoverage", "sample",
                          "confirmedAt", "matchRun"]


def test_a_second_press_creates_nothing_and_links_nothing_again(registry, tmp_path, monkeypatch):
    _confirm(registry, tmp_path)
    egeria = _install_with_data_files(monkeypatch, {"/x/walkme/data/people.csv": "df-people"})
    _publish(registry)
    again = _publish(registry)
    assert again["nothing_new"] is True and len(egeria.annotation_creates) == 1 and len(egeria.report_creates) == 1
    assert again["links"]["already_linked"] == 1 and len(egeria.links) == 1


def test_an_absolute_path_is_never_sent(registry, tmp_path, monkeypatch):
    _confirm(registry, tmp_path, _match(file="/srv/data/people.csv"))
    egeria = _install_with_data_files(monkeypatch, {})
    proof = _publish(registry)
    assert egeria.annotation_creates == [] and proof["sent"] == 0
    assert proof["not_sent"][0]["why"] == "the file's path is not relative to the file system's root"


def test_a_file_whose_data_file_could_not_be_looked_up_is_not_sent_blind(registry, tmp_path, monkeypatch):
    from resource_explorer.surveyors.filesystem import egeria_filesystem_surveyor as mod

    _confirm(registry, tmp_path)
    egeria = _install_with_data_files(monkeypatch, {})
    base = mod.EgeriaFileSystemSurveyor

    class Unreadable(base):
        def _find_element_guid(self, name, type_name=None, *, qualified_name=False):
            if type_name == base.DATA_FILE_TYPE and not qualified_name:
                raise mod.EgeriaFileSystemSurveyorError("the look-up timed out")
            return super()._find_element_guid(name, type_name, qualified_name=qualified_name)

    monkeypatch.setattr(mod, "EgeriaFileSystemSurveyor", Unreadable)
    proof = _publish(registry)
    assert egeria.annotation_creates == [] and egeria.report_creates == []
    assert proof["not_sent"][0]["why"] == "the file's data-file entry in Egeria could not be looked up"


def test_the_docstring_states_the_published_shape():
    from resource_explorer.surveyors.filesystem.egeria_filesystem_surveyor import EgeriaFileSystemSurveyor

    doc = EgeriaFileSystemSurveyor.publish_confirmed_data_classes.__doc__
    assert "PROPOSED SHAPE" not in doc and "never the person who confirmed it" in doc


def test_a_match_published_under_its_path_is_not_created_again_when_its_data_file_appears(registry, tmp_path, monkeypatch):
    """Published while the file had no DataFile, then the file is cataloged: the next press creates nothing, links
    nothing, removes nothing, and says so."""
    _confirm(registry, tmp_path)
    data_files: dict[str, str] = {}
    egeria = _install_with_data_files(monkeypatch, data_files)
    first = _publish(registry)
    assert first["added"] == 1 and first["published_under_path"] == 0 and first["words"] == ""

    data_files["/x/walkme/data/people.csv"] = "df-people"       # the file is cataloged after the first press
    again = _publish(registry)
    assert len(egeria.annotation_creates) == 1 and egeria.links == []
    assert again["added"] == 0 and again["nothing_new"] is True and again["published_under_path"] == 1
    assert again["words"] == "1 match was published before its data file was cataloged; it stays under its path"
    assert again["annotations"][0]["why"] == "published before its data file was cataloged; it stays under its path"
    (ann,) = egeria.annotations.values()
    assert json.loads(ann["body"]["properties"]["jsonProperties"])["file"] == "data/people.csv"   # the old one stands
