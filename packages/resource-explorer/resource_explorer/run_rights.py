"""Who may see a queued run or an activity row, and who may cancel a run: one rule for every kind, asked by the routes in
`web/routes/runs.py`, `web/routes/activity.py` and `discovery.py`'s import status, and by the chat agents that list activity.

**See.** A run on a resource in someone else's private investigation is hidden: left out of the list, and unknown by its
id. The person who asked for the run always sees it. Whether a resource is private is `private_owner_for_entity`, the
check that decides where its artifacts are written (`private_owners` reads the same for all at once). What cannot be read
counts as hidden. An activity row follows the same rule, with its `actor` as the person who asked (project owner,
2026-12-15); `ON_NO_RESOURCE` says which kinds of row are about no resource.

**Cancel** (project owner, 2026-12-15). The person who asked for the run, or someone who may start work (`start_action`)
on its resource: on every one of them, when it names several. A run on no resource, and a rebuild of a chat index (which
an admin starts, not whoever may start work there), is cancelled by the person who asked or by an admin or curator.

The worker, the registry's own reads and the shell commands do not come through here.
"""
from __future__ import annotations

import json
import logging

from resource_explorer import first_index
from resource_explorer.resource_rights import is_curator, signed_in
from resource_explorer.resource_types import MEMBER_RESOURCE_TYPES

log = logging.getLogger(__name__)

SIGN_IN = "Sign in to cancel a run."
NOT_YOURS = ("Only the person who asked for this run, someone who may start work on every resource it runs on, or a member "
             "of ResourceExplorerCurators or ResourceExplorerAdmins, can cancel it.")
NOT_YOURS_NO_RESOURCE = ("Only the person who asked for this run, or a member of ResourceExplorerCurators or "
                         "ResourceExplorerAdmins, can cancel it.")

NOT_YOURS_UNTIED = ("No run in progress here goes with this step, so only a member of ResourceExplorerCurators or "
                    "ResourceExplorerAdmins can cancel it.")

NOT_READABLE = ("What one of the runs in progress works on could not be read, so it is not known whose step this is: only a "
                "member of ResourceExplorerCurators or ResourceExplorerAdmins can cancel it.")

#: What each kind of run works on, when its target does not say (`entity_type`, or `kind` for a check for changes).
#: None: the run is on no resource. Every kind in `ProjectRegistry.RUN_KINDS` is here; a test holds the two equal.
RESOURCE_OF_KIND = {
    "analysis_run": "repo", "stage_batch": "repo", "scouting_scan": "repo", "curate_commit": "repo",
    "materialize_components": "repo", "publish_architecture": "repo", "repo_publish_chain": "repo", "first_index": "repo",
    "reindex": "repo", "survey_definition_run": "repo", "change_check_run": "repo",
    "database_analysis_run": "database", "database_chain_run": "database", "catalogue_commit": "database",
    "engine_action": "database",
    "filesystem_analysis_run": "filesystem", "filesystem_press_run": "filesystem",
    "open_data_analysis_run": "open_data",
    "discovery_expand": None,
}
#: The kinds of activity row that are about no resource, and why each is shown to everyone. A kind that is neither here
#: nor what an investigation can hold, an investigation or a work list, is hidden from all but its actor; a test holds
#: the list to what RE writes.
ON_NO_RESOURCE = {
    "ui": "a person's change of look",
    "registry": "an Egeria Alignment step over the whole registry",
    "egeria": "what RE set up in Egeria for itself (data classes, investigation purposes, its surveys)",
    "governance_engine": "which engine runs a kind of work",
    "open_data_portal": "a portal being added or read, not a dataset of it",
    "dr_egeria_document": "a Dr.Egeria document run on this host",
    "catalog": "a question the catalog does not answer, raised when no resource was in scope",
    "discovery_source": "a place to look for repositories",
    "portal": "an open data portal's settings",
    "server": "a database server, not a database on it",
    "reindex_run": "a rebuild that could not be recorded, named by its run id only",
    "rfa": "an answer to a request that could not be recorded, named by neither",
    "rfa_dismissal": "a dismissal that could not be recorded, named by neither",
}
#: Started by an admin whatever the resource's own rule says, so the start rule does not decide who may cancel one.
ADMIN_STARTED = frozenset({"reindex"})


