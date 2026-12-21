"""Where a repository's own stored details point to another one, and whether it is archived. Read from what is already
stored: no call to GitHub, and nothing is said until the GitHub stats have been fetched.

It says what was read, never that the project "has moved". Two things count: the description says so in words and names the
other repository, or the repository is archived and its homepage is another one. A homepage alone does not count, however
small the repository is: active packages, builds and add-ons also give their main project as their homepage. A fork does not
count either, because it often keeps the original's description and homepage."""
from __future__ import annotations

import logging
import re

log = logging.getLogger(__name__)

_REPO = re.compile(r"(?:https?://)?(?<![\w.-])(?:www\.)?github\.com/([\w-]+)/([\w.-]+)", re.IGNORECASE)
_NOT_AN_ACCOUNT = frozenset({"orgs", "sponsors", "topics", "marketplace", "features", "collections", "apps", "users",
                             "search", "settings", "about", "enterprise", "stars", "login", "readme"})
_SAYS_SO = re.compile(r"\b(?:now part of|(?:moved|migrated|transferred|relocated) (?:over )?(?:in)?to|(?:merged|folded) into"
                      r"|now (?:lives|maintained|developed|hosted|located|available) (?:at|in|under|on)"
                      r"|(?:superseded|replaced) by|in favou?r of)\b", re.IGNORECASE)
_NEAR = 120             # characters from those words to the address: they are about each other only when close
QUOTE_MAX = 200
COULD_NOT_READ = {"state": "unread", "words": "Whether this project points to another one could not be read"}


def _name(m) -> str:
    if not m or m[1].lower() in _NOT_AN_ACCOUNT:
        return ""
    name = m[2].rstrip(".").removesuffix(".git").rstrip(".")
    return f"{m[1]}/{name}" if name else ""


def repo_name(url: str) -> str:
    """"owner/name" when the address is a GitHub repository or a page inside one, else ''."""
    return _name(_REPO.match((url or "").strip()))


def named_in(description: str, here: str) -> str:
    """The repository the description says the project went to, or ''."""
    for said in _SAYS_SO.finditer(description or ""):
        at = _REPO.search(description, said.end())
        between = description[said.end():at.start()] if at else ""
        if not at or len(between) > _NEAR or re.search(r"[.!?]\s", between):
            continue
        to = _name(at)
        if to and to.lower() != here.lower():
            return to
    return ""


def notice(registry, project) -> dict | None:
    """{state: 'moved', words, to, url, slug} (`slug` = the other one when it is registered here, else ''),
    {state: 'archived', words}, or None."""
    stats = registry.get_latest_project_stats(project.slug)
    here = repo_name(getattr(project, "github_url", "") or "")
    if not stats or not here:
        return None
    archived, description = bool(stats.get("archived")), " ".join((getattr(project, "description", "") or "").split())
    to = words = ""
    if not stats.get("is_fork"):
        to = named_in(description, here)
        if to:
            quote = description if len(description) <= QUOTE_MAX else description[:QUOTE_MAX].rstrip() + "…"
            words = f"{'This project is archived. ' if archived else ''}Its description says: \"{quote}\""
        elif archived:
            to = repo_name(stats.get("homepage") or "")
            to = "" if to.lower() == here.lower() else to
            words = "This project is archived. Its homepage is"
    if to:
        url = f"https://github.com/{to}"
        known = registry.get_by_github_url(url)
        return {"state": "moved", "words": words, "to": to, "url": url, "slug": known.slug if known else ""}
    return {"state": "archived", "words": "This project is archived"} if archived else None


def page_notice(registry, project) -> dict | None:
    """`notice` for the repository's page: a failed read is one line there, and the rest of the page still draws."""
    try:
        return notice(registry, project)
    except Exception:  # noqa: BLE001
        log.warning("%s: whether the project points to another one could not be read", project.slug, exc_info=True)
        return dict(COULD_NOT_READ)
