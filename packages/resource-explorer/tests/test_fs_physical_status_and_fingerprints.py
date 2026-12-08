"""A file system's activity as Egeria's ResourcePhysicalStatusAnnotation, and its walk's content hashes as
FingerprintAnnotations attached to their data files.

Three kinds of test, for each type:
- the body pyegeria puts on the wire, pinned (as the U1 test pins its update body), so a pyegeria change that alters it
  fails here first;
- strict keys: what Egeria 6.2's bean keeps (tests/egeria_annotation_beans.py), so a field Egeria would drop without a
  word fails here; and the two older producers of each type (`db_resilience`, the schema fingerprint) keep their bytes;
- the publish itself through the real publisher over a fake Egeria boundary (tests/fs_egeria_fake.py): resumable (a
  second press creates nothing), the stale-hash refusal, the object-store checksum refusal, the per-press cap, and no
  path in anything sent.

Synthetic fixtures throughout; nothing contacts Egeria, nothing is written to the shared registry.
"""
from __future__ import annotations

import json

import pytest
from pyegeria.models import NewElementRequestBody

from resource_explorer import publish_table as pt
from resource_explorer.surveyors.annotation_props import build_annotation_body, build_annotation_props
from resource_explorer.surveyors.filesystem import walk_fingerprints as wf
from resource_explorer.surveyors.filesystem.walk_derived import REPORT_ANNOTATION_TYPES, physical_status
from resource_explorer.surveyors.survey_report import (FingerprintAnnotation, ResourcePhysicalStatusAnnotation,
                                                       epoch_ms)
from tests.egeria_annotation_beans import egeria_keeps
from tests.fs_egeria_fake import FakeEgeria, install
from tests.library_step_install import install_steps  # noqa: F401 - the fixture
from tests.test_files_walk_extensions import _register, registry  # noqa: F401 - fixtures reused

WALK = "2026-11-19T02:13:07"
UPDATED = "2026-11-17T00:00:00"


def _wire(ann, qn="Annotation::FileSystem::demo::x") -> dict:
    """What pyegeria 6.3.7 sends for `DataDiscovery.create_annotation(body)`: the body validated into its
    NewElementRequestBody and dumped, as its request path does."""
    body = build_annotation_body(ann, qn, "report-guid")
    return NewElementRequestBody.model_validate(body).model_dump(by_alias=True, exclude_none=True)


def _activity(**kw) -> ResourcePhysicalStatusAnnotation:
    return ResourcePhysicalStatusAnnotation(
        summary="2 files: 1 hot, 1 warm, 0 cold", analysis_step="fs_activity", annotation_type_name="File Activity",
        check_name="fs_activity", item_key="demo", resource_update_time=epoch_ms(UPDATED),
        resource_properties={"Cold Files": "0", "Bytes Walked": "3000000000"},
        additional_properties={"surveyor": "Resource Explorer", "derivedFromWalk": WALK}, **kw)


# ── File activity: ResourcePhysicalStatusAnnotation ────────────────────────────────────────────────────────────────────────

def test_dates_are_sent_as_epoch_milliseconds():
    assert epoch_ms(UPDATED) == 1794873600000
    assert epoch_ms("2026-11-17T01:00:00+01:00") == 1794873600000
    assert epoch_ms("not a time") is None and epoch_ms(None) is None


def test_the_physical_status_body_is_what_pyegeria_puts_on_the_wire():
    wire = _wire(_activity())
    assert wire == {
        "class": "NewElementRequestBody",
        "anchorGUID": "report-guid", "isOwnAnchor": False,
        "parentGUID": "report-guid", "parentRelationshipTypeName": "ReportedAnnotation",
        "forLineage": False, "forDuplicateProcessing": False,
        "properties": {
            "class": "ResourcePhysicalStatusAnnotationProperties",
            "qualifiedName": "Annotation::FileSystem::demo::x", "annotationSubject": "Annotation::FileSystem::demo::x",
            "annotationType": "File Activity", "summary": "2 files: 1 hot, 1 warm, 0 cold",
            "analysisStep": "fs_activity", "confidence": 100,
            "resourceUpdateTime": 1794873600000,
            "resourceProperties": {"Cold Files": "0", "Bytes Walked": "3000000000"},
            "additionalProperties": {"surveyor": "Resource Explorer", "derivedFromWalk": WALK}},
    }


