"""The surveyors name the element a finding describes (pyegeria 6.3.8, odpi/egeria #9499).

* The database surveyor looks up the table or column of each quality check and column verdict BEFORE the
  annotations are created and sets `described_element_guid`, so the create sends `describedElementGUID`.
* An element Egeria does not hold, or a look-up that could not be made, leaves the field empty: the finding is still
  published, describing the database. One look-up per distinct element.
* The read-back finds an annotation that is not under its own name by the GUID its create returned: on #9499 Egeria
  may answer with a matching annotation it already holds, which keeps an earlier run's name.
* The file-system fingerprints carry their DataFile's GUID (tests/test_fs_physical_status_and_fingerprints.py).
"""

from types import SimpleNamespace

from resource_explorer.surveyors.annotation_props import build_annotation_body
from resource_explorer.surveyors.database.egeria_database_surveyor import (
    EgeriaDatabaseSurveyor,
    EgeriaDatabaseSurveyorError,
)
from resource_explorer.surveyors.survey_report import QualityCheckAnnotation, ResourceMeasureAnnotation

DB = SimpleNamespace(slug="shop", host="db.example", port=5432, database_name="shop", egeria_host="")
SCHEMA_QN = "PostgreSQL Relational Database Schema::db.example:5432::shop.public"


def _check(table="orders", column="total"):
    return QualityCheckAnnotation(summary="not null", analysis_step="quality_checks", schema_name="public",
                                  table_name=table, column_name=column)


def _measure():
    return ResourceMeasureAnnotation(summary="row counts", analysis_step="row_counts")


def _surveyor(elements: dict, raises: set = frozenset()):
    s = EgeriaDatabaseSurveyor.__new__(EgeriaDatabaseSurveyor)
    s.lookups = []

    def find(name):
        s.lookups.append(name)
        if name in raises:
            raise EgeriaDatabaseSurveyorError("Egeria went away")
        return elements.get(name, "")

    s._find_element_guid = find
    return s


def test_quality_checks_name_their_table_or_column():
    anns = [_measure(), _check(), _check(column=""), _check(table="")]
    assert EgeriaDatabaseSurveyor._quality_check_targets(anns) == [(1, "public.orders.total"), (2, "public.orders")]


def test_the_element_names_are_the_jdbc_cataloguers():
    s = _surveyor({})
    assert s._element_qualified_name(DB, "public.orders") == f"{SCHEMA_QN}::orders"
    assert s._element_qualified_name(DB, "public.orders.total") == f"{SCHEMA_QN}::orders::total"


def test_each_finding_gets_its_elements_guid_and_each_element_is_looked_up_once():
    s = _surveyor({f"{SCHEMA_QN}::orders::total": "col-1", f"{SCHEMA_QN}::orders": "tab-1"})
    anns = [_measure(), _check(), _check(), _check(column="")]
    counts = s._describe_elements(DB, anns, s._quality_check_targets(anns))
    assert [a.described_element_guid for a in anns] == ["", "col-1", "col-1", "tab-1"]
    assert counts == {"described": 3, "no_element": 0, "not_checked": 0}
    assert len(s.lookups) == 2


def test_a_missing_element_or_a_failed_lookup_leaves_the_finding_describing_the_database():
    s = _surveyor({}, raises={f"{SCHEMA_QN}::orders"})
    anns = [_check(), _check(column="")]
    counts = s._describe_elements(DB, anns, s._quality_check_targets(anns))
    assert [a.described_element_guid for a in anns] == ["", ""]
    assert counts == {"described": 0, "no_element": 1, "not_checked": 1}


def test_a_guid_already_set_is_kept_and_not_looked_up():
    s = _surveyor({})
    ann = _check()
    ann.described_element_guid = "col-9"
    assert s._describe_elements(DB, [ann], [(0, "public.orders.total")])["described"] == 1
    assert ann.described_element_guid == "col-9" and s.lookups == []


def test_the_described_guid_goes_into_the_create_body():
    s = _surveyor({f"{SCHEMA_QN}::orders::total": "col-1"})
    anns = [_check()]
    s._describe_elements(DB, anns, s._quality_check_targets(anns))
    body = build_annotation_body(anns[0], "qn", "report-1")
    assert body["class"] == "NewAnnotationRequestBody" and body["describedElementGUID"] == "col-1"


def test_the_read_back_finds_a_reused_annotation_by_the_guid_its_create_returned():
    s = EgeriaDatabaseSurveyor.__new__(EgeriaDatabaseSurveyor)
    anns = [_check(), _check(table="lines"), _check(table="items")]
    from resource_explorer.surveyors.database.egeria_database_surveyor import egeria_name_time
    from resource_explorer.surveyors.survey_report import annotation_qualified_name

    prefix = f"Annotation::PostgreSQL::shop::{egeria_name_time('2026-12-07T03:00:00')}"
    held = [{"qualified_name": annotation_qualified_name(prefix, 0, anns[0]), "guid": "g-0"},
            {"qualified_name": "Annotation::PostgreSQL::shop::earlier-run::1", "guid": "g-old"}]
    s._report_annotations = lambda guid: held
    got = s._read_back("report-1", anns, "shop", "2026-12-07T03:00:00", created=["g-0", "g-old", "g-gone"])
    assert got["guids"] == {0: "g-0", 1: "g-old"}
    assert got["this_publish"] == 2 and got["quality"] == 2
    without = s._read_back("report-1", anns, "shop", "2026-12-07T03:00:00")
    assert without["guids"] == {0: "g-0"}
