"""One place that maps an Annotation dataclass to an Egeria properties body.

Extracted 2026-08-19 from three near-identical private copies — EgeriaPublisher
(repo), EgeriaDatabaseSurveyor, EgeriaFileSystemSurveyor — after the filesystem
copy was found to be silently broken and materially drifted from the other two.

The drift was not cosmetic. The filesystem copy:
  * read `ann.egeria_type_name`, an attribute that exists on no class in
    survey_report.py and nowhere else in the package, so it raised
    AttributeError on the FIRST annotation of every run;
  * emitted `valueProperties` where the others emit `resourceProperties`, and
    `confidenceLevel` where the others emit `confidence`;
  * handled six of the seven AnnotationTypes, omitting RELATIONSHIP from both
    its dispatch and its class map.

Because the failing call sits outside `_create_annotations`' inner try (which
guards only the create_annotation request), the error escaped the whole loop
rather than costing one annotation. On the Survey-Definition path
(publish_step_annotations) nothing caught it and the run failed outright; on the
catalog_and_survey path a broad except logged "Failed to publish SurveyReport",
which was doubly misleading — the report had been created, and it was the
annotations that died. Net effect: no filesystem analysis ever reached Egeria.

The test suite could not have caught it: the filesystem adapter test patches
`_create_annotations` out entirely, so the broken code never ran under test.

Repo and database publishing were unaffected, and this module is their existing
behaviour verbatim, so extracting it is a no-op for them and a fix for
filesystems. The three callers keep their thin `_build_annotation_props`/
`_to_string_map` methods as delegating wrappers, since tests and subclasses
reach for them by name.

2026-08-29: the CREATE loop itself (`_create_annotations`) was extracted the
same way, as `publish_annotations` below, for the same reason — three
near-identical copies, one of which had already drifted once. That loop also
gained an idempotency guard (design doc `outbox-publishing-design.md` D2):
before creating an annotation, look up its qualifiedName in Egeria and adopt
the existing GUID rather than creating a duplicate. Previously
`DataDiscovery.create_annotation` was called blind, so replaying a publish
(e.g. after a crash between Egeria recording the write and the caller
recording success) created a second annotation with the same qualifiedName.
The qualifiedName format/timestamp is unchanged — see the module docstring on
each caller's `_create_annotations` wrapper for why the run timestamp in it is
correct and must not be removed.
"""
from __future__ import annotations

import json
import logging
from typing import Any

from resource_explorer.surveyors.survey_report import annotation_qualified_name, assert_unique_qualified_names, AnnotationType

log = logging.getLogger(__name__)


def to_string_map(d: dict) -> dict[str, str]:
    """Convert a dict to map<string, string> as required by Egeria typed map fields.

    Nested dicts/lists are JSON-serialised to a string value so no nested
    structures escape into the wire format.  All scalar values are str()-coerced.
    """
    result: dict[str, str] = {}
    for k, v in d.items():
        result[str(k)] = json.dumps(v) if isinstance(v, (dict, list)) else str(v)
    return result


def _annotation_type_name(ann, atype) -> str:
    """What Egeria's `annotationType` should say: WHICH result this is.

    It named the entity subtype until 2026-08-26 — "ClassificationAnnotation",
    duplicating the `class` field beside it. 14 repo analyses share that
    subtype, so the field distinguished nothing, and the names RE actually
    holds (chaoss_metrics, supply_chain, cve_scan) never reached the catalog.
    That is why publish attribution needed a local side-table: the question
    "which analysis produced this?" was unanswerable from Egeria.

    Order of preference:

    1. an explicit `annotation_type_name` on the annotation — for a step that
       emits more than one kind of result and wants to say which is which;
    2. the name derived from `analysis_step` via the step registry;
    3. the entity subtype name, as before.

    Three is wrong, and kept deliberately: database and filesystem surveyors
    are not in the repo step registry, so falling back preserves exactly their
    current behaviour rather than inventing a name for them. Wrong-as-before
    beats newly-fabricated.
    """
    explicit = (getattr(ann, "annotation_type_name", "") or "").strip()
    if explicit:
        return explicit
    try:
        from resource_explorer.surveyors.repo_survey_definition_adapter import (
            resolve_annotation_type,
        )
    except ImportError as exc:  # pragma: no cover - import guard
        log.warning("annotation type registry unavailable (%s) — annotations will "
                    "name their entity subtype instead of their result", exc)
        return atype.value
    return resolve_annotation_type(getattr(ann, "analysis_step", "")) or atype.value


# Map our AnnotationType enum to the Egeria Jackson subtype class name.
# Note: RequestForActionAnnotationProperties is NOT valid — use RequestForActionProperties.
#: The strict test fakes (tests/egeria_annotation_beans.py) check every class here against Egeria's beans.
EGERIA_PROPERTIES_CLASSES = {
    AnnotationType.RESOURCE_MEASURE:   "ResourceMeasureAnnotationProperties",
    AnnotationType.CLASSIFICATION:     "ClassificationAnnotationProperties",
    AnnotationType.QUALITY_SCORE:      "QualityAnnotationProperties",
    AnnotationType.DATA_CLASS:         "DataClassAnnotationProperties",
    AnnotationType.SEMANTIC:           "SemanticAnnotationProperties",
    AnnotationType.REQUEST_FOR_ACTION: "RequestForActionProperties",
    AnnotationType.SCHEMA_ANALYSIS:    "SchemaAnalysisAnnotationProperties",
    AnnotationType.RELATIONSHIP:       "RelationshipAdviceAnnotationProperties",
    AnnotationType.RESOURCE_PHYSICAL_STATUS: "ResourcePhysicalStatusAnnotationProperties",
    AnnotationType.DATA_GRAIN:         "DataGrainAnnotationProperties",
    AnnotationType.FINGERPRINT:        "FingerprintAnnotationProperties",
    AnnotationType.RESOURCE_PROFILE:   "ResourceProfileAnnotationProperties",
    AnnotationType.RESOURCE_PROFILE_LOG: "ResourceProfileLogAnnotationProperties",
    AnnotationType.DIRECTORY_STRUCTURE: "DirectoryStructureAnnotationProperties",
}


#: odpi/egeria #9500 (b66fa79c): Egeria's AnnotationHandler reuses an existing annotation instead of creating one when
#: it describes the same element and has the same type, the same annotationType and the same annotationSubject
#: (`annotationMatches`, AnnotationHandler.java lines 838-858). The new properties are merged over the old ones, and
#: of several matches the oldest is kept and the others are deleted (lines 602-660). A null subject matches a null
#: subject, so before this every finding of one type on one element was one finding to Egeria: two data-class matches
#: on two columns of one file were merged into one, and a second survey wrote into the first survey's annotations.
ANNOTATION_SUBJECT_KEY = "annotationSubject"