def test_egeria_keeps_every_physical_status_field_and_no_size_is_sent():
    props = build_annotation_props(_activity(resource_last_accessed_time=epoch_ms(UPDATED)), "qn")
    kept, dropped = egeria_keeps(props)
    assert dropped == [] and kept == props
    assert "size" not in props and "resourceCreateTime" not in props and "encodingType" not in props
    assert props["resourceLastAccessedTime"] == 1794873600000


def test_a_date_that_is_not_epoch_milliseconds_is_refused_not_sent():
    with pytest.raises(TypeError, match="epoch milliseconds"):
        build_annotation_props(_activity().__class__(summary="s", analysis_step="a", resource_update_time=UPDATED), "q")


def test_db_resilience_keeps_its_bytes():
    """`postgres_operations`' finding sets none of the new fields: its properties are exactly what they were."""
    ann = ResourcePhysicalStatusAnnotation(
        summary="Standalone", analysis_step="DatabaseOperations", confidence=100, explanation="MIXED analysis",
        physical_properties={"role": "standalone", "replica_count": 0, "replicas": [], "last_backup_date": None})
    assert build_annotation_props(ann, "qn") == {
        "class": "ResourcePhysicalStatusAnnotationProperties", "qualifiedName": "qn", "annotationSubject": "qn",
        "annotationType": "ResourcePhysicalStatusAnnotation", "summary": "Standalone",
        "analysisStep": "DatabaseOperations", "confidence": 100, "explanation": "MIXED analysis",
        "additionalProperties": {"role": "standalone", "replica_count": "0", "replicas": "[]",
                                 "last_backup_date": "None"}}


def test_the_walk_report_carries_a_physical_status_result_with_its_dates_and_counts():
    assert "ResourcePhysicalStatusAnnotation" in REPORT_ANNOTATION_TYPES
    values = {"asOf": WALK, "Hot Files": 1, "Cold Files": "0", "Bytes Walked": 3000000000, "Newest Modified": UPDATED,
              "basis": "each file's modified time"}
    ann = physical_status(values, {"Newest Modified": "resourceUpdateTime"}, {"surveyor": "Resource Explorer"},
                          summary="s", analysis_step="fs_activity", check_name="fs_activity", item_key="demo")
    assert ann.resource_update_time == 1794873600000 and ann.resource_last_accessed_time is None
    assert ann.resource_properties == {"Hot Files": "1", "Cold Files": "0", "Bytes Walked": "3000000000"}
    assert ann.additional_properties == {"surveyor": "Resource Explorer", "asOf": WALK, "basis": "each file's modified time"}
    assert egeria_keeps(build_annotation_props(ann, "qn"))[1] == []


def _activity_row(measure: str, mapped: dict):
    import importlib

    manifest = importlib.import_module("fs_activity.manifest").MANIFEST
    m = next(x for x in manifest.declaration.measures if x.name == measure)
    return {"analysis_id": manifest.name, "analysis": manifest.display_name, "measure": m.name,
            "locator": f"{manifest.name}/{m.name}", "unit": "files not modified for more than 365 days (cold)",
            "value_field": m.value_field, "value": 4, "value_words": "4", "as_of": WALK, "scope": "resource",
            "confidence": {"form": "measured"}, "writes_as": pt.writes_as(m, "measured"), "mapped": mapped}


@pytest.mark.parametrize("measure,newest,field", [("fs_activity", "Newest Modified", "resourceUpdateTime"),
                                                  ("fs_access_activity", "Newest Access", "resourceLastAccessedTime")])
def test_a_chosen_activity_row_writes_as_physical_status(measure, newest, field, install_steps):
    install_steps("fs_activity")
    assert "ResourcePhysicalStatusAnnotation" in pt.NATIVE_WRITABLE
    row = _activity_row(measure, {newest: UPDATED, "Bytes Walked": 3000000000, "Files Walked": 12})
    assert row["writes_as"]["type"] == "ResourcePhysicalStatusAnnotation" and row["writes_as"]["writable"] is True
    ann = pt.annotation_for(row)
    assert isinstance(ann, ResourcePhysicalStatusAnnotation)
    props = build_annotation_props(ann, "qn")
    assert props[field] == 1794873600000
    assert props["resourceProperties"] == {"Cold Files": "4", "unit": row["unit"], "Bytes Walked": "3000000000",
                                           "Files Walked": "12"}
    assert props["additionalProperties"]["declaredRoute"] == "native" and "size" not in props
    assert egeria_keeps(props)[1] == []


