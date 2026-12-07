"""Attach (and catalog-and-survey) reuse a FileFolder already in Egeria for the file system's path, found by its
`pathName`, instead of creating a second element for the same folder (laz trial folders, 2026-12-07).

The root folder look-up runs in order: RE's own template qualifiedName, then a FileFolder whose pathName is the
canonical mount, then create. A folder made outside RE (by hand, Dr.Egeria, another tool) has a qualifiedName of
its own, so only the second step finds it. Two folders with that pathName, or a look-up that could not be made,
create nothing. Only the pyegeria client boundary is faked (`tests/test_lookup_failure_never_creates.py`).
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from tests.test_lookup_failure_never_creates import _FS, _FS_DATA, MISS, _fs_surveyor, _unreachable

pytestmark = pytest.mark.usefixtures("signed_in_caller")

THEIRS = "12345678-aaaa-bbbb-cccc-1234567890ab"     # a folder somebody else made for /data/fs1
QN = "FileFolder::fs1:/data/fs1"                     # what RE's own template would name it


def _answers(by_qualified_name, by_path):
    """`lookup` for `_fs_surveyor`: the qualifiedName read answers `by_qualified_name`, the pathName search
    (asked with the bare canonical mount) answers `by_path`. Each may be a value or a callable that raises."""
    def lookup(name=None, *a, **k):
        answer = by_qualified_name if name == QN else by_path
        return answer() if callable(answer) else answer
    return lookup


def _read_back_as(s, guid, qualified_name):
    s._asset_maker.get_asset_by_guid.return_value = {
        "elementHeader": {"guid": guid, "type": {"typeName": s.ROOT_FOLDER_TYPE}},
        "properties": {"qualifiedName": qualified_name}}


def test_attach_reuses_a_folder_found_by_path_name_and_creates_nothing():
    s = _fs_surveyor(_answers(MISS, THEIRS))
    _read_back_as(s, THEIRS, "their-own-name-for-the-folder")
    registry = MagicMock()
    out = s.attach_root_folder(SimpleNamespace(**vars(_FS)), registry=registry)
    assert (out["guid"], out["created"], out["matched"]) == (THEIRS, False, True)
    assert out["qualified_name"] == "their-own-name-for-the-folder"
    s._automated_curation.create_folder_element_from_template.assert_not_called()
    registry.set_filesystem_egeria_guid.assert_called_once_with("fs1", THEIRS)
    asked = s._metadata_expert.find_metadata_elements_with_string.call_args.kwargs
    assert (asked["search_string"], asked["metadata_element_type"]) == ("/data/fs1", "FileFolder")


def test_re_own_folder_is_still_found_first_without_a_path_search():
    s = _fs_surveyor(_answers(THEIRS, MISS))
    _read_back_as(s, THEIRS, QN)
    out = s.attach_root_folder(SimpleNamespace(**vars(_FS)))
    assert (out["guid"], out["created"]) == (THEIRS, False)
    s._metadata_expert.find_metadata_elements_with_string.assert_not_called()


def test_no_folder_by_either_name_still_creates():
    s = _fs_surveyor(_answers(MISS, MISS))
    _read_back_as(s, "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", QN)
    out = s.attach_root_folder(SimpleNamespace(**vars(_FS)))
    assert out["created"] is True
    s._automated_curation.create_folder_element_from_template.assert_called_once()


def test_a_path_search_that_could_not_be_made_creates_nothing():
    from resource_explorer.surveyors.filesystem.egeria_filesystem_surveyor import (
        EgeriaFileSystemSurveyorError,
    )

    s = _fs_surveyor(_answers(MISS, _unreachable))
    with pytest.raises(EgeriaFileSystemSurveyorError, match="could not be made"):
        s.attach_root_folder(SimpleNamespace(**vars(_FS)))
    s._automated_curation.create_folder_element_from_template.assert_not_called()


def test_two_folders_with_that_path_name_create_nothing():
    from resource_explorer.surveyors.filesystem.egeria_filesystem_surveyor import (
        EgeriaFileSystemSurveyorError,
    )

    s = _fs_surveyor(_answers(MISS, MISS))
    two = [{"elementGUID": g, "type": {"typeName": "FileFolder"},
            "elementProperties": {"propertiesAsStrings": {"pathName": "/data/fs1"}}}
           for g in (THEIRS, "87654321-aaaa-bbbb-cccc-1234567890ab")]
    s._metadata_expert.find_metadata_elements_with_string.side_effect = lambda *a, **k: two
    with pytest.raises(EgeriaFileSystemSurveyorError):
        s.attach_root_folder(SimpleNamespace(**vars(_FS)))
    s._automated_curation.create_folder_element_from_template.assert_not_called()


def test_catalog_and_survey_reuses_the_same_folder():
    s = _fs_surveyor(_answers(MISS, THEIRS))
    out = s.catalog_and_survey(SimpleNamespace(**vars(_FS)), dict(_FS_DATA))
    assert out["filesystem_guid"] == THEIRS
    s._automated_curation.create_folder_element_from_template.assert_not_called()
