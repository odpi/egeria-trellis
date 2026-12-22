"""S8g A: values on Curate's Publish table that disagreed with the section showing the same measure (gate walk, 2026-12-14).

A1  filesystem_inventory/directories read 0 over a walk that counted thousands of folders: per-file rows (a folder
    survey's `-and-files` report) list files only, and the reader took them over a newer walk.
A2  file_data_class_match published `established` (which also counts no_match and unmatched_patterned) as "columns
    matching a data class": 471 over a run whose own words said 0 columns match.
A3  narrative_docs said "Not run: no narrative file has been read" when the walk found no narrative file to read.
A4  a table-driven sweep: each filesystem measure's published value equals the value its own section reads, so a field
    name drifting on either side fails here.

Synthetic file system ("lake"); nothing reaches Egeria.
"""
from __future__ import annotations

import pytest

from resource_explorer import publish_table
from resource_explorer.registry import ProjectRegistry
from resource_explorer.surveyors.filesystem import file_class_match, narrative_docs
from tests.test_files2_reach_fork_folder_survey import _fs
from tests.test_files_review_defects_f39_w20 import _inventory_rows
from tests.test_tr106_inventory_reads_re_walks import _re_walk

OLD_ROWS_AT = "2026-11-01T09:00:00"
WALK_AT = "2026-12-14T14:56:00"


@pytest.fixture
def registry(tmp_path):
    return ProjectRegistry(db_path=str(tmp_path / "s8g.db"))


def _per_file_rows(registry, at=OLD_ROWS_AT, n=3):
    """A folder survey's per-file rows, as result_materializer writes them: files only, no folder rows."""
    rows = [{"entry_path": f"/share/folder{i}/file{i}.csv", "entry_name": f"file{i}.csv", "entry_type": "file",
             "size_bytes": 10 * (i + 1), "state": "measured"} for i in range(n)]
    registry.write_detail_rows("filesystem_entries", "lake", at, source="egeria", rows=rows)
    registry.record_step_run("lake", "filesystem_inventory", at, entity_type="filesystem", source="egeria")


def _rows(registry, analysis_id):
    return {r["measure"]: r for r in publish_table.build_rows(registry, "filesystem", "lake")["rows"]
            if r["analysis_id"] == analysis_id}


# ── A1 ──────────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_a1_a_newer_walk_answers_over_older_per_file_rows(registry, tmp_path):
    _re_walk(registry, tmp_path, at=WALK_AT, total_directories=11_640, total_files=52_000)
    _per_file_rows(registry)
    rows = _inventory_rows(registry)
    assert rows["directories"]["value"] == 11_640, "the walk's own folder count, never the per-file rows' 0"
    assert rows["files"]["value"] == 52_000
    assert rows["directories"]["as_of"] == WALK_AT


def test_a1_per_file_rows_alone_say_folders_not_measured_never_zero(registry, tmp_path):
    _fs(registry, tmp_path)
    _per_file_rows(registry)
    rows = _inventory_rows(registry)
    assert rows["files"]["value"] == 3
    d = rows["directories"]
    assert d["value"] is None and d["value_words"] == "—"
    assert d["absence"] == "not_measured" and "list files only" in d["absence_words"]
    assert not d["publishable"]


def test_a1_newer_per_file_rows_still_win_over_an_older_walk(registry, tmp_path):
    _re_walk(registry, tmp_path, at="2026-10-01T00:00:00")
    _per_file_rows(registry, at="2026-12-01T00:00:00")
    assert _inventory_rows(registry)["files"]["value"] == 3


# ── A2 ──────────────────────────────────────────────────────────────────────────────────────────────────────────────

#: The gate walk's run, in its stored shape: 0 matches, 467 no class, 4 patterned, 1,181 inconclusive.
GATE_RUN = {"ran_at": "2026-12-14T15:10:00", "profile_run": "p1", "columns": 1652, "files": 40,
            "verdicts": {"no_match": 467, "unmatched_patterned": 4, "inconclusive": 1181},
            "established": 471, "privacy_relevant": 0, "proposals": 4, "proposals_privacy_relevant": 0,
            "catalog": {"available": True, "data_class_count": 12}}


def _class_match(monkeypatch, run, registry=None):
    m = {**run, "words": file_class_match.run_words(run), "stale": False}
    monkeypatch.setattr(file_class_match, "view", lambda registry, slug: {"run": m, "price": {}, "words": ""})
    if registry is not None:
        registry.record_step_run("lake", "file_data_class_match", run["ran_at"], entity_type="filesystem")
    return m


def test_a2_the_published_count_is_the_columns_that_match_never_established(registry, tmp_path, monkeypatch):
    _fs(registry, tmp_path)
    run = _class_match(monkeypatch, GATE_RUN, registry)
    row = _rows(registry, "file_data_class_match")["file_data_class_match"]
    assert row["value"] == 0, "467 matched no class and 4 have a pattern no class has: none matches"
    assert "0 columns match a data class" in run["words"], "the section's own words"
    assert row["value"] == file_class_match.matching(GATE_RUN["verdicts"])