@pytest.mark.usefixtures("signed_in_caller")
def test_a_chosen_activity_row_rides_in_the_walk_report_once(install_steps, monkeypatch, tmp_path, registry):
    """Resumable: the chosen row goes in with the walk's report, and a second press creates nothing."""
    from tests.test_c3_fs_publish_and_curate import _chosen, _egeria_led
    from tests.test_files_walk_extensions import api as _api  # noqa: F401

    install_steps("fs_activity")
    from fastapi.testclient import TestClient

    from resource_explorer.auth import create_access_token
    from resource_explorer.web.app import app
    from tests.zone_fakes import open_access

    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **k: setattr(self, "__dict__", registry.__dict__) or None)
    open_access(monkeypatch, caller_if_none="walkext-tester")
    client = TestClient(app)
    headers = {"Authorization": "Bearer " + create_access_token(user_id="walkext-tester", egeria_token="tok")}
    egeria = install(monkeypatch, FakeEgeria())
    _chosen(monkeypatch, [_activity_row("fs_activity", {"Newest Modified": UPDATED})])
    _egeria_led(client, headers, registry, tmp_path)

    first = client.post("/api/filesystems/walkme/walk-extensions/publish", headers=headers)
    assert first.status_code == 200 and first.json()["declared_measures"]["sent"] == 1
    sent = [a for a in egeria.annotations.values() if a["type"] == "ResourcePhysicalStatusAnnotationProperties"]
    assert len(sent) == 1 and sent[0]["body"]["properties"]["resourceUpdateTime"] == 1794873600000
    made = len(egeria.annotation_creates)
    again = client.post("/api/filesystems/walkme/walk-extensions/publish", headers=headers)
    assert again.status_code == 200 and again.json()["nothing_new"] is True
    assert len(egeria.annotation_creates) == made


# ── Content hashes: FingerprintAnnotation ──────────────────────────────────────────────────────────────────────────────────

DIGEST = "ab" * 32


def _fingerprint() -> FingerprintAnnotation:
    return FingerprintAnnotation(
        summary="SHA-256 fingerprint of a data file's content", analysis_step="content_hash",
        annotation_type_name="Content Fingerprint", check_name="content_hash", item_key="datafile-guid",
        fingerprint=DIGEST, fingerprint_algorithm="SHA-256", explanation=wf.BASIS,
        additional_properties={"surveyor": "Resource Explorer", "derivedFromWalk": WALK, "hashAsOf": WALK})


def test_the_fingerprint_body_is_what_pyegeria_puts_on_the_wire():
    assert _wire(_fingerprint()) == {
        "class": "NewElementRequestBody",
        "anchorGUID": "report-guid", "isOwnAnchor": False,
        "parentGUID": "report-guid", "parentRelationshipTypeName": "ReportedAnnotation",
        "forLineage": False, "forDuplicateProcessing": False,
        "properties": {
            "class": "FingerprintAnnotationProperties",
            "qualifiedName": "Annotation::FileSystem::demo::x", "annotationSubject": "Annotation::FileSystem::demo::x",
            "annotationType": "Content Fingerprint", "summary": "SHA-256 fingerprint of a data file's content",
            "analysisStep": "content_hash", "confidence": 100, "explanation": wf.BASIS,
            "fingerprint": DIGEST, "fingerprintAlgorithm": "SHA-256",
            "additionalProperties": {"surveyor": "Resource Explorer", "derivedFromWalk": WALK, "hashAsOf": WALK}},
    }


def test_egeria_keeps_every_fingerprint_field_and_no_hash_is_sent():
    props = build_annotation_props(_fingerprint(), "qn")
    assert egeria_keeps(props)[1] == []
    assert "hash" not in props and "hashAlgorithm" not in props


