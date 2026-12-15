"""S8g A follow-up and D8: the walk's folder count reads the same on Curate's Publish table and on Walk measures.

The Publish table said "directories 11,870" with no note, while Walk measures said "11,631 folders holding files": the
first is every folder the walk passed below the top (empty ones included), the second the folders with a file at or below
them, the top folder included. Both pages now say the same pair, from one function (`walk_extensions.folder_pair`):
"N folders below the top · M with files at or below them · K with no file at any depth", and the Publish table's value
carries "including K with no file at any depth". Synthetic tree; nothing reaches Egeria.
"""
from __future__ import annotations

import json

import pytest

from resource_explorer.surveyors.filesystem.walk_extensions import folder_pair

pytestmark = pytest.mark.usefixtures("signed_in_caller")


@pytest.fixture
def walked(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from resource_explorer.auth import create_access_token
    from resource_explorer.registry import FileSystemEntity, ProjectRegistry
    from resource_explorer.web.app import app
    from tests.zone_fakes import open_access

    registry = ProjectRegistry(db_path=str(tmp_path / "a2.db"))
    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **k: setattr(self, "__dict__", registry.__dict__) or None)
    open_access(monkeypatch, caller_if_none="folder-tester")
    root = tmp_path / "lake"
    (root / "data" / "2026").mkdir(parents=True)
    (root / "data" / "2026" / "a.csv").write_text("a\n1\n")
    (root / "docs").mkdir()
    (root / "docs" / "x.txt").write_text("x\n")
    (root / "empty" / "deeper").mkdir(parents=True)        # two folders with no file at any depth
    registry.register_filesystem(FileSystemEntity(slug="lake", display_name="Lake", local_mount_point=str(root),
                                                  canonical_mount_point="/x/lake", registered_at="2026-12-01T09:00:00"))
    registry.record_reachability_check("lake", probed_at="2026-12-01T09:30:00+00:00", outcome="re_only",
                                       error_detail=json.dumps({"path": "/x/lake"}))
    headers = {"Authorization": "Bearer " + create_access_token(user_id="folder-tester", egeria_token="t")}
    r = TestClient(app).post("/api/filesystems/lake/folder-survey", headers=headers, json={})
    assert r.status_code == 200, r.text
    return registry


def test_the_publish_table_and_walk_measures_say_the_same_folders(walked):
    from resource_explorer import publish_table
    from resource_explorer.folder_survey_view import extensions_view

    pair = extensions_view(walked, "lake")["folder_pair"]
    # data, data/2026, docs, empty, empty/deeper: 5 below the top; 3 with a file at or below; 2 with none.
    assert (pair["total"], pair["with_files"], pair["no_file"]) == (5, 3, 2)
    assert pair["words"] == "5 folders below the top · 3 with files at or below them · 2 with no file at any depth"
    row = next(r for r in publish_table.build_rows(walked, "filesystem", "lake")["rows"]
               if r["analysis_id"] == "filesystem_inventory" and r["measure"] == "directories")
    assert row["value"] == pair["total"]
    assert row["value_words"].endswith(", including 2 with no file at any depth"), row["value_words"]
    assert str(pair["total"]) in row["value_words"]


def test_the_top_folder_is_not_counted_as_a_folder_with_files():
    pair = folder_pair({"folders_with_files": 1}, 0)
    assert (pair["total"], pair["with_files"], pair["no_file"]) == (0, 0, 0)
    assert pair["note"] == "", "nothing to explain: no note"


def test_a_capped_walk_does_not_say_how_many_hold_no_file():
    pair = folder_pair({"folders_with_files": 11}, 40, capped=True)
    assert pair["no_file"] is None and pair["note"] == ""
    assert "counted, not looked into" in pair["words"]


def test_a_walk_beside_egerias_survey_has_no_total_and_says_only_what_it_measured():
    pair = folder_pair({"folders_with_files": 11}, None)
    assert pair["total"] is None and pair["words"] == "10 with files at or below them"


def test_counts_that_disagree_never_print_a_negative_difference():
    pair = folder_pair({"folders_with_files": 50}, 10)
    assert pair["no_file"] is None and "-" not in pair["words"]


def test_nothing_measured_is_none():
    assert folder_pair(None, None) is None