#: One measure, one history (project owner, 2026-12-08; replaces the "item @ run" subject of the same morning). Every
#: annotation is one of three kinds, and each kind has one subject rule, the one Egeria's own surveys use:
#:
#:   MEASURE  a value that changes over time (counts, profiles, fingerprints, schema, grain). Subject: the path of the
#:            thing measured (a folder, a file, a table, a column). A re-survey, by RE or by Egeria, updates the same
#:            annotation, so its versions are the measure's history (Egeria's metadata-element history read).
#:   FINDING  something found that holds while it is true (a data-class match, a proposal, a quality issue, a request
#:            for action). Subject: the check and the item ("check::item"). The same finding found again updates it.
#:   EVENT    a one-off record that is never updated. Subject: the item and the run ("item @ run"), always new.
#:
#: The run time is in the subject only for an event. Surveys are kept apart by the annotation's versions and the
#: report each version is linked to (ReportedAnnotation), not by the subject.
MEASURE = "measure"
FINDING = "finding"
EVENT = "event"

#: The usual kind of each annotation type (tests/test_annotation_subject.py fails on a type with none). An annotation
#: that is not its type's usual kind says so in `subject_kind`.
SUBJECT_KINDS: dict[AnnotationType, str] = {
    AnnotationType.RESOURCE_MEASURE:         MEASURE,
    AnnotationType.RESOURCE_PROFILE:         MEASURE,
    AnnotationType.RESOURCE_PROFILE_LOG:     MEASURE,
    AnnotationType.DIRECTORY_STRUCTURE:      MEASURE,
    AnnotationType.RESOURCE_PHYSICAL_STATUS: MEASURE,
    AnnotationType.FINGERPRINT:              MEASURE,
    AnnotationType.DATA_GRAIN:               MEASURE,
    AnnotationType.SCHEMA_ANALYSIS:          MEASURE,
    AnnotationType.CLASSIFICATION:           FINDING,
    AnnotationType.QUALITY_SCORE:            FINDING,
    AnnotationType.DATA_CLASS:               FINDING,
    AnnotationType.SEMANTIC:                 FINDING,
    AnnotationType.REQUEST_FOR_ACTION:       FINDING,
    AnnotationType.RELATIONSHIP:             FINDING,
}

#: The measures Egeria's own folder survey writes under these names (SurveyFolderAnnotationType at odpi/egeria
#: b66fa79c). For these RE sends exactly Egeria's subject, the measured folder's path, so a folder surveyed by
#: Egeria and then by RE (or the other way round) has one annotation per measure. Every other measure is RE's own,
#: and its subject also names the check, so two of RE's checks that share an annotationType never meet.
EGERIA_FOLDER_MEASURES = frozenset({
    "Capture File Counts", "Profile File Extensions", "Profile File Types", "Profile Asset Types",
    "Profile Deployed Implementation Types", "Profile File Names to External Log",
})

#: Between the item and the run in an event's subject.
SUBJECT_RUN_SEPARATOR = " @ "

#: The resource kinds whose qualifiedNames name them after "Annotation::"; a repository's and open data's do not.
_NAMED_KINDS = ("PostgreSQL", "FileSystem")


def _is_run_time(segment: str) -> bool:
    from datetime import datetime

    try:
        datetime.fromisoformat(segment)
    except ValueError:
        return False
    return "T" in segment


def qualified_name_parts(qualified_name: str) -> tuple[str, str, str] | None:
    """(resource slug, run, item) from one of RE's annotation qualifiedNames; None when it is not in RE's shape.

    RE's names are `Annotation::[PostgreSQL::|FileSystem::]{slug}::{run}::{item}`, where the run is the survey's time,
    or a kind of run and its time (`class_match::{time}`, `fingerprints::{time}`), and the item is the check and its
    item key, or the legacy index (`survey_report.annotation_qualified_name`)."""
    parts = (qualified_name or "").split("::")
    if len(parts) < 4 or parts[0] != "Annotation":
        return None
    named = parts[1] in _NAMED_KINDS
    slug = parts[2] if named else parts[1]
    rest = parts[3:] if named else parts[2:]
    if len(rest) >= 2 and _is_run_time(rest[0]):
        run, item = rest[0], rest[1:]
    elif len(rest) >= 3 and _is_run_time(rest[1]):
        run, item = f"{rest[0]}::{rest[1]}", rest[2:]
    else:
        return None
    item_text = "::".join(item)
    return (slug, run, item_text) if item_text else None


def subject_from_qualified_name(qualified_name: str) -> str:
    """An event's subject, "item @ run", from one of RE's annotation qualifiedNames; the name itself when it is not
    in RE's shape (still unique: no two annotations share a qualifiedName)."""
    parts = qualified_name_parts(qualified_name)
    if parts is None:
        return qualified_name
    _slug, run, item = parts
    return f"{item}{SUBJECT_RUN_SEPARATOR}{run}"


def subject_kind(ann) -> str:
    """MEASURE, FINDING or EVENT for one annotation: its own `subject_kind`, else its type's (SUBJECT_KINDS).

    An annotation with no `check_name` has no identity that lasts from one survey to the next (its qualifiedName
    ends in its position in the run, `annotation_qualified_name`), so it is an EVENT whatever its type: giving it a
    lasting subject could update one finding with another's values."""
    explicit = (getattr(ann, "subject_kind", "") or "").strip().lower()
    if explicit:
        if explicit not in (MEASURE, FINDING, EVENT):
            raise ValueError(f"unknown subject kind {explicit!r}")
        return explicit
    if not (getattr(ann, "check_name", "") or "").strip():
        return EVENT
    return SUBJECT_KINDS.get(ann.annotation_type, EVENT)


#: (slug, check) pairs whose slug fallback has been logged in this process.
_SLUG_SUBJECT_WARNED: set = set()


