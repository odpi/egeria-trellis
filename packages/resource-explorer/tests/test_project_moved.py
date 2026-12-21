"""A repository whose own details point to another one, or that is archived, from what is already stored."""
from __future__ import annotations

import asyncio

import pytest

from resource_explorer import project_moved

pytestmark = pytest.mark.usefixtures("signed_in_caller")
NEW = "https://github.com/lfn-cnti/certification"
SAID = f"CNF Certification is now part of the Cloud Native Telcom Initiative's test catalog focus area @ {NEW}"


@pytest.fixture
def reg(tmp_path):
    from resource_explorer.registry import ProjectRegistry

    return ProjectRegistry(db_path=str(tmp_path / "m.db"))


def _repo(reg, description="", **cols):
    from resource_explorer.registry import Project

    if not reg.get("old"):
        reg.add(Project(slug="old", display_name="Old", github_url="https://github.com/cncf/cnf-certification", description=description))
    cols = {"project_slug": "old", "fetched_at": "2026-12-21T10:00:00", "archived": 0, "repo_size_kb": 4, "homepage": NEW, **cols}
    with reg._conn() as conn:
        conn.execute(f"INSERT INTO project_stats ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", tuple(cols.values()))
    return project_moved.notice(reg, reg.get("old"))


def test_a_description_that_says_so_is_quoted_with_the_repository_it_names(reg):
    assert _repo(reg, SAID, homepage="") == {"state": "moved", "to": "lfn-cnti/certification", "url": NEW, "slug": "",
                                            "words": f'Its description says: "{SAID}"'}


def test_a_homepage_in_another_repository_is_not_enough_however_small_this_one_is(reg):
    for size in (0, 1, 40, 120_000):
        assert _repo(reg, "nightly builds", repo_size_kb=size, fetched_at=f"2026-12-21T10:00:{size % 60:02}") is None


def test_an_archived_one_says_what_its_homepage_is(reg):
    got = _repo(reg, "a wiki", archived=1)
    assert (got["words"], got["to"]) == ("This project is archived. Its homepage is", "lfn-cnti/certification")


@pytest.mark.parametrize("homepage", ["", "https://example.org", "https://github.com/orgs/cncf", "https://github.com/cncf",
                                      "https://evil-github.com/a/b", "https://github.com/CNCF/cnf-certification.git",
                                      "https://github.com/cncf/cnf-certification#readme"])
def test_archived_with_no_other_repository_is_only_archived(reg, homepage):
    assert _repo(reg, archived=1, homepage=homepage) == {"state": "archived", "words": "This project is archived"}


def test_a_fork_keeps_the_originals_words_so_they_do_not_count(reg):
    assert _repo(reg, SAID, is_fork=1) is None
    assert _repo(reg, SAID, is_fork=1, archived=1, fetched_at="2026-12-21T11:00:00")["state"] == "archived"


def test_nothing_fetched_says_nothing(reg):
    from resource_explorer.registry import Project

    reg.add(Project(slug="old", display_name="Old", github_url="https://github.com/cncf/cnf-certification", description=SAID))
    assert project_moved.notice(reg, reg.get("old")) is None


@pytest.mark.parametrize("description, to", [
    ("MOVED to https://github.com/a/b", "a/b"),
    ("Superseded by Emanote: https://github.com/a/b.", "a/b"),
    ("[DEPRECATED in favor of github.com/a/b.git] A tool", "a/b"),
    ("Now part of Django 1.3. For a backport see https://github.com/a/b", ""),      # another sentence
    ("A list moved to a wiki " + "x" * 130 + " https://github.com/a/b", ""),        # too far apart
    ("An add-on for https://github.com/a/b", ""),
    ("Moved from https://github.com/a/b", ""),
    ("Moved to https://github.com/cncf/cnf-certification", ""),                       # itself
    ("Moved to https://gitlab.com/a/b", ""),
])
def test_what_counts_as_the_description_saying_so(description, to):
    assert project_moved.named_in(description, "cncf/cnf-certification") == to


def test_the_other_one_already_here_is_named(reg):
    from resource_explorer.registry import Project

    reg.add(Project(slug="cert", display_name="Cert", github_url="https://github.com/LFN-CNTI/certification.git", description=""))
    assert _repo(reg, archived=1, homepage=NEW + "/blob/main/README.md")["slug"] == "cert"


def test_the_home_row_and_the_page_carry_it_and_a_failed_read_is_one_line_on_each(reg, monkeypatch):
    from resource_explorer import start_summary
    from resource_explorer.web.routes import projects

    _repo(reg, SAID)
    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry", lambda *a, **k: reg)
    page = lambda: asyncio.run(projects.get_scouting_overview("old"))  # noqa: E731
    assert start_summary.card(reg, "repo", "old")["moved"]["to"] == page().moved["to"] == "lfn-cnti/certification"

    monkeypatch.setattr(project_moved, "notice", lambda *a: 1 / 0)
    assert "whether the project points to another one" in start_summary.card(reg, "repo", "old")["could_not_read"]
    got = page()
    assert got.moved == project_moved.COULD_NOT_READ and got.slug == "old", "the rest of the page is there"
