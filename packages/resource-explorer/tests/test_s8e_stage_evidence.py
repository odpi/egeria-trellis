"""S8e (2026-12-14): the Home card's needs and its running line.

- A data-class match that found columns with a pattern no data class has counts them as a need ("N columns may need a
  new data class"), linked to Curate's data-class review, which already lists them (fs_review.class_proposals'
  `patterned`). None found, no line.
- A run in flight carries when it started (`in_flight_since`), for the one line "Running: <step> · started <time>".
"""

from __future__ import annotations

import pytest

from resource_explorer import start_summary as ss
from resource_explorer.registry import ActivityEntry, FileSystemEntity, ProjectRegistry

MATCH = "file_data_class_match"


@pytest.fixture
def reg(tmp_path):
    r = ProjectRegistry(db_path=str(tmp_path / "s8e.db"))
    r.register_filesystem(FileSystemEntity(slug="walked", display_name="Walked fs", local_mount_point="/tmp/y",
                                           description="the sweep"))
    with r._conn() as conn:
        conn.execute("UPDATE file_systems SET file_count = 40, data_file_count = 3, last_surveyed_at = ? WHERE slug = ?",
                     ("2026-12-05T10:00:00", "walked"))
    return r


def _match_run(reg, patterned: int, matches=()):
    reg.record_step_run("walked", MATCH, "2026-12-06T09:00:00", entity_type="filesystem",
                        metrics={"ran_at": "2026-12-06T09:00:00", "matches": list(matches),
                                 "verdicts": {"unmatched_patterned": patterned, "no_match": 2}})


def _patterned_needs(card):
    return [n for n in card["needs_you"] if "a new one" in n["words"] or "new data class" in n["words"]]


def test_patterned_columns_are_a_need_linked_to_the_data_class_review(reg):
    _match_run(reg, 4)
    card = ss.card(reg, "filesystem", "walked")
    need, = _patterned_needs(card)
    # W2b K-7: the count and the patterned columns are one statement, never "none found" beside "4 columns may need…".
    assert need["words"] == "no known data class matched; 4 columns look like they need a new one" and need["count"] == 4
    assert card["numbers"][2]["words"] == "no known data class matched"
    assert need["link"] == {"type": "filesystem", "resource": "walked", "stage": "curate", "tab": "curate_structure",
                            "section": "data-classes"}


def test_one_patterned_column_is_said_in_the_singular(reg):
    _match_run(reg, 1)
    need, = _patterned_needs(ss.card(reg, "filesystem", "walked"))
    assert need["words"] == "no known data class matched; 1 column looks like it needs a new one"


def test_patterned_columns_beside_found_kinds_say_how_they_relate(reg):
    """W2b K-7: "1 kind of data found" beside "4 columns may need…" reads as one statement."""
    _match_run(reg, 4, [{"file_path": "a.csv", "column": "id", "matched_qualified_name": "Identifier", "matched_display_name": "Identifier",
                         "matched_guid": "g-id", "verdict": "matched", "established": True}])
    card = ss.card(reg, "filesystem", "walked")
    need, = _patterned_needs(card)
    assert card["numbers"][2]["words"] == "1"
    assert need["words"] == "1 kind of data found; 4 more columns look like they need a new one"


def test_no_patterned_columns_no_line(reg):
    _match_run(reg, 0)
    assert _patterned_needs(ss.card(reg, "filesystem", "walked")) == []


def test_never_matched_no_line(reg):
    assert _patterned_needs(ss.card(reg, "filesystem", "walked")) == []


def test_a_run_in_flight_says_when_it_started(reg):
    reg.write_activity(ActivityEntry(id=None, ts="2026-12-07T23:00:00", operation="survey", intent="scouting",
                                     entity_type="filesystem", entity_slug="walked", status="running",
                                     summary="Walk the folders"))
    card = ss.card(reg, "filesystem", "walked")
    assert card["in_flight"] is True and card["in_flight_words"] == "Walk the folders"
    assert card["in_flight_since"] == "2026-12-07T23:00:00"


def test_nothing_in_flight_has_no_start_time(reg):
    assert ss.card(reg, "filesystem", "walked")["in_flight_since"] is None
