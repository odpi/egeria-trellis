"""One measure, one history: every annotation RE publishes carries an annotationSubject by its kind.

odpi/egeria #9500 (b66fa79c) updates an annotation that describes the same element with the same type, annotationType
and annotationSubject, instead of creating another (AnnotationHandler.java, `annotationMatches` lines 838-858,
`addAnnotationToReport` lines 540-675). The project owner ruled on 2026-12-08 that RE names its annotations as Egeria's
own surveys do: a MEASURE by the path of what it measures, a FINDING by its check and item, an EVENT by its run. So a
re-survey, by RE or by Egeria, is a new version of the same annotation, and two findings never share one.
`EgeriaReuse` below is that matching rule, so these tests show what Egeria holds, not only what RE sends.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from resource_explorer import egeria_outbox
from resource_explorer.surveyors.annotation_props import (
    ANNOTATION_SUBJECT_KEY,
    EGERIA_FOLDER_MEASURES,
    EVENT,
    FINDING,
    MEASURE,
    MEASUREMENT_SCOPE_KEY,
    MEASUREMENT_STATE_KEY,
    MEASUREMENT_TIME_KEY,
    NEW_IN_9500_KEYS,
    SUBJECT_KINDS,
    build_annotation_body,
    build_annotation_props,
    create_annotation_in_egeria,
    egeria_date,
    ensure_annotation_subject,
    match_read_back,
    publish_annotations,
    subject_from_qualified_name,
    subject_kind,
)
from resource_explorer.surveyors.survey_report import (
    AnnotationType,
    DataClassAnnotation,
    ResourceMeasureAnnotation,
    ResourceProfileAnnotation,
    SchemaAnalysisAnnotation,
    annotation_qualified_name,
)


class EgeriaReuse:
    """A Data Discovery fake that keeps annotations the way Egeria #9500 does: one per (described element, type,
    annotationType, annotationSubject), later creates merged into it (`annotationMatches`). With no exact match, a
    create that carries a subject adopts one held annotation of the same element, type and annotationType that has
    NO subject, and merges over it (`addAnnotationToReport` lines 562-574). Each annotation keeps a version: 1 when
    created, one more for each merge, as Egeria's update does; `get_annotation_by_guid` reads it back."""

    def __init__(self, *, takes_subject: bool = True):
        self.held: dict[tuple, dict] = {}
        self.calls: list[dict] = []
        self.takes_subject = takes_subject

    def hold(self, element: str, props: dict) -> str:
        """An annotation already there (an older survey's), at version 1."""
        guid = f"g{len(self.held) + 1}"
        key = (element, props["class"], props.get("annotationType"), props.get(ANNOTATION_SUBJECT_KEY))
        self.held[key] = {"guid": guid, "properties": dict(props), "version": 1}
        return guid

    def create_annotation(self, body, described_element_guid=None):
        self.calls.append(body)
        props = dict(body["properties"])
        if not self.takes_subject and ANNOTATION_SUBJECT_KEY in props:
            raise RuntimeError("OPEN-METADATA-400-028 The properties for DataClassAnnotationProperties contain "
                               "unrecognized property names")
        element = described_element_guid or body.get("parentGUID")
        key = (element, props["class"], props.get("annotationType"), props.get(ANNOTATION_SUBJECT_KEY))
        if key not in self.held and props.get(ANNOTATION_SUBJECT_KEY) is not None:
            adoptable = (element, props["class"], props.get("annotationType"), None)
            if adoptable in self.held:
                self.held[key] = self.held.pop(adoptable)
        if key in self.held:
            self.held[key]["properties"].update(props)
            self.held[key]["version"] += 1
            return self.held[key]["guid"]
        guid = f"g{len(self.held) + 1}"
        self.held[key] = {"guid": guid, "properties": props, "version": 1}
        return guid

    def get_annotation_by_guid(self, guid, **kw):
        held = next(h for h in self.held.values() if h["guid"] == guid)
        return {"elementHeader": {"guid": guid, "versions": {"version": held["version"]}},
                "properties": held["properties"]}


