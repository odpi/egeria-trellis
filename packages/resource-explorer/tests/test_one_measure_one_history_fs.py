"""A file system's folder survey, one measure, one history (project owner, 2026-12-08).

RE's folder measures share Egeria's annotations only where they are Egeria's measures: the same names, keys,
classifier and subject (the surveyed folder's path, FolderSurveyService :1903). Where RE measures a section another
way, it has RE's own annotationType. RE's envelope (surveyor, walk limits) rides on the report, not on an annotation
both engines update, where an update by Egeria would leave it stale.
"""
from __future__ import annotations

import json

import pytest

from resource_explorer.surveyors.annotation_props import EGERIA_FOLDER_MEASURES
from resource_explorer.surveyors.file_classifier.type_cache import FileTypeCache
from resource_explorer.surveyors.filesystem import folder_survey_annotations as fsa

FOLDER = "/data/trial-share"
ENVELOPE = {"surveyor": "Resource Explorer", "walkCapped": "false"}


WHOLE = {"capped": False, "not_walked_directories": 0}


def _sd(reference_data: str, limits: dict | None = None) -> dict:
    return {"total_files": 4, "inaccessible_file_count": 1, "walk_limits": dict(WHOLE if limits is None else limits),
            "classification": {
        "reference_data": reference_data, "extension_counts": {"csv": 4}, "file_type_counts": {"CSV Data File": 4},
        "asset_type_counts": {"DataFile": 4}, "deployed_type_counts": {"CSV File": 4}, "unclassified_count": 1,
        "file_type_count": 1, "asset_type_count": 1, "deployed_type_count": 1}}


def _published(reference_data: str) -> dict:
    anns = fsa.to_annotations(fsa.folder_specs(_sd(reference_data), directory_name=FOLDER), additional=ENVELOPE,
                              scope="whole tree")
    return {a.annotation_type_name: a for a in anns}


def test_egeria_classified_profiles_keep_egerias_names():
    names = set(_published(fsa.EGERIA_REFERENCE_DATA))
    assert {"Profile File Types", "Profile Asset Types", "Profile Deployed Implementation Types"} <= names


def test_built_in_classified_profiles_get_re_names_and_counts_leave_the_shared_measure():
    by = _published(fsa.BUILTIN_REFERENCE_DATA)
    assert {f"{n}{fsa.BUILTIN_SUFFIX}" for n in fsa.CLASSIFIER_PROFILES} <= set(by)
    assert not set(fsa.CLASSIFIER_PROFILES) & set(by)
    counts = by["Capture File Counts"].resource_properties
    assert not set(fsa.CLASSIFIER_COUNTS) & set(counts), "Egeria's shared measure: only the counts that mean the same"
    reader = fsa.folder_specs(_sd(fsa.BUILTIN_REFERENCE_DATA), include_paths=True)
    assert fsa.M_FILE_TYPES in reader[0]["resource_properties"], "RE's own reader keeps them"


def test_the_two_requests_for_action_are_res_counts():
    by = _published(fsa.EGERIA_REFERENCE_DATA)
    assert {fsa.MISSING_REF_DATA_COUNT, fsa.INACCESSIBLE_FILES_COUNT} <= set(by)
    assert not {fsa.MISSING_REF_DATA, fsa.INACCESSIBLE_FILES} & set(by)


def test_a_section_keeps_its_check_name_whichever_name_it_is_published_under():
    egeria = {a.check_name for a in _published(fsa.EGERIA_REFERENCE_DATA).values()}
    built_in = {a.check_name for a in _published(fsa.BUILTIN_REFERENCE_DATA).values()}
    assert egeria == built_in
    assert "profile_file_types" in egeria and "inaccessible_files" in egeria


def test_the_envelope_rides_only_on_res_own_annotations():
    for name, ann in _published(fsa.EGERIA_REFERENCE_DATA).items():
        if name in EGERIA_FOLDER_MEASURES:
            assert ann.additional_properties == {}, name
        else:
            assert ann.additional_properties == ENVELOPE, name


def test_every_section_is_about_the_folder_and_res_own_say_their_scope():
    for name, ann in _published(fsa.EGERIA_REFERENCE_DATA).items():
        assert ann.measured_path == FOLDER
        assert ann.measurement_scope == ("" if name in EGERIA_FOLDER_MEASURES else "whole tree"), name


def test_the_reader_reads_res_names_as_egerias_sections():
    specs = fsa.folder_specs(_sd(fsa.BUILTIN_REFERENCE_DATA), directory_name=FOLDER, include_paths=True)
    view = fsa.read_folder_survey(specs)
    assert view["file_types"] == [{"name": "CSV Data File", "count": 4}]
    assert view["inaccessible"]["requested"] is True
    assert view["has_sections"]["Profile File Types"] is True


def test_the_type_cache_says_where_an_answer_came_from(tmp_path):
    path = tmp_path / "cache.json"
    cache = FileTypeCache(path)
    assert not cache.has_egeria_data
    _meta, source = cache.lookup_with_source("x.py", "py")
    assert source == FileTypeCache.SOURCE_BUILTIN
    path.write_text(json.dumps({"refreshed_at": None, "by_name": {},
                                "by_extension": {"csv": {"fileType": "CSV Data File"}}}))
    cache = FileTypeCache(path)
    assert cache.has_egeria_data
    assert cache.lookup_with_source("a.csv", "csv") == ({"fileType": "CSV Data File"}, FileTypeCache.SOURCE_EGERIA)
    assert cache.lookup_with_source("a.zzz", "zzz") == ({}, "")