class RunNotReadable(Exception):
    """What a run works on could not be read."""


def resources_of(registry, run: dict) -> list[tuple[str, str]]:
    """Every (entity type, slug) this run works on; `[]` when it is on none. Raises `RunNotReadable`."""
    try:
        target = json.loads(run.get("target") or "{}")
        if not isinstance(target, dict):
            raise TypeError("the target is not an object")
        kind = run["kind"]
        of = RESOURCE_OF_KIND[kind]
        found = []
        if of is not None and target.get("slug"):
            said = target.get("kind") if kind == "change_check_run" else target.get("entity_type")
            found.append((str(said or of), str(target["slug"])))
        for t in (target.get("action_targets") or []) if kind == "engine_action" else []:
            found.extend(registry.resources_for_asset_guid(t.get("guid") or ""))
    except Exception as exc:  # noqa: BLE001 - the callers fail closed on it
        raise RunNotReadable(type(exc).__name__) from exc
    return list(dict.fromkeys(found))


class Viewer:
    """The person asking, for one request: what is private and what they may start are each asked once per resource."""

    def __init__(self, registry, identity):
        self.registry, self.identity = registry, identity
        self.person = identity.user_id if signed_in(identity) else ""
        self._read: dict = {}

    def asked_for(self, run: dict) -> bool:
        return bool(self.person) and run.get("requested_by") == self.person

    def _once(self, name: str, read):
        """What `read` answers, read once for the request. A failure is kept too: every row it decides is then hidden."""
        if name not in self._read:
            try:
                self._read[name] = read()
            except Exception as exc:
                self._read[name] = exc
        if isinstance(self._read[name], Exception):
            raise self._read[name]
        return self._read[name]

    def _private_owners(self) -> dict[tuple[str, str], set[str]]:
        """{(entity type, slug): owners}. A member row keeps the slug it was added with, and the registry normalises slugs
        ('-' to '_'), so every spelling of one resource is one key here."""
        out: dict[tuple[str, str], set[str]] = {}
        for (entity_type, slug), owner in self.registry.private_owners().items():
            out.setdefault((entity_type, self.registry._normalize_slug(slug)), set()).add(owner)
        return out

    def _is_anothers(self, entity_type: str, slug: str) -> bool:
        """In a private investigation of someone else's."""
        owners = self._once("owners", self._private_owners).get((entity_type, self.registry._normalize_slug(slug)))
        return bool(owners) and self.person not in owners

    def _may_see_investigation(self, slug: str) -> bool:
        """One that exists and is theirs to see: nothing shows that one no longer there was ever public."""
        from resource_explorer.registry import SIGNED_OUT_VIEWER

        return slug in self._once(
            "investigations", lambda: self.registry.investigations_visible_to(self.person or SIGNED_OUT_VIEWER))

    def _may_see_work_list(self, slug: str) -> bool:
        """As the work lists page: every list but one linked to an investigation they may not see (TR-147)."""
        lists = self._once("work lists", self.registry.work_list_investigations)
        return slug in lists and (not lists[slug] or self._may_see_investigation(lists[slug]))

    def may_see_row(self, row: dict, by: str = "actor") -> bool:
        """Whether an activity row (or a dismissal, whose person is in `by`) is theirs to know about."""
        if self.person and row.get(by) == self.person:
            return True
        entity_type, slug = row.get("entity_type") or "", (row.get("entity_slug") or "").strip()
        try:
            if entity_type in MEMBER_RESOURCE_TYPES:
                if not slug:                              # about no one resource (a batch, a queue), except a lost
                    return row.get("operation") != "decision"    # decision: that one says which only in its words
                return not self._is_anothers(entity_type, slug)
            if entity_type == "investigation":
                return self._may_see_investigation(slug)
            if entity_type == "work_list":
                return self._may_see_work_list(slug)
            return entity_type in ON_NO_RESOURCE
        except Exception as exc:
            if "said" not in self._read:                  # once for the request, not once a row
                self._read["said"] = True
                log.warning("activity: could not check what is private (%s): those rows are hidden", type(exc).__name__)
            return False

    def hidden(self, run: dict) -> bool:
        """This run is not theirs to know about. What cannot be read is hidden, and the log names nothing."""
        if self.asked_for(run):
            return False
        try:
            return any(self._is_anothers(*r) for r in resources_of(self.registry, run))
        except Exception as exc:
            log.warning("runs: could not check whether run %s is private (%s)", run.get("id"), type(exc).__name__)
            return True

    def cancel_refusal(self, run: dict | None) -> tuple[int, str] | None:
        """(status, words) refusing this person the cancel of this run, or None. 404 has no words: the route says what it
        says of an unknown run."""
        from resource_explorer.egeria_roles import with_your_role
        from resource_explorer.workflows.egeria_work_access import start_refusal
        from resource_explorer.zone_access import EgeriaAccessReader

        if not self.person:
            return 401, SIGN_IN
        if run is None or self.hidden(run):
            return 404, ""
        if self.asked_for(run) or is_curator(self.identity):
            return None
        resources = resources_of(self.registry, run)          # readable: `hidden` has just read it
        if not resources or run["kind"] in ADMIN_STARTED:
            return 403, with_your_role(NOT_YOURS_NO_RESOURCE, self.identity)
        reader = EgeriaAccessReader()
        if not any(start_refusal(self.registry, entity_type, slug, reader=reader) for entity_type, slug in resources):
            return None
        words = first_index.NOT_YOURS if run["kind"] == first_index.RUN_KIND else NOT_YOURS
        return 403, with_your_role(words, self.identity)