def _column_match(file: str, column: str) -> DataClassAnnotation:
    return DataClassAnnotation(summary=f"{file} {column}: Email Address", analysis_step="data_class_match",
                               check_name="data_class", item_key=f"{file} › {column}",
                               candidate_data_class_names=["Email Address"])


def _publish(egeria: EgeriaReuse, prefix: str, annotations: list, outcome: dict | None = None) -> list:
    return publish_annotations(egeria, lambda qn: "", annotations, "report-1", prefix, outcome=outcome)


#: RE's qualifiedName prefixes: a file system's survey and a second survey of it.
RUN1 = "Annotation::FileSystem::trial::2026-12-08T03:14:26"
RUN2 = "Annotation::FileSystem::trial::2026-12-09T03:14:26"
#: The surveyed folder's full path, as Egeria's folder survey writes it as the subject (FolderSurveyService :1903).
FOLDER = "/data/trial-share"


def _subject(ann, prefix: str = RUN1, index: int = 0) -> str:
    return build_annotation_props(ann, annotation_qualified_name(prefix, index, ann))[ANNOTATION_SUBJECT_KEY]


def _measure(check: str, item: str = "", **kw) -> ResourceMeasureAnnotation:
    return ResourceMeasureAnnotation(summary=check, analysis_step="walk", check_name=check, item_key=item, **kw)


# ── the kinds ───────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("atype", list(AnnotationType), ids=lambda t: t.name)
def test_every_annotation_type_has_a_kind(atype):
    """A new AnnotationType fails here until someone decides whether it is a measure, a finding or an event."""
    assert atype in SUBJECT_KINDS, f"{atype.name} has no kind in SUBJECT_KINDS"


def test_the_kinds_of_the_types():
    measures = {t for t, k in SUBJECT_KINDS.items() if k == MEASURE}
    findings = {t for t, k in SUBJECT_KINDS.items() if k == FINDING}
    assert AnnotationType.RESOURCE_MEASURE in measures and AnnotationType.RESOURCE_PROFILE in measures
    assert {AnnotationType.DATA_CLASS, AnnotationType.SEMANTIC, AnnotationType.CLASSIFICATION, AnnotationType.REQUEST_FOR_ACTION,
            AnnotationType.QUALITY_SCORE, AnnotationType.RELATIONSHIP} == findings
    assert set(SUBJECT_KINDS.values()) == {MEASURE, FINDING}, "no type is an event by default"


def test_an_annotation_without_a_check_is_an_event():
    """Its qualifiedName ends in its place in the run, which is not the same finding next time."""
    ann = SchemaAnalysisAnnotation(summary="x", analysis_step="DataProfiling")
    assert subject_kind(ann) == EVENT
    assert _subject(ann) == "0 @ 2026-12-08T03:14:26"


def test_an_annotation_may_say_its_own_kind():
    ann = _measure("survey_note", subject_kind="event")
    assert _subject(ann) == "survey_note @ 2026-12-08T03:14:26"
    with pytest.raises(ValueError):
        subject_kind(_measure("x", subject_kind="sometimes"))


# ── the subjects ────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_finding_is_named_by_its_check_and_item_not_its_run():
    ann = _column_match("trial-contacts.csv", "email")
    assert _subject(ann) == "data_class::trial-contacts.csv › email"
    assert _subject(ann, RUN1) == _subject(ann, RUN2), "the same finding in two surveys is one finding"


def test_two_columns_of_one_file_get_different_subjects():
    assert _subject(_column_match("f.csv", "email")) != _subject(_column_match("f.csv", "backup_email"))