def annotation_subject(ann, qualified_name: str) -> str:
    """The annotationSubject for one annotation, by its kind (`subject_kind`).

    * MEASURE: the path of the thing measured: `measured_path`, else `item_key` (a table, a column, a folder), else
      the resource itself (its slug, from the qualifiedName). The slug is a last resort, only where no path exists
      at all, and is logged at warning (once per resource and check): a whole file system's measures carry its root
      path (`folder_survey_annotations.to_annotations`'s `root_path`). One of Egeria's folder measures (EGERIA_FOLDER_MEASURES)
      gets exactly that path, as Egeria's folder survey writes it; any other measure gets the path and its check,
      "path [check]".
    * FINDING: the check and the item, "check::item", as in the qualifiedName.
    * EVENT: "item @ run" (`subject_from_qualified_name`).
    """
    from resource_explorer.surveyors.survey_report import _sanitise_name_part

    kind = subject_kind(ann)
    parts = qualified_name_parts(qualified_name)
    if kind == EVENT or parts is None:
        return subject_from_qualified_name(qualified_name)
    slug, _run, item = parts
    if kind == FINDING:
        return item
    check = _sanitise_name_part(getattr(ann, "check_name", "") or "")
    path = (getattr(ann, "measured_path", "") or "").strip() or (getattr(ann, "item_key", "") or "").strip()
    if not path:
        path = slug
        if (slug, check) not in _SLUG_SUBJECT_WARNED:
            _SLUG_SUBJECT_WARNED.add((slug, check))
            log.warning("annotation subject: no measured path for %r on %r; the subject falls back to the resource "
                        "slug", check, slug)
    if _annotation_type_name(ann, ann.annotation_type) in EGERIA_FOLDER_MEASURES:
        return path
    return f"{path} [{check}]" if check else path


#: Egeria's MeasurementState names (odpi/egeria b66fa79c, refdata/MeasurementState.java). measurementState is free
#: text to Egeria; these are the values it lists.
MEASUREMENT_STATES = ("measured", "nothing found", "not measured", "not applicable", "failed")

#: The measurement properties #9500 added to AnnotationProperties (with annotationSubject): an Egeria without it
#: refuses each in strict mode (`create_annotation_in_egeria`).
MEASUREMENT_TIME_KEY = "measurementTime"
MEASUREMENT_SCOPE_KEY = "measurementScope"
MEASUREMENT_STATE_KEY = "measurementState"
NEW_IN_9500_KEYS = (ANNOTATION_SUBJECT_KEY, MEASUREMENT_TIME_KEY, MEASUREMENT_SCOPE_KEY, MEASUREMENT_STATE_KEY)


def egeria_date(value: str) -> str:
    """One time as Egeria reads a Date ("2026-12-08T15:04:05.000+00:00"); "" when it is not a time. A time with no
    zone is UTC, as every survey time RE records is."""
    from datetime import UTC, datetime

    text = (value or "").strip()
    if not text:
        return ""
    try:
        when = datetime.fromisoformat(text)
    except ValueError:
        return ""
    when = (when.replace(tzinfo=UTC) if when.tzinfo is None else when).astimezone(UTC)
    return when.strftime("%Y-%m-%dT%H:%M:%S.") + f"{when.microsecond // 1000:03d}+00:00"


def measurement_fields(ann, qualified_name: str) -> dict:
    """measurementTime, measurementScope and measurementState for one annotation, each only when known.

    The time is the measurement's own: `measurement_time`, else the `measuredAt` of its envelope, else the survey's
    time from its qualifiedName. The scope and state are sent only when the annotation states them; Egeria sets the
    state to "measured" when none is sent."""
    out: dict = {}
    parts = qualified_name_parts(qualified_name)
    run_time = ""
    if parts is not None:
        run = parts[1].split("::")[-1]
        run_time = run
    envelope = getattr(ann, "additional_properties", None) or {}
    when = egeria_date(getattr(ann, "measurement_time", "") or "") or egeria_date(str(envelope.get("measuredAt") or "")) \
        or egeria_date(run_time)
    if when:
        out[MEASUREMENT_TIME_KEY] = when
    scope = (getattr(ann, "measurement_scope", "") or "").strip()
    if scope:
        out[MEASUREMENT_SCOPE_KEY] = scope
    state = (getattr(ann, "measurement_state", "") or "").strip()
    if state:
        out[MEASUREMENT_STATE_KEY] = state
    return out


def ensure_annotation_subject(body: dict) -> dict:
    """An annotation body enqueued before it carried a subject, given one for the drain.

    The outbox replays the body built at enqueue time, so a row queued before annotations carried a subject has none.
    Without one, #9500 would adopt the oldest subject-less annotation of its type, which may be another finding. It
    gets the event subject from its own qualifiedName ("item @ run"): unique to it, so it never updates another
    finding; the next survey writes it with its lasting subject. Any other body is returned unchanged."""
    props = body.get("properties") if isinstance(body, dict) else None
    if not isinstance(props, dict) or props.get(ANNOTATION_SUBJECT_KEY) or not props.get("qualifiedName"):
        return body
    return {**body, "properties": {**props, ANNOTATION_SUBJECT_KEY: subject_from_qualified_name(props["qualifiedName"])}}


def subject_key(ann, qualified_name: str) -> tuple[str, str]:
    """(annotationType, annotationSubject) of one annotation as it is published: which measure or finding it is."""
    return _annotation_type_name(ann, ann.annotation_type), annotation_subject(ann, qualified_name)


def match_read_back(every: list[dict], annotations: list, names: list[str], *, created: list | None = None,
                    relinked: dict[int, str] | None = None) -> dict[int, str]:
    """{index: GUID} for each of this publish's annotations a READ of its report found; the indices not found are
    absent. `every` is the report's annotations as `egeria_survey_reader` reads them; `names` the published name of
    each annotation (`annotation_qualified_name`).

    Matched in turn, so a reused annotation is still found:
    1. by its published name;
    2. by the GUID its create returned (`created`), when the report holds that GUID: Egeria (#9500) answers a re-survey
       with the annotation it updated, which keeps its first survey's name;
    3. by its annotationType and annotationSubject (`subject_key`), when exactly one annotation the report holds has
       them and no other index took it: a re-survey whose create's answer was not kept.
    `relinked` ({index: GUID}): annotations re-linked rather than created; each is found by that GUID only."""
    relinked = relinked or {}
    by_name = {a.get("qualified_name"): a.get("guid") or "" for a in every if a.get("qualified_name")}
    held = {a.get("guid") for a in every if a.get("guid")}
    by_subject: dict[tuple[str, str], list[str]] = {}
    for a in every:
        if a.get("annotation_subject") and a.get("guid"):
            by_subject.setdefault((a.get("annotation_type") or "", a["annotation_subject"]), []).append(a["guid"])
    out: dict[int, str] = {}
    pending: list[int] = []
    for i, ann in enumerate(annotations):
        if i in relinked:
            if relinked[i] in held:
                out[i] = relinked[i]
            continue
        made = created[i] if created and i < len(created) else None
        if names[i] in by_name:
            out[i] = by_name[names[i]]
        elif made and made in held:
            out[i] = made
        else:
            pending.append(i)
    taken = set(out.values())
    for i in pending:
        if not by_subject or not hasattr(annotations[i], "annotation_type"):
            continue
        found = [g for g in by_subject.get(subject_key(annotations[i], names[i]), []) if g not in taken]
        if len(found) == 1:
            out[i] = found[0]
            taken.add(found[0])
    return out


