"""Which login each stored survey of a database was made with, and which two surveys may be compared.

A login sees only what it was granted. Two surveys made with different logins can differ in tables, columns and grants when
nothing in the database changed, so RE never reports that difference as a change: a survey is compared with the newest earlier
one made with the SAME login, and when there is none, RE says it cannot compare.

A survey that did not record its login (Egeria's own, and those stored before RE recorded it) matches only another such survey:
"not recorded" is not evidence that the logins were the same.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable

#: `reason` of a comparison that was not made because the logins differ (beside `insufficient_history`).
DIFFERENT_LOGIN = "different_login"

Key = tuple[str, str]                                   # (surveyed_at, source)


def login_of(survey: dict) -> str:
    return str(survey.get("surveyed_as") or "")


def login_words(login: str) -> str:
    return f"the login {login}" if login else "a login that was not recorded"


def logins(registry, slug: str) -> dict[Key, str]:
    """{(surveyed_at, source): login} of every stored survey, invalid ones included. Reads no survey contents."""
    return {(s.get("surveyed_at") or "", s.get("source") or "local"): login_of(s)
            for s in registry.get_database_surveys(slug, include_invalid=True, with_survey_data=False)}


def cannot_compare_words(login: str) -> str:
    return (f"Couldn't tell what changed: the latest survey was made with {login_words(login)}, and no earlier one was made with the same login. Different "
            f"logins can see different things, so this is not a finding that the database changed, or that it did not.")


def pair(keys: Iterable[Key], made_with: dict[Key, str], load: Callable[[str, str], object | None]
         ) -> tuple[list, bool]:
    """(the newest snapshot and the newest earlier one of the same login, was one of another login passed over).

    `keys` newest first. `load(surveyed_at, source)` returns the snapshot, or None when that survey carries none of the rows the
    comparison needs."""
    found: list = []
    login, other = "", False
    for key in keys:
        same = not found or made_with.get(key, "") == login
        if not same and other:
            continue                                    # one of another login is known already: do not read this one too
        snapshot = load(*key)
        if snapshot is None:
            continue
        if not same:
            other = True
            continue
        found.append(snapshot)
        login = made_with.get(key, "")
        if len(found) == 2:
            break
    return found, other