def test_a_measure_is_named_by_what_it_measures_and_its_check():
    assert _subject(_measure("row_count", "public.orders")) == "public.orders [row_count]"
    assert _subject(_measure("row_count", "public.orders"), RUN2) == "public.orders [row_count]"
    assert _subject(_measure("code_volume")) == "trial [code_volume]", "the whole resource: its own name"
    assert _subject(_measure("folder_bulk", measured_path=FOLDER)) == f"{FOLDER} [folder_bulk]"


def test_two_checks_of_one_thing_are_two_measures():
    assert _subject(_measure("row_count", "public.orders")) != _subject(_measure("null_rate", "public.orders"))


@pytest.mark.parametrize("name", sorted(EGERIA_FOLDER_MEASURES))
def test_one_of_egerias_folder_measures_is_named_exactly_as_egeria_names_it(name):
    """FolderSurveyService :1903 sets the subject to the measured folder's path; RE sends the same, so the two
    engines update one annotation."""
    ann = ResourceProfileAnnotation(summary=name, analysis_step="Profiling Associated Resources", check_name="c",
                                    annotation_type_name=name, measured_path=FOLDER)
    assert _subject(ann) == FOLDER


@pytest.mark.parametrize(("qn", "subject"), [
    ("Annotation::egeria_git::2026-11-02T10:00:00+00:00::cve_scan::pkg-a", "cve_scan::pkg-a @ 2026-11-02T10:00:00+00:00"),
    ("Annotation::PostgreSQL::sales::2026-11-02T10:00:00::row_count::public.orders",
     "row_count::public.orders @ 2026-11-02T10:00:00"),
    ("Annotation::FileSystem::lab::class_match::2026-11-19T02:00:00::data_class_match::df › email",
     "data_class_match::df › email @ class_match::2026-11-19T02:00:00"),
    ("Annotation::FileSystem::lab::fingerprints::2026-11-19T02:00:00::content_hash::a/b.csv",
     "content_hash::a/b.csv @ fingerprints::2026-11-19T02:00:00"),
    ("Annotation::egeria_git::2026-11-02T10:00:00::7", "7 @ 2026-11-02T10:00:00"),           # the legacy index
    ("Annotation::egeria_git::2026-11-02T10:00:00::scan_summary", "scan_summary @ 2026-11-02T10:00:00"),
    # Not RE's shape (Egeria's own, or no run): the whole name, which is still unique.
    ("Annotation::ResourceMeasureAnnotation::lab::0b6c-guid", "Annotation::ResourceMeasureAnnotation::lab::0b6c-guid"),
    ("RE::fs::trial::run1::0", "RE::fs::trial::run1::0"),
])
def test_an_events_subject_from_its_qualified_name(qn, subject):
    assert subject_from_qualified_name(qn) == subject


# ── what Egeria #9500 holds ─────────────────────────────────────────────────────────────────────────────────────

def test_four_column_matches_are_four_annotations_in_egeria():
    """The test platform's case: email and backup_email in each of two files. Without a subject Egeria held 2."""
    egeria = EgeriaReuse()
    anns = [_column_match(f, c) for f in ("contacts.csv", "suppliers.csv") for c in ("email", "backup_email")]
    guids = _publish(egeria, RUN1, anns)
    assert len(egeria.held) == 4
    assert len(set(guids)) == 4 and None not in guids
    summaries = sorted(h["properties"]["summary"] for h in egeria.held.values())
    assert summaries == sorted(a.summary for a in anns)  # no finding overwritten by another


def test_without_a_subject_the_same_four_would_be_two():
    """The fake is the rule: with the subject taken out, it merges as the test platform did."""
    egeria = EgeriaReuse()
    anns = [_column_match(f, c) for f in ("contacts.csv", "suppliers.csv") for c in ("email", "backup_email")]
    for i, ann in enumerate(anns):
        body = build_annotation_body(ann, annotation_qualified_name(RUN1, i, ann), "report-1")
        body["properties"].pop(ANNOTATION_SUBJECT_KEY)
        body["parentGUID"] = f"file-{i // 2}"  # each file is the element its two columns' findings describe
        egeria.create_annotation(body)
    assert len(egeria.held) == 2