def annotation_version(discovery, guid: str) -> int | None:
    """The version Egeria holds for one annotation, read back by GUID; None when it cannot be read or told.

    Egeria's answer to a create is a GUID, whether #9500 created the annotation or reused an older one and merged
    the new finding over it (DataDiscoveryRESTServices drops AnnotationHandler's `created` flag). A created one is
    version 1; a reused one has been updated, so it is later. Used to count what a publish created."""
    try:
        raw = discovery.get_annotation_by_guid(guid, output_format="JSON", graph_query_depth=0)
    except Exception as exc:  # noqa: BLE001 -- unknown, said as unknown
        log.warning("Could not read annotation %s back to see whether Egeria created it: %s", guid, exc)
        return None
    if isinstance(raw, list):
        raw = raw[0] if len(raw) == 1 else None
    if not isinstance(raw, dict):
        return None
    versions = raw.get("versions")
    if not isinstance(versions, dict):
        versions = (raw.get("elementHeader") or {}).get("versions") if isinstance(raw.get("elementHeader"), dict) else None
    version = (versions or {}).get("version") if isinstance(versions, dict) else None
    if isinstance(version, bool) or not isinstance(version, int):
        return None
    return version


#: What a version read-back says about one create (`created_or_merged`).
CREATED = "created"
MERGED = "merged"
UNCHECKED = "unchecked"


def created_or_merged(discovery, guid: str) -> str:
    """CREATED when Egeria holds the annotation at version 1, MERGED when later (#9500 reused an existing annotation
    and merged this finding over it), UNCHECKED when the version could not be read."""
    version = annotation_version(discovery, guid)
    if version is None:
        return UNCHECKED
    return CREATED if version == 1 else MERGED


#: The key, inside a ClassificationAnnotation's `properties`, that holds every classification it proposes (a JSON
#: list, first = `classificationName`) when it proposes more than one. Read back by egeria_reader.
CANDIDATES_KEY = "candidateClassifications"

#: The key, inside a QualityAnnotation's `jsonProperties`, that holds RE's {name: score} map. Egeria's bean has no
#: field for it (only an int `qualityScore`). Read back by egeria_reader into subtype_data under the same name.
QUALITY_SCORES_KEY = "qualityScores"

#: The key, inside a RelationshipAdviceAnnotation's `jsonProperties`, that holds the related entity's NAME. Egeria's
#: `RelationshipAdviceAnnotationProperties` reads `relatedEntityGUID` (a GUID), and strict property validation
#: (Egeria 6.4) rejects `relatedEntityName`; before it, Egeria dropped the name silently. Read back by egeria_reader
#: into subtype_data under the same name.
RELATED_ENTITY_NAME_KEY = "relatedEntityName"


def classification_fields(ann) -> dict:
    """A ClassificationAnnotation's proposal in the only fields Egeria 6.2 keeps for it.

    `ClassificationAnnotationProperties` has `classificationName` (String) and `properties` (map<string,string>) of
    its own, and the typedef agrees (OpenMetadataTypesArchive1_2.getClassificationAnnotationEntity). The bean ignores
    unknown fields, so the `candidateClassifications` RE sent until 2026-10-15 was dropped on every annotation with
    no error: the proposal never reached Egeria.

    One annotation names one classification. When RE proposes several (a ranked list, or a set of labels), the
    first is `classificationName` and the whole list, in order, goes in `properties` under CANDIDATES_KEY. The
    alternatives are evidence for this one proposal, not proposals of their own, and splitting them would change the
    annotation count, the per-index qualifiedNames and every reader that counts by them. An explicit
    `classification_name` (an Analytic Library step) wins; its `classification_properties` ride in `properties`.
    A proposal of nothing sends neither field.
    """
    candidates = [str(c) for c in (getattr(ann, "candidate_classifications", None) or [])]
    name = getattr(ann, "classification_name", "") or (candidates[0] if candidates else "")
    if name and candidates and candidates[0] != name:
        # The list reads back with its first entry as the proposal: an explicit name leads it.
        candidates = [name] + [c for c in candidates if c != name]
    values = dict(getattr(ann, "classification_properties", None) or {})
    if candidates and candidates != [name]:
        values[CANDIDATES_KEY] = candidates
    out: dict = {}
    if name:
        out["classificationName"] = name
    if values:
        out["properties"] = to_string_map(values)
    return out


def upgrade_classification_payload(body: dict) -> dict:
    """An annotation body enqueued before 2026-10-15, rewritten into Egeria's fields for the drain.

    The outbox replays the body built at enqueue time, so a ClassificationAnnotation queued before
    `classification_fields` existed still carries `candidateClassifications`, which Egeria drops. That key is
    removed and the proposal rebuilt through `classification_fields`. Any other body is returned unchanged.
    """
    props = body.get("properties") if isinstance(body, dict) else None
    if (not isinstance(props, dict) or props.get("class") != EGERIA_PROPERTIES_CLASSES[AnnotationType.CLASSIFICATION]
            or CANDIDATES_KEY not in props or props.get("classificationName")):
        return body
    props = dict(props)
    candidates = props.pop(CANDIDATES_KEY) or []
    from types import SimpleNamespace

    old = props.get("properties") if isinstance(props.get("properties"), dict) else {}
    props.update(classification_fields(SimpleNamespace(candidate_classifications=list(candidates),
                                                       classification_name="", classification_properties=old)))
    return {**body, "properties": props}


