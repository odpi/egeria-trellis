"""TR-107 P1: one read of a file system's survey rows per request.

GET /api/filesystems/{slug}/folder-survey reached `list_filesystem_surveys` 7 times and `get_latest_filesystem_survey`
3 times per request (S0-5, method.txt), and every one decoded every survey_data blob it returned: on egeria_v6 about
100 MB a read. The callers (folder_survey_view, walk_derived, narrative_docs, fs_review) all take the registry as a
parameter, so a route hands them `SurveyMemo(registry)` instead and each reads the rows once.

**Scope: one request.** The memo is a field of a wrapper the route handler builds and drops when it returns. It is never
stored in a module global, a context variable or a cache, so nothing read in one request is seen by the next, and two
concurrent requests each have their own.

**The newest row** (`get_latest_filesystem_survey`) is taken from the memo by the id the registry's own id-only query
returns (`latest_filesystem_survey_id`, the same WHERE and ORDER BY as `get_latest_filesystem_survey`). The row it picks
is the base method's, ties on surveyed_at included, and nothing is decoded a second time.

**Writes** to filesystem_surveys through the wrapper drop the memo first (`SURVEY_WRITERS`); the GET routes write none.
Everything else is the real registry's, passed through. The wrapper is not a ProjectRegistry subclass.
"""
from __future__ import annotations

#: The ProjectRegistry methods that write filesystem_surveys: add_filesystem_survey (INSERT) and remove_filesystem (its
#: DELETE of the file system's survey rows). A call to either through the wrapper drops the memo before it runs.
SURVEY_WRITERS = frozenset({"add_filesystem_survey", "remove_filesystem"})


class SurveyMemo:
    """A request-scoped view of a ProjectRegistry that reads each file system's survey rows at most once."""

    def __init__(self, registry):
        self._registry = registry
        self._rows: dict[str, list[dict]] = {}

    def _key(self, fs_slug: str) -> str:
        return self._registry._normalize_slug(fs_slug)

    def list_filesystem_surveys(self, fs_slug: str) -> list[dict]:
        """The real method's rows, read on the first call for this file system; later calls get the same rows in a new
        list (the rows themselves are shared: no caller on the two routes mutates them)."""
        key = self._key(fs_slug)
        if key not in self._rows:
            self._rows[key] = self._registry.list_filesystem_surveys(fs_slug)
        return list(self._rows[key])

    def get_latest_filesystem_survey(self, fs_slug: str) -> dict | None:
        """The row the real method would return, picked from the memo by id: no second read, no second decode."""
        wanted = self._registry.latest_filesystem_survey_id(fs_slug)
        if wanted is None:
            return None
        row = next((r for r in self.list_filesystem_surveys(fs_slug) if r.get("id") == wanted), None)
        # A row written after the memo was filled (not through this wrapper) is read the old way, never guessed.
        return row if row is not None else self._registry.get_latest_filesystem_survey(fs_slug)

    def newest_narratives_survey(self, fs_slug: str) -> dict | None:
        """TR-107 D-107-9: the row `ProjectRegistry.newest_narratives_survey` returns. If this request already holds the
        file system's rows, it is picked from them by the same rule (stable sort on surveyed_at, descending, the first
        with a `folder_narratives` list): no read, no decode. Otherwise the registry's cheap read runs and the memo is
        not filled (a full list is never forced). A read: not in SURVEY_WRITERS."""
        key = self._key(fs_slug)
        if key not in self._rows:
            return self._registry.newest_narratives_survey(fs_slug)
        for row in sorted(self._rows[key], key=lambda r: r.get("surveyed_at") or "", reverse=True):
            if isinstance((row.get("survey_data") or {}).get("folder_narratives"), list):
                return row
        return None

    def __getattr__(self, name: str):
        attr = getattr(self._registry, name)
        if name in SURVEY_WRITERS:
            def write(*args, **kwargs):
                self._rows.clear()
                return attr(*args, **kwargs)
            return write
        return attr