def test_a_second_survey_is_a_new_version_of_each_measure():
    """One measure, one history: the second survey updates the first survey's annotations."""
    egeria = EgeriaReuse()
    walk = [_measure(f"m{i}") for i in range(6)]
    first = _publish(egeria, RUN1, walk)
    outcome: dict = {}
    second = _publish(egeria, RUN2, walk, outcome)
    assert len(egeria.held) == 6
    assert first == second
    assert {h["version"] for h in egeria.held.values()} == {2}
    assert outcome["merged"] == list(range(6)) and outcome["created"] == []


def test_a_folder_surveyed_by_egeria_then_re_then_egeria_has_one_annotation_per_measure():
    """The gate's case: Egeria's folder survey, then RE's, then Egeria's, give one annotation with three versions."""
    from resource_explorer.surveyors.filesystem.folder_survey_annotations import (
        folder_specs,
        to_annotations,
    )

    egeria = EgeriaReuse()
    native = {"class": "ResourceMeasureAnnotationProperties", "annotationType": "Capture File Counts",
              ANNOTATION_SUBJECT_KEY: FOLDER, "resourceProperties": {"Number of files": "3"}}
    guid = egeria.hold("report-1", native)
    sd = {"total_files": 4, "classification": {"reference_data": "egeria"}, "walk_limits": {"capped": False, "not_walked_directories": 0}}
    [counts] = [a for a in to_annotations(folder_specs(sd, directory_name=FOLDER))
                if a.annotation_type_name == "Capture File Counts"]
    outcome: dict = {}
    assert _publish(egeria, RUN1, [counts], outcome) == [guid]
    egeria.create_annotation({"parentGUID": "report-1", "properties": native})     # Egeria's next survey
    assert len(egeria.held) == 1
    [held] = egeria.held.values()
    assert held["version"] == 3 and outcome["merged"] == [0]


def test_re_s_built_in_classification_does_not_update_egerias_profile():
    from resource_explorer.surveyors.filesystem.folder_survey_annotations import (
        folder_specs,
        to_annotations,
    )

    egeria = EgeriaReuse()
    native = {"class": "ResourceProfileAnnotationProperties", "annotationType": "Profile File Types",
              ANNOTATION_SUBJECT_KEY: FOLDER, "valueCount": {"CSV Data File": 2}}
    guid = egeria.hold("report-1", native)
    sd = {"total_files": 4, "classification": {"reference_data": "built-in", "file_type_counts": {"Text": 4}}, "walk_limits": {"capped": False, "not_walked_directories": 0}}
    profiles = [a for a in to_annotations(folder_specs(sd, directory_name=FOLDER))
                if a.check_name == "profile_file_types"]
    assert [a.annotation_type_name for a in profiles] == ["Profile File Types (built-in reference data)"]
    assert guid not in _publish(egeria, RUN1, profiles)
    assert len(egeria.held) == 2


def test_a_replay_of_the_same_publish_reuses_what_it_wrote():
    egeria = EgeriaReuse()
    anns = [_column_match("f.csv", "email")]
    assert _publish(egeria, RUN1, anns) == _publish(egeria, RUN1, anns)
    assert len(egeria.held) == 1


# ── counting what Egeria holds ──────────────────────────────────────────────────────────────────────────────────

def test_a_guid_returned_twice_in_one_publish_is_counted_once(caplog):
    """Egeria answers a reused annotation with its GUID, so counting the creates that answered over-counts."""
    discovery = SimpleNamespace(create_annotation=lambda body: "same-guid")
    anns = [_column_match("f.csv", "email"), _column_match("f.csv", "backup_email")]
    guids = publish_annotations(discovery, lambda qn: "", anns, "report-1", RUN1)
    assert guids == ["same-guid", None]
    assert "counted once" in caplog.text