def build_annotation_props(ann, qualified_name: str) -> dict:
    """Map an Annotation dataclass to the correct Egeria subtype properties body."""
    atype = ann.annotation_type

    egeria_class = EGERIA_PROPERTIES_CLASSES.get(atype, "AnnotationProperties")

    props: dict = {
        "class": egeria_class,
        "qualifiedName": qualified_name,
        "annotationType": _annotation_type_name(ann, atype),
        ANNOTATION_SUBJECT_KEY: annotation_subject(ann, qualified_name),
        "summary": ann.summary,
        "analysisStep": ann.analysis_step,
        **({} if ann.confidence is None else {"confidence": ann.confidence}),
        **measurement_fields(ann, qualified_name),
    }
    if ann.explanation:
        props["explanation"] = ann.explanation
    if ann.expression:
        props["expression"] = ann.expression
    if ann.json_properties:
        props["jsonProperties"] = json.dumps(ann.json_properties)
    # Egeria's `contentStatus` — whether the CONTENT is complete, not whether
    # the entity persists (that is `ElementStatus`, a different field, set by a
    # different mechanism, and one pyegeria drops silently). A plain domain
    # property on `AuthoredReferenceableProperties`, so it goes inside
    # `properties` on the existing `NewElementRequestBody` with no other
    # change; verified live 2026-09-21 to round-trip as `DRAFT` — the
    # mechanism the project owner's 2026-09-21 decision settled on for
    # proposing governance elements that do not exist yet
    # (`docs/egeria-support-for-multi-resource.md` §3, corrected probe 4).
    #
    # Guarded on truthiness like `explanation`/`expression` above, so the wire
    # payload stays byte-identical for every caller that does not set it.
    content_status = getattr(ann, "content_status", "")
    if content_status:
        props["contentStatus"] = content_status

    # Subtype-specific fields — native typed fields for registered subtypes;
    # additionalProperties (map<string,string>) for unregistered types.
    if atype == AnnotationType.RESOURCE_MEASURE:
        rp = getattr(ann, "resource_properties", {})
        if rp:
            props["resourceProperties"] = to_string_map(rp)
        # The annotation envelope (resultState, measuredAt, producingRun, scope) rides here.
        # Guarded on truthiness: every measure that sets none is byte-identical on the wire.
        ap = getattr(ann, "additional_properties", {})
        if ap:
            props["additionalProperties"] = to_string_map(ap)

    elif atype == AnnotationType.CLASSIFICATION:
        props.update(classification_fields(ann))
        # The annotation envelope (resultState, measuredAt, producingRun, scope) of a library step's proposal rides
        # here, as on a ResourceMeasureAnnotation. Only an annotation that carries an envelope: every other
        # classification annotation stays byte-identical on the wire.
        ap = getattr(ann, "additional_properties", {}) or {}
        if "resultState" in ap:
            props["additionalProperties"] = to_string_map(ap)

    elif atype == AnnotationType.QUALITY_SCORE:
        # Egeria's QualityAnnotationProperties has an int `qualityScore`, not a map, and ignores unknown fields, so a
        # `qualityScores` field was stored as nothing. The map rides in jsonProperties instead, as numbers (readers
        # ignore numeric-looking strings); egeria_reader restores it to subtype_data["qualityScores"].
        qs = getattr(ann, "quality_scores", {})
        if qs:
            carried = dict(ann.json_properties or {})
            carried[QUALITY_SCORES_KEY] = qs
            props["jsonProperties"] = json.dumps(carried)
        # A QualityCheckAnnotation (one evaluated check) uses Egeria's own three fields, never jsonProperties:
        # QualityAnnotationProperties.java qualityDimension, qualityDescription, qualityScore. Each is sent only
        # when stated, so a check that has no score sends none (the bean's int would read an absent one as 0).
        dimension = getattr(ann, "quality_dimension", "")
        if dimension:
            props["qualityDimension"] = dimension
        description = getattr(ann, "quality_description", "")
        if description:
            props["qualityDescription"] = description
        score = getattr(ann, "quality_score", None)
        if score is not None:
            props["qualityScore"] = int(score)
        # AnnotationProperties.sampleSize (long): the records the check read, sent only where known (0 is a real
        # count of an empty table, and is sent; None is not known, and is not).
        sample = getattr(ann, "sample_size", None)
        if sample is not None:
            props["sampleSize"] = int(sample)
        ap = getattr(ann, "additional_properties", None) or {}
        if ap and (dimension or description or score is not None):
            props["additionalProperties"] = to_string_map(ap)

    elif atype == AnnotationType.DIRECTORY_STRUCTURE:
        score = getattr(ann, "conformance_score", None)
        if score is not None:                      # never a made-up 0: no score, nothing sent
            props["conformanceScore"] = int(score)

    elif atype == AnnotationType.DATA_CLASS:
        dc = getattr(ann, "candidate_data_class_names", [])
        if dc:
            props["candidateDataClassGUIDs"] = dc  # field name per Egeria type

    elif atype == AnnotationType.SEMANTIC:
        if terms := getattr(ann, "candidate_glossary_term_guids", []):
            props["candidateGlossaryTermGUIDs"] = terms

    elif atype == AnnotationType.REQUEST_FOR_ACTION:
        action_req = getattr(ann, "action_requested", "")
        if action_req:
            props["actionRequested"] = action_req
        action_target = getattr(ann, "action_target_name", "")
        if action_target:
            props["actionProperties"] = {"actionTargetName": action_target}
        # The envelope (surveyor, walk limits, capped) rides here as on a measure. Guarded on truthiness: a request for
        # action that sets none is byte-identical on the wire.
        ap = getattr(ann, "additional_properties", None) or {}
        if ap:
            props["additionalProperties"] = to_string_map(ap)

    elif atype == AnnotationType.SCHEMA_ANALYSIS:
        sn = getattr(ann, "schema_name", "")
        st = getattr(ann, "schema_type", "")
        if sn:
            props["schemaName"] = sn
        if st:
            props["schemaType"] = st

    elif atype == AnnotationType.RELATIONSHIP:
        reg = getattr(ann, "related_entity_guid", "")
        ren = getattr(ann, "related_entity_name", "")
        rtn = getattr(ann, "relationship_type_name", "")
        # The GUID goes in Egeria's own field, only when RE holds one: it never sends a name there, or a made-up value.
        if reg:
            props["relatedEntityGUID"] = reg
        # The name rides in jsonProperties (as a QualityAnnotation's scores do), alongside whatever the producer put there.
        if ren:
            carried = dict(ann.json_properties or {})
            carried[RELATED_ENTITY_NAME_KEY] = ren
            props["jsonProperties"] = json.dumps(carried)
        if rtn:
            props["relationshipTypeName"] = rtn

    elif atype == AnnotationType.RESOURCE_PHYSICAL_STATUS:
        # Egeria's own fields where the producer has them (a file system's activity): the two DATE fields as epoch
        # milliseconds and `resourceProperties` (map<string,string>). Each only when set, so `db_resilience`, which
        # sets none of them, is byte-identical on the wire. Its bag (`physical_properties`) has no field of the type's
        # own and travels as additionalProperties, after any envelope the producer set. `size` is never sent (an INT
        # in Egeria's typedef; ResourcePhysicalStatusAnnotation's docstring).
        for field_name, wire in (("resource_update_time", "resourceUpdateTime"),
                                 ("resource_last_accessed_time", "resourceLastAccessedTime")):
            when = getattr(ann, field_name, None)
            if when is not None:
                if isinstance(when, bool) or not isinstance(when, int):
                    raise TypeError(f"ResourcePhysicalStatusAnnotation.{field_name} must be epoch milliseconds (an int) "
                                    f"or None, got {when!r}")
                props[wire] = when
        rp = getattr(ann, "resource_properties", None) or {}
        if rp:
            props["resourceProperties"] = to_string_map(rp)
        ap = {**(getattr(ann, "additional_properties", None) or {}), **(getattr(ann, "physical_properties", None) or {})}
        if ap:
            props["additionalProperties"] = to_string_map(ap)

    elif atype == AnnotationType.DATA_GRAIN:
        # Native typed fields — the names are known from the Egeria Java
        # source (quoted in `egeria-support-for-multi-resource.md` §3), so
        # these do NOT go through additionalProperties.
        gs = getattr(ann, "grain_statement", "")
        gb = getattr(ann, "granularity_basis", "")
        iv = getattr(ann, "interval", None)
        name = getattr(ann, "interval_name", "")
        cg = getattr(ann, "candidate_data_grain_guids", [])
        if gs:
            props["grainStatement"] = gs
        if gb:
            props["granularityBasis"] = gb
        # Egeria's `interval` is a Java `long` (DataGrainAnnotationProperties, OpenMetadataProperty.INTERVAL
        # DataType.LONG): anything but a whole number is a 400 for the whole annotation (live 2026-10-14:
        # "Cannot deserialize value of type `long` from String \"per-date\""). Refused here, loudly, rather
        # than sent; 0 is a real value and is sent. None means not known: nothing is sent.
        if iv is not None:
            if isinstance(iv, bool) or not isinstance(iv, int):
                raise TypeError(
                    f"DataGrainAnnotation.interval must be a whole number (Egeria's long) or None, got {iv!r}; "
                    "a period word belongs in interval_name")
            props["interval"] = iv
        if name:
            # No string field for a period word on Egeria's type: a named departure, in additionalProperties.
            props["additionalProperties"] = {"intervalName": str(name)}
        if cg:
            props["candidateDataGrainGUIDs"] = cg

    elif atype == AnnotationType.RESOURCE_PROFILE:
        # Egeria's own field: valueCount, Map<String,Integer>. Counts stay integers.
        vc = getattr(ann, "value_count", {})
        if vc:
            props["valueCount"] = {str(k): int(v) for k, v in vc.items()}
        ap = getattr(ann, "additional_properties", {})
        if ap:
            props["additionalProperties"] = to_string_map(ap)

    elif atype == AnnotationType.RESOURCE_PROFILE_LOG:
        # The CSV's name travels in additionalProperties: the native field name for the
        # log file was not verified against Egeria's Java source in this environment.
        ap = dict(getattr(ann, "additional_properties", {}) or {})
        lf = getattr(ann, "log_file", "")
        if lf:
            ap["logFile"] = lf
        if ap:
            props["additionalProperties"] = to_string_map(ap)

    elif atype == AnnotationType.FINGERPRINT:
        # Egeria's own fields (FingerprintAnnotationProperties: `fingerprint`, `fingerprintAlgorithm`) where the
        # producer has them, a file's content hash; only when set. `hash` (a Java long) is never sent. A schema
        # fingerprint's bag (`fingerprint_properties`) has no field of the type's own and travels as
        # additionalProperties, after any envelope the producer set: `db_derived`, which sets neither the typed fields
        # nor an envelope, is byte-identical on the wire.
        value = getattr(ann, "fingerprint", "")
        if value:
            props["fingerprint"] = str(value)
        algorithm = getattr(ann, "fingerprint_algorithm", "")
        if algorithm:
            props["fingerprintAlgorithm"] = str(algorithm)
        ap = {**(getattr(ann, "additional_properties", None) or {}), **(getattr(ann, "fingerprint_properties", None) or {})}
        if ap:
            props["additionalProperties"] = to_string_map(ap)

    return props


