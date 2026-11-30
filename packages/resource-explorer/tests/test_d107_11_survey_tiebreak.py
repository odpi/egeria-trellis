"""D-107-11 / D-107-12: a deterministic tie-break for the newest file-system survey row.

Every reader of `filesystem_surveys` by `surveyed_at` orders `surveyed_at DESC, id DESC`: among rows with the same
`surveyed_at`, the later-written row (the larger id) is the newest. The two "latest" reads (D-107-11) and the list and
the narratives read (D-107-12) agree, so the summary, the folder-survey card, the publish, the RE-walk tile and the
narratives all name the same row of a tie.

Offline: a temp SQLite registry and synthetic rows. The order the engine returned before the change is printed by the
list test's message when it fails, so a run on the base shows what it actually did.
"""
from __future__ import annotations

import pytest

from resource_explorer.registry import FileSystemEntity, ProjectRegistry
from resource_explorer.survey_memo import SurveyMemo
from resource_explorer.surveyors.filesystem import narrative_docs as nd

SLUG = "tie_fs"
OLD, T, NEW = "2026-11-01T00:00:00+00:00", "2026-11-02T00:00:00+00:00", "2026-11-03T00:00:00+00:00"


@pytest.fixture
def registry(tmp_path):
    reg = ProjectRegistry(db_path=str(tmp_path / "tiebreak.db"))
    (tmp_path / "mount").mkdir()
    reg.register_filesystem(FileSystemEntity(slug=SLUG, display_name="tie", local_mount_point=str(tmp_path / "mount")))
    return reg


def _walk(registry, at, tag, *, seconds, capped):
    """An RE-led walk row as the folder survey stores it, told apart by `tag` in every reader's output."""
    registry.add_filesystem_survey(SLUG, at, {
        "surveyed_at": at, "total_files": 3, "total_data_files": 1, "tag": tag,
        "surveyed_by": {"surveyor": "re", "reach": {}},
        "walk_limits": {"walk_seconds": seconds, "capped": capped, "machine": "test"},
        "walk_extensions": {"run_id": at},
        "folder_narratives": [{"folder": tag, "file": f"{tag}/README.md", "title": tag, "description": "d",
                               "status": "proposal"}]})


def _ids(registry):
    return [(r["id"], r["surveyed_at"], r["survey_data"].get("tag")) for r in registry.list_filesystem_surveys(SLUG)]


@pytest.fixture
def tie(registry):
    """An older row, then two rows at the same newest surveyed_at: 'first' (smaller id), then 'second' (larger id)."""
    _walk(registry, OLD, "old", seconds=0.5, capped=False)
    _walk(registry, T, "first", seconds=1.0, capped=False)
    _walk(registry, T, "second", seconds=2.0, capped=True)
    rows = {r["survey_data"]["tag"]: r["id"] for r in registry.list_filesystem_surveys(SLUG)}
    assert rows["second"] > rows["first"], "ids are written in order"
    return rows


# ── D-107-11: the two "latest" reads ─────────────────────────────────────────────────────────────────────────────

def test_get_latest_returns_the_larger_id_of_a_tie(registry, tie):
    latest = registry.get_latest_filesystem_survey(SLUG)
    assert latest["id"] == tie["second"], f"engine order was {_ids(registry)}"
    assert latest["survey_data"]["tag"] == "second"


def test_latest_id_names_the_same_row_as_get_latest_on_a_tie(registry, tie):
    assert registry.latest_filesystem_survey_id(SLUG) == tie["second"]
    memo = SurveyMemo(registry)
    assert memo.get_latest_filesystem_survey(SLUG)["id"] == tie["second"]
    assert memo.get_latest_filesystem_survey(SLUG) == registry.get_latest_filesystem_survey(SLUG)


def test_unequal_times_are_unchanged(registry):
    _walk(registry, NEW, "newer-written-first", seconds=1.0, capped=False)       # the smaller id, the later time
    _walk(registry, OLD, "older-written-second", seconds=2.0, capped=False)      # the larger id, the earlier time
    assert registry.get_latest_filesystem_survey(SLUG)["survey_data"]["tag"] == "newer-written-first"
    assert [t for _, _, t in _ids(registry)] == ["newer-written-first", "older-written-second"]
    assert registry.latest_filesystem_survey_id(SLUG) == registry.get_latest_filesystem_survey(SLUG)["id"]


def test_no_rows_is_none(registry):
    assert registry.get_latest_filesystem_survey(SLUG) is None
    assert registry.latest_filesystem_survey_id(SLUG) is None
    assert SurveyMemo(registry).get_latest_filesystem_survey(SLUG) is None
    assert registry.list_filesystem_surveys(SLUG) == []
    assert registry.newest_narratives_survey(SLUG) is None


# ── D-107-12: the list and the narratives read ───────────────────────────────────────────────────────────────────

def test_the_list_puts_the_larger_id_first_among_ties(registry, tie):
    order = _ids(registry)
    assert [t for _, _, t in order] == ["second", "first", "old"], f"engine order was {order}"


def test_newest_narratives_survey_and_the_reference_pick_the_same_tied_row(registry, tie):
    ref = nd._newest_narratives_reference(registry, SLUG)
    assert ref[1][0]["folder"] == "second"
    assert registry.newest_narratives_survey(SLUG)["id"] == tie["second"]
    assert nd.newest_narratives(registry, SLUG) == ref
    assert nd.newest_narratives(SurveyMemo(registry), SLUG) == ref                 # the memo, empty: delegates
    memo = SurveyMemo(registry)
    memo.list_filesystem_surveys(SLUG)
    assert nd.newest_narratives(memo, SLUG) == ref                                 # the memo, filled: in memory


def test_every_newest_reader_agrees_on_a_tie(registry, tie):
    from resource_explorer import folder_survey_view
    from resource_explorer.surveyors.filesystem import walk_derived
    from resource_explorer.web.routes import survey_definitions

    second = tie["second"]
    assert registry.get_latest_filesystem_survey(SLUG)["id"] == second
    assert registry.list_filesystem_surveys(SLUG)[0]["id"] == second
    assert folder_survey_view._re_candidate(registry, SLUG)["limits"]["walk_seconds"] == 2.0     # the folder-survey card
    assert survey_definitions.newest_re_walk(registry, SLUG)["capped"] is True                  # the RE-walk tile
    assert walk_derived._newest_walk(registry, SLUG)["tag"] == "second"                         # the walk's limits
    assert nd.newest_narratives(registry, SLUG)[1][0]["folder"] == "second"                     # the review's proposals