def _older(egeria: EgeriaReuse, ann, element: str = "report-1") -> str:
    """An older survey's annotation of the same finding, written before annotations carried a subject."""
    props = build_annotation_props(ann, annotation_qualified_name("Annotation::FileSystem::trial::2026-11-01T00:00:00", 0, ann))
    for key in NEW_IN_9500_KEYS:
        props.pop(key, None)
    return egeria.hold(element, props)


def test_a_finding_adopts_its_older_annotation_without_a_subject():
    """#9500 adopts the oldest subject-less annotation of the same type: the older survey's annotation of the same
    measure or finding becomes the first version of its history (no backfill: project owner, 2026-12-08)."""
    egeria = EgeriaReuse()
    ann = _column_match("f.csv", "email")
    older = _older(egeria, ann)
    outcome: dict = {}
    guids = _publish(egeria, RUN1, [ann], outcome)
    assert guids == [older], "Egeria answered with the older annotation's GUID"
    assert outcome["merged"] == [0] and outcome["created"] == []
    assert len(egeria.held) == 1


def test_another_findings_annotation_is_left_alone():
    egeria = EgeriaReuse()
    other = build_annotation_props(_column_match("f.csv", "phone"),
                                   annotation_qualified_name("Annotation::FileSystem::trial::2026-11-01T00:00:00", 0,
                                                             _column_match("f.csv", "phone")))
    older = egeria.hold("report-1", other)
    outcome: dict = {}
    guids = _publish(egeria, RUN1, [_column_match("f.csv", "email")], outcome)
    assert guids[0] != older and outcome["created"] == [0] and outcome["merged"] == []
    assert len(egeria.held) == 2


def test_a_merge_within_one_publish_is_counted_once_and_as_merged():
    a, b = _column_match("f.csv", "email"), _column_match("f.csv", "backup_email")

    class SameSubject(EgeriaReuse):
        def create_annotation(self, body, described_element_guid=None):
            body = {**body, "properties": {**body["properties"], ANNOTATION_SUBJECT_KEY: "one"}}
            return super().create_annotation(body, described_element_guid)

    egeria = SameSubject()
    outcome: dict = {}
    guids = _publish(egeria, RUN1, [a, b], outcome)
    assert guids[0] and guids[1] is None
    assert outcome == {"created": [0], "merged": [1], "unchecked": []}


def test_a_version_that_cannot_be_read_is_unchecked_and_keeps_its_guid():
    egeria = EgeriaReuse()

    def broken(guid, **kw):
        raise RuntimeError("down")

    egeria.get_annotation_by_guid = broken
    outcome: dict = {}
    guids = _publish(egeria, RUN1, [_column_match("f.csv", "email")], outcome)
    assert guids == ["g1"] and outcome == {"created": [], "merged": [], "unchecked": [0]}


# ── an Egeria without #9500 ─────────────────────────────────────────────────────────────────────────────────────

def test_an_egeria_without_9500_takes_the_annotation_without_its_new_properties(caplog):
    egeria = EgeriaReuse(takes_subject=False)
    ann = _column_match("f.csv", "email")
    body = build_annotation_body(ann, annotation_qualified_name(RUN1, 0, ann), "report-1")
    assert MEASUREMENT_TIME_KEY in body["properties"]
    assert create_annotation_in_egeria(egeria, body) == "g1"
    assert [ANNOTATION_SUBJECT_KEY in c["properties"] for c in egeria.calls] == [True, False]
    assert not set(NEW_IN_9500_KEYS) & set(egeria.calls[1]["properties"])
    assert ANNOTATION_SUBJECT_KEY in body["properties"]  # the caller's body is not changed
    assert "#9500 added" in caplog.text


