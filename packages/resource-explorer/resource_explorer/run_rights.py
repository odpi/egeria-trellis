"""Who may see a queued run, and who may cancel one: one rule for every kind, asked by the routes in `web/routes/runs.py`.

**See.** A run on a resource in someone else's private investigation is hidden: left out of the list, and unknown by its
id. The person who asked for the run always sees it. Whether a resource is private is `private_owner_for_entity`, the
check that decides where its artifacts are written. What cannot be read counts as hidden.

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

log = logging.getLogger(__name__)

SIGN_IN = "Sign in to cancel a run."
NOT_YOURS = ("Only the person who asked for this run, someone who may start work on every resource it runs on, or a member "
             "of ResourceExplorerCurators or ResourceExplorerAdmins, can cancel it.")
NOT_YOURS_NO_RESOURCE = ("Only the person who asked for this run, or a member of ResourceExplorerCurators or "
                         "ResourceExplorerAdmins, can cancel it.")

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
        self._private: dict[tuple[str, str], bool] = {}
        self._reader = None

    def asked_for(self, run: dict) -> bool:
        return bool(self.person) and run.get("requested_by") == self.person

    def _is_anothers(self, entity_type: str, slug: str) -> bool:
        """In a private investigation of someone else's. A member row keeps the slug it was added with, and the registry
        normalises slugs ('-' to '_'), so each spelling is asked."""
        key = (entity_type, slug)
        if key not in self._private:
            plain = self.registry._normalize_slug(slug)
            owners = {self.registry.private_owner_for_entity(entity_type, s)
                      for s in dict.fromkeys((slug, plain, plain.replace("_", "-")))} - {""}
            self._private[key] = bool(owners) and self.person not in owners
        return self._private[key]

    def hidden(self, run: dict) -> bool:
        """This run is not theirs to know about. What cannot be read is hidden, and the log names nothing."""
        if self.asked_for(run):
            return False
        try:
            return any(self._is_anothers(*r) for r in resources_of(self.registry, run))
        except Exception as exc:  # noqa: BLE001 - fail closed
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