@pytest.mark.parametrize(("data", "expect"), [
    ({"by_extension": {"csv": {"fileType": "CSV Data File", "assetTypeName": "DataFile",
                               "deployedImplementationType": "CSV File"}}}, fsa.EGERIA_REFERENCE_DATA),
    ({}, fsa.BUILTIN_REFERENCE_DATA),
])
def test_classification_says_whose_reference_data_classified_it(tmp_path, monkeypatch, data, expect):
    from resource_explorer.surveyors.file_classifier import type_cache

    path = tmp_path / "cache.json"
    path.write_text(json.dumps({"refreshed_at": None, "by_name": {}, "by_extension": {}, **data}))
    monkeypatch.setattr(type_cache, "_cache", FileTypeCache(path))
    assert fsa.classify_for_folder_survey(["a/b.csv"])["reference_data"] == expect


def test_one_built_in_answer_makes_it_built_in(tmp_path, monkeypatch):
    from resource_explorer.surveyors.file_classifier import type_cache

    path = tmp_path / "cache.json"
    path.write_text(json.dumps({"refreshed_at": None, "by_name": {},
                                "by_extension": {"csv": {"fileType": "CSV Data File"}}}))
    monkeypatch.setattr(type_cache, "_cache", FileTypeCache(path))
    assert fsa.classify_for_folder_survey(["a/b.csv", "c/d.py"])["reference_data"] == fsa.BUILTIN_REFERENCE_DATA


def test_res_data_file_fingerprint_has_its_own_name():
    from resource_explorer.surveyors.filesystem.egeria_filesystem_surveyor import (
        DATA_FILE_CONTENT_FINGERPRINT,
    )

    assert DATA_FILE_CONTENT_FINGERPRINT == "Data File Content Fingerprint"
    assert DATA_FILE_CONTENT_FINGERPRINT not in EGERIA_FOLDER_MEASURES


# ── review of 2026-12-08: a walk that skipped folders, or was capped, is not Egeria's measure ─────────────────────

SKIPPED = {"capped": False, "not_walked_directories": 3, "not_walked_names_found": [".git", "node_modules"]}
CAPPED = {"capped": True, "capped_reasons": ["max entries"], "not_walked_directories": 0}


def _names(limits: dict | None, reference_data: str = "egeria") -> set:
    sd = _sd(reference_data, limits)
    if limits is None:
        sd.pop("walk_limits")
    return {a.annotation_type_name for a in fsa.to_annotations(fsa.folder_specs(sd, directory_name=FOLDER))}


@pytest.mark.parametrize("limits", [SKIPPED, CAPPED, None, {}],
                         ids=["skipped noise folders", "capped", "not recorded", "recorded empty"])
def test_a_walk_that_was_not_whole_never_uses_egerias_names(limits):
    names = _names(limits)
    assert not names & EGERIA_FOLDER_MEASURES, "each engine's survey would rewrite the other's counts"
    assert {"Capture File Counts (partial walk)", "Profile File Extensions (partial walk)",
            "Profile File Types (partial walk)"} <= names


def test_only_a_whole_walk_classified_from_egerias_reference_data_uses_egerias_names():
    assert {"Capture File Counts", "Profile File Extensions", "Profile File Types"} <= _names(WHOLE)
    assert "Profile File Types (built-in reference data, partial walk)" in _names(SKIPPED, "built-in")
    assert "Capture File Counts (partial walk)" in _names(SKIPPED, "built-in")


def test_every_published_name_reads_back_as_its_section_and_keeps_its_check():
    for limits in (WHOLE, SKIPPED, CAPPED):
        for ref in ("egeria", "built-in"):
            for s in fsa.folder_specs(_sd(ref, limits), directory_name=FOLDER):
                section = fsa.egeria_section(s["annotation_type_name"])
                assert section in fsa.EMITTED_NAMES, s["annotation_type_name"]
                assert s["check_name"] == fsa.check_name_of(section)


def test_no_measurement_scope_on_a_measure_both_engines_update():
    anns = fsa.to_annotations(fsa.folder_specs(_sd("egeria"), directory_name=FOLDER), additional=ENVELOPE,
                              scope="whole tree")
    for a in anns:
        if a.annotation_type_name in EGERIA_FOLDER_MEASURES:
            assert a.measurement_scope == "", "Egeria never sets one; RE's would outlive RE's version"
        else:
            assert a.measurement_scope == "whole tree"
    partial = fsa.to_annotations(fsa.folder_specs(_sd("egeria", SKIPPED), directory_name=FOLDER),
                                 scope="3 directories not walked: .git, node_modules")
    assert all(a.measurement_scope == "3 directories not walked: .git, node_modules" for a in partial)


def test_the_scope_says_what_the_walk_skipped_and_where_it_stopped():
    from resource_explorer.surveyors.filesystem.egeria_filesystem_surveyor import walk_scope

    assert walk_scope(WHOLE) == "whole tree"
    # A walk that recorded no limits is not called whole: its scope agrees with its "(partial walk)" name.
    for unrecorded in ({}, None):
        assert walk_scope(unrecorded) == "not recorded"
        assert walk_scope(unrecorded, {"walkLimits": "not recorded"}) == "not recorded"
    assert walk_scope(SKIPPED) == "3 directories not walked: .git, node_modules"
    both = walk_scope({**CAPPED, "capped_words": "capped at 10,000 entries", "not_walked_directories": 1,
                       "not_walked_names_found": [".git"]}, {"walkCappedBy": "max entries"})
    assert both == "capped walk: capped at 10,000 entries (max entries) · 1 directory not walked: .git"