def test_any_other_refusal_is_raised_and_not_resent():
    calls = []

    def refuse(body):
        calls.append(body)
        raise RuntimeError("OPEN-METADATA-400-001 something else")

    ann = _column_match("f.csv", "email")
    body = build_annotation_body(ann, annotation_qualified_name("p", 0, ann), "report-1")
    with pytest.raises(RuntimeError, match="400-001"):
        create_annotation_in_egeria(SimpleNamespace(create_annotation=refuse), body)
    assert len(calls) == 1


def test_a_second_undeclared_property_refusal_is_raised():
    calls = []

    def refuse(body):
        calls.append(body)
        raise RuntimeError("OPEN-METADATA-400-028 unrecognized property names")

    ann = _column_match("f.csv", "email")
    body = build_annotation_body(ann, annotation_qualified_name("p", 0, ann), "report-1")
    with pytest.raises(RuntimeError, match="400-028"):
        create_annotation_in_egeria(SimpleNamespace(create_annotation=refuse), body)
    assert len(calls) == 2


# ── the measurement properties ─────────────────────────────────────────────────────────────────────────────────

def test_the_measurement_time_is_the_surveys_by_default():
    props = build_annotation_props(_measure("m"), annotation_qualified_name(RUN1, 0, _measure("m")))
    assert props[MEASUREMENT_TIME_KEY] == "2026-12-08T03:14:26.000+00:00"
    assert MEASUREMENT_SCOPE_KEY not in props and MEASUREMENT_STATE_KEY not in props, "only when stated"


def test_the_measurement_time_is_the_measurements_own_when_known():
    envelope = _measure("m", additional_properties={"measuredAt": "2026-12-07T23:00:00+01:00"})
    assert build_annotation_props(envelope, annotation_qualified_name(RUN1, 0, envelope))[MEASUREMENT_TIME_KEY] \
        == "2026-12-07T22:00:00.000+00:00"
    explicit = _measure("m", measurement_time="2026-12-01T00:00:00Z", measurement_scope="sample of 10,000 rows",
                        measurement_state="nothing found")
    props = build_annotation_props(explicit, annotation_qualified_name(RUN1, 0, explicit))
    assert props[MEASUREMENT_TIME_KEY] == "2026-12-01T00:00:00.000+00:00"
    assert props[MEASUREMENT_SCOPE_KEY] == "sample of 10,000 rows" and props[MEASUREMENT_STATE_KEY] == "nothing found"


@pytest.mark.parametrize(("given", "sent"), [
    ("2026-12-08T03:14:26", "2026-12-08T03:14:26.000+00:00"),
    ("2026-12-08T03:14:26.123456+00:00", "2026-12-08T03:14:26.123+00:00"),
    ("not a time", ""), ("", ""),
])
def test_egeria_date(given, sent):
    assert egeria_date(given) == sent


# ── reading a publish back: by name, by GUID, or by subject ────────────────────────────────────────────────────

def _row(guid, qn, ann=None, prefix=RUN1, i=0):
    props = build_annotation_props(ann, annotation_qualified_name(prefix, i, ann)) if ann else {}
    return {"guid": guid, "qualified_name": qn, "annotation_type": props.get("annotationType", ""),
            "annotation_subject": props.get(ANNOTATION_SUBJECT_KEY, "")}


def test_a_read_back_finds_an_updated_annotation_by_the_guid_its_create_returned():
    ann = _measure("m")
    names = [annotation_qualified_name(RUN2, 0, ann)]
    every = [_row("g1", annotation_qualified_name(RUN1, 0, ann), ann)]       # keeps the first survey's name
    assert match_read_back(every, [ann], names, created=["g1"]) == {0: "g1"}
    assert match_read_back(every, [ann], names, created=["g9"]) == {0: "g1"}, "else by its subject"


def test_a_read_back_by_subject_needs_exactly_one_match():
    a, b = _measure("m"), _measure("m")
    names = [annotation_qualified_name(RUN2, i, x) for i, x in enumerate((a, b))]
    every = [_row("g1", "older", a), _row("g2", "older-too", a)]
    assert match_read_back(every, [a], names[:1]) == {}, "two candidates: not proved"
    assert match_read_back([_row("g1", "older", a)], [a, b], names) == {0: "g1"}, "one GUID for one index"