#: odpi/egeria #9499: the body Data Discovery's createAnnotation reads, and its one extra key.
ANNOTATION_REQUEST_CLASS = "NewAnnotationRequestBody"
DESCRIBED_ELEMENT_KEY = "describedElementGUID"


def pyegeria_sends_described_element(discovery) -> bool:
    """Whether this pyegeria's `create_annotation` takes `described_element_guid` (pyegeria 6.3.8 and later)."""
    import inspect

    try:
        return "described_element_guid" in inspect.signature(discovery.create_annotation).parameters
    except (TypeError, ValueError, AttributeError):
        return False


def create_annotation_in_egeria(discovery, body: dict):
    """`discovery.create_annotation(body=...)`, passing a body's `describedElementGUID` the way pyegeria takes it.

    pyegeria 6.3.8 and later take it as `described_element_guid` and send a NewAnnotationRequestBody. An earlier
    pyegeria cannot send it (it validates the body as a NewElementRequestBody and would drop the key, or refuse the
    class), so the key is left out and the body sent as a NewElementRequestBody, with a warning: Egeria then takes
    the resource the report describes as the described element, as it did before #9499.

    An Egeria without #9500 has no annotationSubject, measurementTime, measurementScope or measurementState. In
    strict mode (6.4-SNAPSHOT) it refuses the whole annotation for one of them (OPEN-METADATA-400-028), so a refusal
    with that id, of a body that carries any of them, is sent once more without them (NEW_IN_9500_KEYS). That Egeria
    does not reuse annotations, so the subject is not needed there. A second refusal is raised as it stands. On an
    Egeria with #9500 they are declared, so they cannot be the cause.
    """
    try:
        return _create_annotation_once(discovery, body)
    except Exception as exc:
        if not _refused_for_subject(exc, body):
            raise
        log.warning("This Egeria refused the properties odpi/egeria #9500 added (annotationSubject, measurement*); "
                    "annotation %s is sent without them", (body.get("properties") or {}).get("qualifiedName", "?"))
        props = {k: v for k, v in body["properties"].items() if k not in NEW_IN_9500_KEYS}
        return _create_annotation_once(discovery, {**body, "properties": props})


#: Egeria's message id for a property its properties class does not declare (strict mode, 6.4-SNAPSHOT).
UNDECLARED_PROPERTY_MESSAGE_ID = "OPEN-METADATA-400-028"


def _refused_for_subject(exc: BaseException, body: dict) -> bool:
    """Whether a failed create may have been refused for a property #9500 added (see create_annotation_in_egeria)."""
    props = body.get("properties") if isinstance(body, dict) else None
    if not isinstance(props, dict) or not any(k in props for k in NEW_IN_9500_KEYS):
        return False
    from resource_explorer.egeria_absence import egeria_error_detail

    return UNDECLARED_PROPERTY_MESSAGE_ID in f"{egeria_error_detail(exc)} {exc}"