def flow_run_cancel_refusal(viewer: Viewer, entity_type: str, slug: str) -> tuple[int, str] | None:
    """`Viewer.cancel_refusal` for a Prefect flow run, which says what it works on and not which run started it. It goes
    with the runs in progress on that resource: whoever may cancel every one of them may cancel it. With none (a schedule's
    own work, or a step left behind), or while what any run in progress works on cannot be read, only a curator or an admin
    may. One that goes with a run hidden from the person is unknown (404) before any of that."""
    from resource_explorer.egeria_roles import with_your_role

    if not viewer.person:
        return 401, SIGN_IN
    registry, tied, unread = viewer.registry, [], False
    plain = registry._normalize_slug(slug)
    for run in [r for state in registry._RUN_ACTIVE_STATES for r in registry.list_runs(state=state, limit=10_000)]:
        try:
            if any(t == entity_type and registry._normalize_slug(s) == plain for t, s in resources_of(registry, run)):
                tied.append(run)
        except RunNotReadable:            # the step may be this one's
            unread = True
    refusals = [r for r in map(viewer.cancel_refusal, tied) if r is not None]
    hidden = next((r for r in refusals if r[0] == 404), None)
    if hidden:
        return hidden
    if (unread or not tied) and not is_curator(viewer.identity):
        return 403, with_your_role(NOT_READABLE if unread else NOT_YOURS_UNTIED, viewer.identity)
    return refusals[0] if refusals else None


def rows_for_the_person_asking(registry):
    """`keep` for `registry.list_activity`, for code that serves both a person and RE itself (the chat agents): the rows
    the person may see, signed out included. None, every row, when no person and no web request is behind the call."""
    from resource_explorer.a2a_auth import caller
    from resource_explorer.registry import SHARED_USER_ID, viewer_user_id

    return None if viewer_user_id() == SHARED_USER_ID else Viewer(registry, caller()).may_see_row


def visible_runs(viewer: Viewer, *, state: str | None, kind: str | None, limit: int) -> list[dict]:
    """The newest `limit` runs this person may see. Hidden ones are taken out before the limit, so a page is short only
    when there are no more, and nothing says how many were left out."""
    ask = max(limit, 1)
    while True:
        rows = viewer.registry.list_runs(state=state, kind=kind, limit=ask)
        seen = [r for r in rows if not viewer.hidden(r)]
        if len(seen) >= limit or len(rows) < ask:
            return seen[:limit]
        ask *= 4