def test_a_read_back_by_name_and_a_relinked_guid():
    ann = _measure("m")
    name = annotation_qualified_name(RUN1, 0, ann)
    assert match_read_back([_row("g1", name)], [ann], [name]) == {0: "g1"}
    assert match_read_back([_row("g5", "x")], [ann], [name], relinked={0: "g5"}) == {0: "g5"}
    assert match_read_back([_row("g1", name)], [ann], [name], relinked={0: "g5"}) == {}


# ── the outbox ──────────────────────────────────────────────────────────────────────────────────────────────────

def _old_queued_body() -> dict:
    """A body enqueued before annotations carried a subject."""
    ann = _column_match("f.csv", "email")
    body = build_annotation_body(ann, annotation_qualified_name(RUN1, 0, ann), "report-1")
    body["properties"].pop(ANNOTATION_SUBJECT_KEY)
    return body


def test_a_body_queued_before_the_subject_gets_an_event_subject():
    """Unique to it, so it never updates another finding; the next survey writes it with its lasting subject."""
    body = _old_queued_body()
    out = ensure_annotation_subject(body)
    assert out["properties"][ANNOTATION_SUBJECT_KEY] == subject_from_qualified_name(body["properties"]["qualifiedName"])
    assert out["properties"][ANNOTATION_SUBJECT_KEY].endswith(" @ 2026-12-08T03:14:26")
    assert ANNOTATION_SUBJECT_KEY not in body["properties"]


def test_a_body_with_a_subject_is_unchanged():
    body = {"properties": {"qualifiedName": "q", ANNOTATION_SUBJECT_KEY: "s"}}
    assert ensure_annotation_subject(body) is body
    assert ensure_annotation_subject({"x": 1}) == {"x": 1}


def test_the_drain_sends_an_old_queued_annotation_with_a_subject():
    egeria = EgeriaReuse()
    clients = SimpleNamespace(require=lambda name: egeria)
    body = _old_queued_body()
    egeria_outbox._create_annotation(clients, body)
    assert egeria.calls[0]["properties"][ANNOTATION_SUBJECT_KEY] == subject_from_qualified_name(body["properties"]["qualifiedName"])


def test_the_contributors_refresh_sends_none_of_the_new_properties():
    """Set when the annotation was created; an update without them still works on an Egeria without #9500."""
    updates = []
    discovery = SimpleNamespace(
        get_annotation_by_guid=lambda guid, **kw: {"properties": {"resourceProperties": {"as_of": "old"}}},
        update_annotation=lambda guid, body: updates.append(body))
    props = {"class": "ResourceMeasureAnnotationProperties", "annotationType": "Contributors",
             "qualifiedName": "q", ANNOTATION_SUBJECT_KEY: "q", MEASUREMENT_TIME_KEY: "t",
             "resourceProperties": {"as_of": "new"}}
    row = {"id": 1, "qualified_name": "q", "payload_json": json.dumps({"properties": props})}
    assert egeria_outbox._refresh_adopted_annotation(SimpleNamespace(require=lambda n: discovery), "g", row)
    assert not set(NEW_IN_9500_KEYS) & set(updates[0]["properties"])