def test_a2_matches_are_counted_when_there_are_some(registry, tmp_path, monkeypatch):
    _fs(registry, tmp_path)
    some = {**GATE_RUN, "verdicts": {**GATE_RUN["verdicts"], **{v: 2 for v in file_class_match.PROPOSED_VERDICTS}}}
    run = _class_match(monkeypatch, some, registry)
    n = file_class_match.matching(some["verdicts"])
    assert n > 0
    assert _rows(registry, "file_data_class_match")["file_data_class_match"]["value"] == n
    assert f"{n:,} column{'' if n == 1 else 's'} match a data class" in run["words"]


def test_a2_with_egerias_classes_unread_the_count_is_not_measured(registry, tmp_path, monkeypatch):
    _fs(registry, tmp_path)
    _class_match(monkeypatch, {**GATE_RUN, "catalog": {"available": False, "unavailable_reason": "the platform did not answer"}}, registry)
    row = _rows(registry, "file_data_class_match")["file_data_class_match"]
    assert row["value"] is None and row["absence"] == "not_measured"
    assert "the platform did not answer" in row["absence_words"]


# ── A3 ──────────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_a3_a_walk_with_no_narrative_file_says_nothing_to_read_with_its_date(registry, tmp_path, monkeypatch):
    _fs(registry, tmp_path)
    monkeypatch.setattr(narrative_docs, "view", lambda registry, slug: {"run": None})
    monkeypatch.setattr(narrative_docs, "files_to_read", lambda registry, slug: (WALK_AT, []))
    row = _rows(registry, "narrative_docs")["narrative_docs"]
    assert row["value"] is None and row["absence"] == "not_applicable"
    assert row["absence_words"] == "nothing to read · the file detail of 2026-12-14 found no narrative file"
    assert "Not run" not in row["why_not"]


def test_a3_with_no_walk_it_is_still_not_run(registry, tmp_path, monkeypatch):
    _fs(registry, tmp_path)
    monkeypatch.setattr(narrative_docs, "view", lambda registry, slug: {"run": None})
    monkeypatch.setattr(narrative_docs, "files_to_read", lambda registry, slug: None)
    row = _rows(registry, "narrative_docs")["narrative_docs"]
    assert row["absence"] == "not_measured" and row["absence_words"].startswith("Not run")


# ── A4: the sweep ───────────────────────────────────────────────────────────────────────────────────────────────────

#: (analysis, measure, the field of the section's own result that shows the same number). A measure whose field drifts
#: on either side fails here.
SWEEP = [
    ("filesystem_inventory", "files", "total_files"),
    ("filesystem_inventory", "directories", "total_directories"),
    ("filesystem_inventory", "data_files", "total_data_files"),
    ("filesystem_inventory", "total_size", "total_size_bytes"),
]


@pytest.mark.parametrize("analysis, measure, walk_field", SWEEP)
def test_a4_each_inventory_measure_equals_the_stored_walk(registry, tmp_path, analysis, measure, walk_field):
    _re_walk(registry, tmp_path, at=WALK_AT)
    stored = registry.list_filesystem_surveys("lake")[0]["survey_data"][walk_field]
    assert _rows(registry, analysis)[measure]["value"] == stored


def test_a4_every_declared_filesystem_measure_reads_a_field_its_reader_returns(registry, tmp_path, monkeypatch):
    """Field-name drift between a catalogue `value_field` and its reader: each measured filesystem result holds the
    declared field (or holds it as None with a reason), so a renamed field cannot publish a silent 0 or vanish."""
    from resource_explorer.surveyors.analysis_catalog_reader import _load
    from resource_explorer.surveyors.filesystem import survey_definition_adapter as sda

    _re_walk(registry, tmp_path, at=WALK_AT)
    _class_match(monkeypatch, GATE_RUN, registry)
    readers = {"filesystem_inventory": sda._filesystem_inventory_results,
               "file_data_class_match": sda._file_data_class_match_results}
    entries = {e.id: e for e in _load().get("filesystem", []) if e.id in readers}
    assert set(entries) == set(readers)
    for aid, read in readers.items():
        value = read(registry, "lake")
        for m in entries[aid].declaration.measures:
            assert m.value_field in value, f"{aid}/{m.name}: the reader returns no '{m.value_field}'"


# ── the words a row shows, apart from the value it would send ───────────────────────────────────────────────────────

def test_a_count_of_matching_columns_says_out_of_how_many(registry, tmp_path, monkeypatch):
    _fs(registry, tmp_path)
    _class_match(monkeypatch, GATE_RUN, registry)
    row = _rows(registry, "file_data_class_match")["file_data_class_match"]
    assert (row["value"], row["value_words"]) == (0, "0 of 1,652 columns match a data class")


def test_a_shown_value_is_never_a_code_a_bare_list_or_an_unseparated_count():
    shown = publish_table._shown_words
    reach = {"state": "re_only", "sentence": "Only Resource Explorer can read it"}
    assert shown("resource_reachability", "reach", "re_only", "reach state", reach) == "Only Resource Explorer can read it"
    assert shown("survey_price", "survey_price", ["a", "b"], "steps priced", {}) == "2 steps priced"
    assert shown("filesystem_inventory", "files", 19201, "files", {}) == "19,201 files"
    assert shown("x", "y", True, "", {}) == "yes"
    assert shown("x", "y", {"a": 1}, "", {}) == "a dict"