def test_the_schema_fingerprint_keeps_its_bytes():
    ann = FingerprintAnnotation(summary="Schema fingerprint", analysis_step="db_derived", annotation_type_name="db_fingerprint",
                                confidence=90, fingerprint_properties={"digest": "abc", "tableCount": 3})
    assert build_annotation_props(ann, "qn") == {
        "class": "FingerprintAnnotationProperties", "qualifiedName": "qn", "annotationSubject": "qn", "annotationType": "db_fingerprint",
        "summary": "Schema fingerprint", "analysisStep": "db_derived", "confidence": 90,
        "additionalProperties": {"digest": "abc", "tableCount": "3"}}


def _hashed(path, digest=DIGEST, *, modified="2026-11-01T00:00:00", state="hashed"):
    return {"file_path": path, "folder_path": path.rpartition("/")[0], "folder_depth": path.count("/"),
            "size_bytes": 10, "modified_at": modified, "accessed_at": None, "owner_name": "o", "group_name": "g",
            "mode_octal": "0644", "world_readable": 1, "content_hash": digest, "hash_state": state}


def _walk(registry, tmp_path, rows, *, algorithm="SHA-256", canonical="/x/walkme"):
    root = tmp_path / "walkme"
    root.mkdir(exist_ok=True)
    _register(registry, root, canonical=canonical)
    registry.add_filesystem_walk_files("walkme", WALK, rows)
    registry.add_filesystem_survey(fs_slug="walkme", surveyed_at=WALK, egeria_report_guid="", source="re-walk",
                                   survey_data={"surveyed_at": WALK,
                                                "walk_extensions": {"run_id": WALK, "hashing": {"algorithm": algorithm}}})


def test_only_a_fresh_sha256_of_a_data_file_is_a_candidate(registry, tmp_path):
    _walk(registry, tmp_path, [
        _hashed("data/a.csv"),
        _hashed("data/b.parquet", "cd" * 32),
        _hashed("data/s3.csv", "etag:0123456789abcdef0123456789abcdef"),
        _hashed("data/late.csv", modified="2026-11-19T03:00:00"),       # modified after the walk: hash older than file
        _hashed("notes/readme.md"),                                       # not a data file
        _hashed("data/big.csv", "", state="over_limit"),                  # never hashed: not a candidate, not counted
    ])
    got = wf.candidates(registry, "walkme")
    assert got["run_id"] == WALK and got["state"] == "read"
    assert got["files"] == [{"path": "data/a.csv", "fingerprint": DIGEST}, {"path": "data/b.parquet", "fingerprint": "cd" * 32}]
    assert got["refused"] == {wf.NOT_SHA256: 1, wf.STALE: 1, wf.NOT_DATA_FILE: 1}


def test_a_walk_that_recorded_another_algorithm_sends_nothing(registry, tmp_path):
    from resource_explorer.surveyors.filesystem.walk_extensions import ETAG_ALGORITHM

    _walk(registry, tmp_path, [_hashed("data/a.csv")], algorithm=ETAG_ALGORITHM)
    got = wf.candidates(registry, "walkme")
    assert got["files"] == [] and got["refused"] == {wf.NOT_SHA256: 1}


def test_no_walk_is_said_as_no_walk(registry, tmp_path):
    _register(registry, tmp_path)
    assert wf.candidates(registry, "walkme")["state"] == "no_walk"


class _Expert:
    """`get_related_metadata_elements` over the fake's links, as `egeria_link_once.existing_links` reads it."""

    def __init__(self, links: list):
        self.links = links

    def get_related_metadata_elements(self, guid, rel, body, starting_at_end=0, start_from=0, page_size=500):
        found = [{"relatedElement": {"elementHeader": {"guid": far}}} for a, far in self.links if a == guid]
        return found if found and start_from == 0 else "No elements found"