def test_the_drain_records_an_updated_annotation_with_its_guid_and_counts_it(tmp_path):
    from resource_explorer.egeria_clients import Daemon, DaemonReason, acting_as
    from resource_explorer.egeria_outbox import MERGED_WORDS, OutboxClients, drain_outbox
    from resource_explorer.registry import Project, ProjectRegistry

    reg = ProjectRegistry(database_url=f"sqlite:///{tmp_path / 't.db'}")
    reg._init_schema()
    reg.add(Project(slug="p", display_name="p", github_url="https://github.com/o/p"))
    egeria = EgeriaReuse()
    ann = _column_match("f.csv", "email")
    older = _older(egeria, ann)
    qn = annotation_qualified_name(RUN1, 0, ann)
    reg.enqueue_outbox_element("repo", "p", "annotation", qn, build_annotation_body(ann, qn, "report-1"))
    with acting_as(Daemon(DaemonReason.RESYNC)):
        summary = drain_outbox(reg, OutboxClients(discovery=egeria), lambda name: "")
    assert summary["done"] == 1 and summary["merged"] == 1
    assert reg.outbox_counts() == {"done": 1}
    [row] = reg.list_outbox_elements()
    assert row["egeria_guid"] == older, "recorded with its GUID: the element holds this finding now"
    assert MERGED_WORDS in row["last_error"]


def test_the_drain_counts_a_new_annotation_as_done_only():
    egeria = EgeriaReuse()
    clients = SimpleNamespace(require=lambda name: egeria)
    ann = _column_match("f.csv", "email")
    assert egeria_outbox._create_annotation(clients, build_annotation_body(ann, annotation_qualified_name(RUN1, 0, ann), "r"))


def test_the_drain_raises_merged_for_an_updated_annotation():
    egeria = EgeriaReuse()
    clients = SimpleNamespace(require=lambda name: egeria)
    ann = _column_match("f.csv", "email")
    older = _older(egeria, ann)
    with pytest.raises(egeria_outbox.OutboxAnnotationMerged) as got:
        egeria_outbox._create_annotation(clients, build_annotation_body(ann, annotation_qualified_name(RUN1, 0, ann),
                                                                        "report-1"))
    assert got.value.guid == older


# ── A whole file system's measures: the root's path, never the slug (laz gate on 6804b311, 2026-12-08) ─────────────

ROOT = "/data/layouts/run-history"          # synthetic; the gate's shape: a root attached to an existing folder
EXT_RUN = "Annotation::FileSystem::run_history::2026-12-08T20:13:00"


def _extension_annotations(root_path: str = ROOT):
    from resource_explorer.surveyors.filesystem import walk_extensions as we
    from resource_explorer.surveyors.filesystem.folder_survey_annotations import to_annotations

    specs = we.extension_specs({"walk_extensions": {"hashing": {"algorithm": "SHA-256", "limit_bytes": 0, "off": False,
                                                                "hashed_files": 4, "hashed_bytes": 1024}}})
    assert specs and not any(s.get("measured_path") for s in specs)   # the walk's extensions name no path themselves
    return to_annotations(specs, additional={"surveyor": "resource-explorer"}, scope="whole tree", root_path=root_path)


def test_a_whole_tree_measure_takes_the_root_path_as_its_subject():
    for i, a in enumerate(_extension_annotations()):
        subject = build_annotation_props(a, annotation_qualified_name(EXT_RUN, i, a))[ANNOTATION_SUBJECT_KEY]
        assert subject == f"{ROOT} [{a.check_name}]"
        assert "run_history" not in subject                          # not the file system slug


def test_a_measure_with_no_path_at_all_falls_back_to_the_slug_and_says_so(caplog):
    from resource_explorer.surveyors import annotation_props

    annotation_props._SLUG_SUBJECT_WARNED.clear()
    anns = _extension_annotations(root_path="")
    with caplog.at_level("WARNING", logger=annotation_props.__name__):
        for _ in range(2):                                            # warned once per resource and check, not per call
            subject = build_annotation_props(anns[0], annotation_qualified_name(EXT_RUN, 0, anns[0]))[ANNOTATION_SUBJECT_KEY]
    assert subject == f"run_history [{anns[0].check_name}]"
    warned = [r for r in caplog.records if "falls back to the resource slug" in r.getMessage()]
    assert len(warned) == 1 and "run_history" in warned[0].getMessage()
