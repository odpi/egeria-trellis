"""Whether a repository says its project now lives in another one, or is archived. Read from the newest stored GitHub stats
only: no call to GitHub, and nothing is said until they have been fetched.

"Moved" needs two things: GitHub's homepage field names a different repository on GitHub, and this one is archived or
nearly empty. The first alone is not enough: live projects also give another repository as their homepage."""
from __future__ import annotations

import re

# GitHub's size for the repository, in KB. Chosen from GitHub's own data (2026-12-21): of the repositories sampled whose
# homepage is another repository, all of the unarchived ones up to 50 KB were signposts; the smallest live project was 64 KB.
NEARLY_EMPTY_KB = 50

_REPO = re.compile(r"^(?:https?://)?(?:www\.)?github\.com/([\w-]+)/([\w.-]+)", re.IGNORECASE)
_NOT_AN_ACCOUNT = frozenset({"orgs", "sponsors", "topics", "marketplace", "features", "collections", "apps", "users",
                             "search", "settings", "about", "enterprise", "stars"})


def repo_name(url: str) -> str:
    """"owner/name" when the address is a GitHub repository or a page inside one, else ''."""
    m = _REPO.match((url or "").strip())
    if not m or m[1].lower() in _NOT_AN_ACCOUNT:
        return ""
    name = m[2].removesuffix(".git").rstrip(".")
    return f"{m[1]}/{name}" if name else ""


def notice(registry, project) -> dict | None:
    """{state: 'moved', to, url, slug, words} (`slug` = the new one when it is registered here, else ''),
    {state: 'archived', words}, or None."""
    stats = registry.get_latest_project_stats(project.slug)
    here = repo_name(getattr(project, "github_url", "") or "")
    if not stats or not here:
        return None
    to = repo_name(stats.get("homepage") or "")
    archived, size = bool(stats.get("archived")), stats.get("repo_size_kb")
    if to and to.lower() != here.lower() and (archived or (size is not None and size <= NEARLY_EMPTY_KB)):
        url = f"https://github.com/{to}"
        known = registry.get_by_github_url(url)
        return {"state": "moved", "to": to, "url": url, "slug": known.slug if known else "", "words": f"This project has moved to {to}"}
    return {"state": "archived", "words": "This project is archived"} if archived else None