def _install_with_data_files(monkeypatch, data_files: dict[str, str]) -> FakeEgeria:
    """The C3 fake plus the two things a fingerprint publish adds: the DataFile look-up by path and the link."""
    from resource_explorer.surveyors.filesystem import egeria_filesystem_surveyor as mod

    egeria = install(monkeypatch, FakeEgeria())
    egeria.links = []
    egeria.lookups = []
    base = mod.EgeriaFileSystemSurveyor

    class _Discovery:
        create_annotation = staticmethod(egeria.create_annotation)

        @staticmethod
        def link_annotation_to_described_element(ann_guid, element_guid, body=None):
            if getattr(egeria, "fail_links", 0):
                egeria.fail_links -= 1
                raise RuntimeError("Egeria went away")
            egeria.links.append((ann_guid, element_guid))
            egeria.link_bodies = [*getattr(egeria, "link_bodies", []), body]
            return f"rel-{len(egeria.links)}"

    class WithFiles(base):
        def __init__(self, **kw):
            super().__init__(**kw)
            self._discovery = _Discovery()

        def _find_element_guid(self, name, type_name=None, *, qualified_name=False):
            if type_name == base.DATA_FILE_TYPE and not qualified_name:
                egeria.lookups.append(name)
                return data_files.get(name, "")
            return super()._find_element_guid(name, type_name, qualified_name=qualified_name)

        def _metadata_expert_client(self):
            return _Expert(egeria.links)

    monkeypatch.setattr(mod, "EgeriaFileSystemSurveyor", WithFiles)
    return egeria


def _publish(registry, **kw):
    from resource_explorer.surveyors.filesystem.egeria_filesystem_surveyor import EgeriaFileSystemSurveyor

    return EgeriaFileSystemSurveyor().publish_fingerprints(registry.get_filesystem("walkme"), registry, **kw)


def test_a_fingerprint_is_attached_to_its_data_file_and_carries_no_path(registry, tmp_path, monkeypatch):
    _walk(registry, tmp_path, [_hashed("data/a.csv"), _hashed("data/b.csv", "cd" * 32)])
    egeria = _install_with_data_files(monkeypatch, {"/x/walkme/data/a.csv": "df-a"})
    proof = _publish(registry)

    assert egeria.lookups == ["/x/walkme/data/a.csv", "/x/walkme/data/b.csv"]
    assert len(egeria.report_creates) == 1 and egeria.report_creates[0].endswith(f"::fingerprints::{WALK}")
    assert len(egeria.annotation_creates) == 1
    (qn, ann), = egeria.annotations.items()
    props = ann["body"]["properties"]
    assert props["class"] == "FingerprintAnnotationProperties"
    assert props["fingerprint"] == DIGEST and props["fingerprintAlgorithm"] == "SHA-256"
    assert qn.endswith("::content_hash::df-a")
    sent = json.dumps(ann["body"]) + json.dumps(egeria.link_bodies)
    assert "a.csv" not in sent and "/x/walkme" not in sent and "data/" not in sent
    assert egeria.links == [(ann["guid"], "df-a")]
    assert ann["described"] == "df-a"     # describedElementGUID (odpi/egeria #9499): the fingerprint describes the file
    assert proof["added"] == 1 and proof["links"]["linked"] == 1
    assert proof["not_sent"] == {wf.NO_DATA_FILE: 1}
    assert "1 hashed data file has no data-file entry in Egeria; only data files are cataloged" in proof["words"]


def test_a_second_press_creates_nothing_and_links_nothing_again(registry, tmp_path, monkeypatch):
    _walk(registry, tmp_path, [_hashed("data/a.csv")])
    egeria = _install_with_data_files(monkeypatch, {"/x/walkme/data/a.csv": "df-a"})
    _publish(registry)
    again = _publish(registry)
    assert len(egeria.annotation_creates) == 1 and len(egeria.report_creates) == 1 and len(egeria.links) == 1
    assert again["nothing_new"] is True and again["added"] == 0 and again["already_in_egeria"] == 1
    assert again["links"] == {"linked": 0, "already_linked": 1, "not_checked": 0, "failed": 0}


