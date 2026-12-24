""""How much has changed since the last time this was surveyed": "nothing has changed" only after a real comparison, for a
database and for a repository. Every value is invented."""
from __future__ import annotations

import pytest

from resource_explorer import facts
from resource_explorer.registry import Project
from resource_explorer.surveyors.result_status import MEASURED, NOT_ESTABLISHED, NOTHING_FOUND
from tests.test_surveys_with_different_logins import NARROW, SLUG, registry, survey  # noqa: F401 - the fixture

NOT_YET = "Not measured yet: there is no earlier survey to compare with."


def _database(registry):
    value, state = facts._db_r_changed_since_survey(registry, registry.get_database(SLUG))
    return state, facts._h_change_since_last_survey(value, state)


def test_a_database_with_nothing_to_compare(registry):
    assert _database(registry) == (NOT_ESTABLISHED, NOT_YET)
    survey(registry, 1, "wide")
    assert _database(registry) == (NOT_ESTABLISHED, NOT_YET)


def test_a_database_that_did_not_change_and_one_that_did(registry):
    survey(registry, 1, "wide")
    survey(registry, 2, "wide")
    assert _database(registry) == (NOTHING_FOUND, "Nothing has changed since the last survey (3 analyses compared).")
    survey(registry, 3, "wide", columns=("id", "note", "added"))
    assert _database(registry) == (MEASURED, "1 of 3 analyses compared changed since the last survey: schema_diff.")


def test_a_database_surveyed_with_another_login_could_not_be_told(registry):
    survey(registry, 1, "wide")
    survey(registry, 2, "narrow", **NARROW)
    state, said = _database(registry)
    assert state == NOT_ESTABLISHED
    assert said.startswith("Couldn't tell what changed: the latest survey was made with the login narrow")
    assert "Nothing has changed" not in said


def test_part_of_a_comparison_is_not_the_whole(registry, monkeypatch):
    """The grants could be compared and are the same; the structure could not. That is not "nothing has changed"."""
    from resource_explorer.notification_detector import ChangeResult
    from resource_explorer.surveyors.database import db_change_comparator as c

    survey(registry, 1, "wide")
    survey(registry, 2, "narrow", **NARROW)
    monkeypatch.setitem(c.DATABASE_CHANGE_COMPARATORS, "grant_change", lambda *_: ChangeResult(changed=False))
    state, said = _database(registry)
    assert state == NOT_ESTABLISHED
    assert said.startswith("No change in the 1 analysis that could be compared. Couldn't tell what changed: ")


@pytest.fixture
def repo(registry):
    registry.add(Project(slug="tool", display_name="tool", github_url="https://git.example.org/x/tool"))
    return registry


def _repository(registry):
    value, state = facts._r_changed_since_survey(registry, registry.get("tool"))
    return state, facts._h_change_since_last_survey(value, state)


def _found(registry, day, label):
    registry.upsert_finding("tool", "security_scan", [{"check_name": "secrets", "label": label}],
                            surveyed_at=f"2026-12-{day:02d}T10:00:00+00:00")


def test_a_repository_counts_only_what_was_compared(repo):
    assert _repository(repo) == (NOT_ESTABLISHED, NOT_YET)
    _found(repo, 1, "clean")
    assert _repository(repo) == (NOT_ESTABLISHED, NOT_YET)
    _found(repo, 2, "clean")
    assert _repository(repo) == (NOTHING_FOUND, "Nothing has changed since the last survey (1 analysis compared).")
    _found(repo, 3, "found")
    assert _repository(repo) == (MEASURED, "1 of 1 analysis compared changed since the last survey: security_scan.")


def test_results_that_cannot_be_read_are_said(repo, monkeypatch):
    def broken(*_):
        raise RuntimeError("not readable")

    monkeypatch.setattr("resource_explorer.notification_detector.detect_change", broken)
    assert _repository(repo) == (NOT_ESTABLISHED, "Couldn't tell what changed: some stored results could not be read.")