def _create_annotation_once(discovery, body: dict):
    described = body.get(DESCRIBED_ELEMENT_KEY) if isinstance(body, dict) else None
    if not described:
        return discovery.create_annotation(body=body)
    plain = {k: v for k, v in body.items() if k != DESCRIBED_ELEMENT_KEY}
    if plain.get("class") == ANNOTATION_REQUEST_CLASS:
        plain["class"] = "NewElementRequestBody"
    if pyegeria_sends_described_element(discovery):
        return discovery.create_annotation(body=plain, described_element_guid=described)
    log.warning("This pyegeria cannot send describedElementGUID (needs 6.3.8 or later); annotation %s is sent "
                "describing the report's resource instead of %s",
                (body.get("properties") or {}).get("qualifiedName", "?"), described)
    return discovery.create_annotation(body=plain)


def build_annotation_body(ann, qualified_name: str, report_guid: str) -> dict:
    """The exact body `DataDiscovery.create_annotation` expects.

    Extracted so the two paths that create an annotation — publishing it
    directly (`publish_annotations` below) and enqueueing it for the outbox
    (`egeria_outbox.enqueue_annotations`) — build the identical payload. If
    they diverged, a retried annotation would differ from the one the direct
    path would have written, which is exactly the class of drift the outbox
    exists to remove rather than introduce.

    A finding with `described_element_guid` is sent as a NewAnnotationRequestBody
    carrying `describedElementGUID` (odpi/egeria #9499); see `create_annotation_in_egeria`.
    """
    body = {
        "class": "NewElementRequestBody",
        "parentGUID": report_guid,
        "parentRelationshipTypeName": "ReportedAnnotation",
        # ANCHORED to the report, which is what makes an annotation inherit the
        # report's governance zones. `parentGUID` alone does NOT do this:
        # measured 2026-09-08 against live annotations, every one came back
        # `anchorGUID: None` — its own anchor — and with **no ZoneMembership of
        # its own**. Which means that before this, a private investigation's
        # SurveyReport was zoned and its annotations, carrying the actual
        # findings, were world-readable.
        #
        # Inheritance is real and was measured, not inferred: a child with no
        # zones of its own, anchored to a zoned parent, is DENIED to a
        # non-owner, because `validateUserForAnchorMemberRead`'s else branch
        # evaluates `anchorEntity.getClassifications()` when the element itself
        # carries none. And it reads the LIVE anchor, not the copy cached on the
        # child's own `Anchors` classification — re-zoning the report moves
        # every annotation under it with no sweep.
        #
        # This is preferable to stamping each annotation: one property per
        # annotation, set at creation, instead of N classification calls that a
        # later code path can forget.
        #
        # odpi/egeria #9499 (38ae6032) changes this on a platform that has it:
        # an annotation added to a report is anchored to the element the report
        # describes, and this anchorGUID is used only when the report describes
        # none (AnnotationHandler.createOrReuseAnnotation, lines 191-240). A
        # private report's findings are therefore held there
        # (private_publish.PrivateAwaitsAnchorRule); a public report's go
        # ahead, anchored to the resource.
        "isOwnAnchor": False,
        "anchorGUID": report_guid,
        "properties": build_annotation_props(ann, qualified_name),
    }
    described = (getattr(ann, "described_element_guid", "") or "").strip()
    if described:
        body["class"] = ANNOTATION_REQUEST_CLASS
        body[DESCRIBED_ELEMENT_KEY] = described
    return body


