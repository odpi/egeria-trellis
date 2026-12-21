"""A repository that says its project has moved, or is archived, from the stored GitHub stats only."""
from __future__ import annotations

import pytest

from resource_explorer import project_moved

pytestmark = pytest.mark.usefixtures("signed_in_caller")
NEW = "https://github.com/lfn-cnti/certification"


@pytest.fixture
def reg(tmp_path, monkeypatch):
    from resource_explorer.registry import Project, ProjectRegistry

    r = ProjectRegistry(db_path=str(tmp_path / "m.db"))
    r.add(Project(slug="old", display_name="Old", github_url="https://github.com/cncf/cnf-certification", description="now part of another"))
    return r


def _stats(reg, **cols):
    cols = {"project_slug": "old", "fetched_at": "2026-12-21T10:00:00", "archived": 0, "repo_size_kb": 4, "homepage": NEW, **cols}
    with reg._conn() as conn:
        conn.execute(f"INSERT INTO project_stats ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", tuple(cols.values()))
    return project_moved.notice(reg, reg.get("old"))


def test_a_nearly_empty_repository_with_another_as_its_homepage_has_moved(reg):
    assert _stats(reg) == {"state": "moved", "to": "lfn-cnti/certification", "url": NEW, "slug": "",
                           "words": "This project has moved to lfn-cnti/certification"}


def test_nothing_fetched_says_nothing(reg):
    assert project_moved.notice(reg, reg.get("old")) is None


@pytest.mark.parametrize("size, moved", [(50, True), (51, False), (120_000, False), (None, False)])
def test_an_active_project_with_another_repository_as_homepage_says_nothing(reg, size, moved):
    assert bool(_stats(reg, repo_size_kb=size)) is moved


def test_an_archived_repository_has_moved_whatever_its_size(reg):
    assert _stats(reg, archived=1, repo_size_kb=120_000)["state"] == "moved"


@pytest.mark.parametrize("homepage", ["", "https://example.org", "https://github.com/orgs/cncf", "https://github.com/cncf",
                                      "https://github.com/CNCF/cnf-certification.git", "https://github.com/cncf/cnf-certification#readme"])
def test_archived_with_no_new_address_is_only_archived(reg, homepage):
    assert _stats(reg, archived=1, homepage=homepage) == {"state": "archived", "words": "This project is archived"}


def test_the_new_one_already_here_is_named(reg):
    from resource_explorer.registry import Project

    reg.add(Project(slug="cert", display_name="Cert", github_url="https://github.com/LFN-CNTI/certification.git", description=""))
    assert _stats(reg, homepage=NEW + "/blob/main/README.md")["slug"] == "cert"


def test_the_home_row_and_the_page_carry_it_and_an_unread_one_is_said(reg, monkeypatch):
    from resource_explorer import start_summary
    from resource_explorer.web.routes import projects

    assert "moved" not in start_summary.card(reg, "repo", "old")
    _stats(reg)
    assert start_summary.card(reg, "repo", "old")["moved"]["to"] == "lfn-cnti/certification"
    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry", lambda *a, **k: reg)
    import asyncio
    assert asyncio.run(projects.get_scouting_overview("old")).moved["url"] == NEW

    monkeypatch.setattr(project_moved, "notice", lambda *a: 1 / 0)
    assert "whether the project has moved" in start_summary.card(reg, "repo", "old")["could_not_read"]