def test_a_link_that_failed_is_made_by_the_next_press_and_nothing_is_created_twice(registry, tmp_path, monkeypatch):
    """A press interrupted between the create and its link leaves the annotation unlinked; the next press links it
    exactly once and creates nothing."""
    _walk(registry, tmp_path, [_hashed("data/a.csv")])
    egeria = _install_with_data_files(monkeypatch, {"/x/walkme/data/a.csv": "df-a"})
    egeria.fail_links = 1
    first = _publish(registry)
    assert first["added"] == 1 and first["links"]["failed"] == 1 and egeria.links == []
    second = _publish(registry)
    (ann,) = egeria.annotations.values()
    assert len(egeria.annotation_creates) == 1 and second["added"] == 0 and second["nothing_new"] is True
    assert second["links"]["linked"] == 1 and egeria.links == [(ann["guid"], "df-a")]
    third = _publish(registry)
    assert third["links"]["already_linked"] == 1 and len(egeria.links) == 1 and len(egeria.annotation_creates) == 1


def test_a_stale_hash_is_refused_and_counted(registry, tmp_path, monkeypatch):
    _walk(registry, tmp_path, [_hashed("data/a.csv", modified="2026-11-20T00:00:00")])
    egeria = _install_with_data_files(monkeypatch, {"/x/walkme/data/a.csv": "df-a"})
    proof = _publish(registry)
    assert egeria.annotation_creates == [] and egeria.report_creates == [] and egeria.lookups == []
    assert proof["not_sent"] == {wf.STALE: 1} and "1 not sent: hash older than the file" in proof["words"]


def test_a_press_creates_at_most_its_limit_and_the_next_press_continues(registry, tmp_path, monkeypatch):
    rows = [_hashed(f"data/f{i}.csv", f"{i:02x}" * 32) for i in range(3)]
    _walk(registry, tmp_path, rows)
    egeria = _install_with_data_files(monkeypatch, {f"/x/walkme/data/f{i}.csv": f"df-{i}" for i in range(3)})
    first = _publish(registry, limit=2)
    # The Egeria look-ups stop at the files this press creates: the third file is counted, not looked up.
    assert len(egeria.annotation_creates) == 2 and first["not_sent"] == {wf.NOT_LOOKED: 1}
    assert first["not_looked_at"] == 1 and "/x/walkme/data/f2.csv" not in egeria.lookups
    assert "1 not sent: not looked at this press" in first["words"]
    egeria.lookups.clear()
    second = _publish(registry, limit=2)
    assert len(egeria.annotation_creates) == 3 and second["added"] == 1 and second["already_in_egeria"] == 2
    assert wf.NOT_LOOKED not in second["not_sent"] and len(egeria.links) == 3
    assert wf.MAX_PER_PRESS == 1000


def test_lookups_are_bounded_to_the_files_this_press_creates(registry, tmp_path, monkeypatch):
    rows = [_hashed(f"data/f{i}.csv", f"{i:02x}" * 32) for i in range(10)]
    _walk(registry, tmp_path, rows)
    egeria = _install_with_data_files(monkeypatch, {f"/x/walkme/data/f{i}.csv": f"df-{i}" for i in range(10)})
    out = _publish(registry, limit=3)
    data_file_lookups = [n for n in egeria.lookups if n.startswith("/x/walkme/data/")]
    assert len(data_file_lookups) == 3 and out["added"] == 3 and out["not_sent"] == {wf.NOT_LOOKED: 7}


@pytest.mark.usefixtures("signed_in_caller")
def test_the_route_publishes_and_a_second_press_says_nothing_new(registry, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from resource_explorer.auth import create_access_token
    from resource_explorer.web.app import app
    from tests.zone_fakes import open_access

    _walk(registry, tmp_path, [_hashed("data/a.csv")])
    egeria = _install_with_data_files(monkeypatch, {"/x/walkme/data/a.csv": "df-a"})
    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **k: setattr(self, "__dict__", registry.__dict__) or None)
    open_access(monkeypatch, caller_if_none="walkext-tester")
    client = TestClient(app)
    headers = {"Authorization": "Bearer " + create_access_token(user_id="walkext-tester", egeria_token="tok")}
    first = client.post("/api/filesystems/walkme/walk-extensions/publish-fingerprints", headers=headers)
    assert first.status_code == 200, first.text
    assert first.json()["added"] == 1
    second = client.post("/api/filesystems/walkme/walk-extensions/publish-fingerprints", headers=headers)
    assert second.status_code == 200 and second.json()["nothing_new"] is True and len(egeria.annotation_creates) == 1