def publish_annotations(
    discovery,
    find_element_guid,
    annotations: list,
    report_guid: str,
    qualified_name_prefix: str,
    *,
    skip: frozenset[int] | set[int] = frozenset(),
    outcome: dict | None = None,
) -> list[str | None]:
    """Create one Annotation element per item in `annotations`, idempotently.

    `outcome`, when given, is filled with what Egeria did with the creates: `created`, `merged` and `unchecked`, each
    a list of indices. A create is read back by GUID (`created_or_merged`): version 1 is created now; a later version
    means #9500 updated an annotation that was already there (the same measure or finding, by its subject), which
    is how a re-survey is meant to land: a new version of it. That keeps its GUID. A merge into an annotation THIS
    publish wrote (two of its annotations with one subject) is None, counted once.

    `skip`: indices NOT to create (None in their place, nothing looked up). The profile publish reshape passes the
    value-profile measures it re-links to an existing annotation instead; the list is passed whole so every other
    annotation keeps its index, and with it its published name.

    Returns one entry per input annotation, in order: the GUID (existing, if
    adopted via the idempotency lookup, or newly created), or `None` if that
    annotation's create failed (exception) or Egeria's create response carried
    no `"guid"` key (see annotation-linking-plan.md Q1 — `.get("guid")` on a
    keyless dict returns `None` with no exception, so this is a real state to
    check for, not a "can't happen"). Added 2026-08-31 (annotation-linking-plan
    Phase 1) — previously `discovery.create_annotation(body=body)`'s return
    value was discarded here, on every caller of this shared function (the
    direct/no-registry path — the outbox path, `egeria_outbox.py::
    _create_annotation`, already captured its own copy of the same GUID via a
    different call site and was unaffected). Callers that have nowhere to put
    the GUID today (no registry, no per-row identity) are free to ignore the
    return value, same as before this change; nothing about the create/lookup
    behaviour below changed.

    The shared CREATE loop for EgeriaPublisher (repo), EgeriaDatabaseSurveyor
    and EgeriaFileSystemSurveyor — previously three near-identical copies, all
    of which called `DataDiscovery.create_annotation` blind, with no check for
    an existing element of the same qualifiedName. Replaying a publish (e.g.
    after a crash between Egeria recording the write and the caller recording
    success) therefore created a duplicate annotation.

    `find_element_guid` is injected rather than this module calling
    `AutomatedCuration.get_guid_for_name` itself: all three callers already
    have a connected `_find_element_guid(name) -> str` method that does
    exactly this lookup for the identical purpose on sub-resources
    (`EgeriaPublisher.publish_sub_resources`, D8) and on ExternalReferences
    (`_publish_homepage_reference`) — reusing it means one fewer live call
    path to test and maintain. It returns "" for a real miss and RAISES when
    the look-up could not be made; that annotation is then skipped (None in
    the result), never created blind.
    `DataDiscovery.find_annotations(search_string=qn, starts_with=False)`
    would also work, but it is a second, narrower search purely for
    Annotation-typed elements where the existing generic-name lookup is
    already proven correct here and cheap (unscoped, but qualifiedName
    embeds project slug + run timestamp + index, so a same-name collision
    with something else is not a realistic risk) — see get_guid_for_name's
    own docstring: it raises only when *more than one* element matches.

    qualified_name_prefix is everything before the trailing "::{i}" — the
    caller owns that format (and its run timestamp) entirely; this function
    only appends the per-annotation index.

    Error handling unchanged from the three pre-existing copies: a failure
    creating one annotation is logged and the loop continues rather than
    aborting the run.
    """
    assert_unique_qualified_names(qualified_name_prefix, annotations)

    guids: list[str | None] = []
    returned: dict[str, int] = {}  # GUID -> the index that created it in this publish
    counted = outcome if outcome is not None else {}
    for key in (CREATED, MERGED, UNCHECKED):
        counted.setdefault(key, [])
    for i, ann in enumerate(annotations):
        if i in skip:
            guids.append(None)
            continue
        qualified_name = annotation_qualified_name(qualified_name_prefix, i, ann)

        try:
            existing_guid = find_element_guid(qualified_name)
        except Exception as exc:
            # Could not check is not "not there": this annotation is NOT created (it used to be, with only
            # Egeria's duplicate refusal as the backstop). Counted like a failed create, so the caller's
            # count of what landed is what Egeria holds.
            from resource_explorer.egeria_absence import lookup_could_not_be_made, lookup_exception_is_absent

            if not lookup_exception_is_absent(exc):
                log.warning("Annotation %d not published: %s", i, lookup_could_not_be_made(qualified_name, exc))
                guids.append(None)
                continue
            existing_guid = ""
        if existing_guid:
            log.debug("Annotation %s already exists (GUID %s) — not re-creating",
                      qualified_name, existing_guid)
            returned.setdefault(existing_guid, i)
            guids.append(existing_guid)
            continue

        body = build_annotation_body(ann, qualified_name, report_guid)
        try:
            guid = create_annotation_in_egeria(discovery, body)
        except Exception as exc:
            # pyegeria's text for a 400 names only the URL; Egeria's own reason is in the response body.
            from resource_explorer.egeria_absence import egeria_error_detail

            said = egeria_error_detail(exc)
            log.warning(
                "Failed to create annotation %d (%s, %s): %s%s",
                i, ann.annotation_type.value, qualified_name, exc,
                f"\n  Egeria said: {said}" if said else "",
            )
            guids.append(None)
            continue

        if not guid:
            # Real failure would have raised (see pyegeria's
            # _async_make_request contract, cited in the plan) — this is the
            # "200 OK, no guid key" edge case, not a network/API error. Log it
            # distinctly so it isn't mistaken for the exception path above.
            log.warning(
                "Annotation %d (%s) created (qualifiedName %s) but Egeria's "
                "response carried no GUID",
                i, ann.annotation_type.value, qualified_name,
            )
            guids.append(None)
            continue

        if guid in returned:
            # Egeria #9500 reused an annotation this publish already wrote, so two of this publish's annotations had
            # one subject: one element now. A subject rule that should have told them apart did not (`annotation_subject`).
            # It is counted once: the caller's count of what landed is what Egeria holds, not the creates that answered.
            log.warning("Annotation %d (%s, %s) was merged by Egeria into annotation %d (GUID %s); counted once",
                        i, ann.annotation_type.value, qualified_name, returned[guid], guid)
            counted[MERGED].append(i)
            guids.append(None)
            continue
        state = created_or_merged(discovery, guid)
        counted[state].append(i)
        if state == MERGED:
            # One measure, one history: a measure or finding Egeria already held is updated, and this survey is its
            # new version (its report is linked to it). Expected, not a fault.
            log.info("Annotation %d (%s, %s) updated annotation %s, which Egeria already held: a new version of it",
                     i, ann.annotation_type.value, qualified_name, guid)
        returned[guid] = i
        guids.append(guid)
    return guids


def publish_annotation_links(metadata_expert, links: list[dict]) -> list[str | None]:
    """Create one `AnnotationExtension` relationship per link, direct path
    (no registry, no outbox — this is `EgeriaPublisher`'s fallback for
    instances built without a registry, mirroring `publish_annotations`
    above which writes THIS run's annotations the same way for the same
    reason). annotation-linking-plan Phase 2, Tier 1.

    `links` are dicts with `summary_guid`/`evidence_guid` — both real Egeria
    GUIDs already, from annotations created earlier in this same call by
    `publish_annotations`. `evidence_guid` is `metadataElement2GUID`,
    `summary_guid` is `metadataElement1GUID` — Phase 0's live measurement
    (2026-09-01) confirmed no reversal and that `get_annotation_extensions`/
    `get_all_related_elements` called on the element at end 1 return whatever
    is at end 2, so this direction makes `get_annotation_extensions(summary_
    guid)` the natural "what backs this summary" query for a consumer.

    Deliberately create-blind — no lookup-then-create, no `get_all_related_
    elements` pre-check. `AnnotationExtension` was measured live as UNI_LINK
    (docs/annotation-linking-plan.md, Phase 0): two identical creates against
    the same ordered pair returned the SAME relationship GUID, confirmed by
    two independent reads showing exactly one relationship. A relationship
    has no qualifiedName to search for in the first place (point 4 of the
    plan's discovery findings) — this is the situation `egeria_outbox.py`'s
    own comment on `CollectionMembership` describes, applied here without an
    outbox row to back it.

    Returns one entry per input link, in order: the new relationship's GUID,
    or `None` if that create failed (exception, or a 200 response with no
    `"guid"` key — same "not a can't-happen" reasoning as `publish_
    annotations` above). A caller with nowhere to persist a per-row outbox
    record still needs a per-item signal, not a single count that can't say
    which pair failed.
    """
    guids: list[str | None] = []
    for link in links:
        body = {
            "class": "NewRelatedElementsRequestBody",
            "typeName": "AnnotationExtension",
            "metadataElement1GUID": link["summary_guid"],
            "metadataElement2GUID": link["evidence_guid"],
        }
        try:
            guid = metadata_expert.create_related_elements(body=body)
        except Exception as exc:
            log.warning(
                "Failed to create AnnotationExtension link (summary %s -> evidence %s): %s",
                link["summary_guid"], link["evidence_guid"], exc,
            )
            guids.append(None)
            continue

        if not guid:
            log.warning(
                "AnnotationExtension link created (summary %s -> evidence %s) but "
                "Egeria's response carried no GUID",
                link["summary_guid"], link["evidence_guid"],
            )
            guids.append(None)
            continue

        guids.append(guid)
    return guids
