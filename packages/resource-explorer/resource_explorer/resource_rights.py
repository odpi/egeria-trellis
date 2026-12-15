"""Who may remove a registered resource: one rule, asked by every route that removes one, before anything is written.

The project owner's rule (2026-12-14, "b1", amending "b"): a resource has no owner of its own, and removing it from
the registry takes it out of EVERY investigation that holds it, so

- a **admin or curator** (a role in ``CURATOR_ROLES``) may remove it;
- otherwise the caller must be able to change **every investigation that holds it**
  (``investigation_rights.change_rights`` on each), private ones included: owning one of several is not enough;
- a resource **in no investigation** can be removed only by an admin or curator;
- anyone **not signed in** is refused.

A kind an investigation cannot hold (a database server, a discovery source, an open-data portal: not in
``MEMBER_ENTITY_TYPES``) is therefore an admin's or curator's alone, and its refusal says so rather than "in no
investigation".

The removal rule counts every holder, whatever its visibility (``all_holding_investigations``), and its words never name
one: a refusal says only that other investigations also hold it.

P1's "Make it a resource" press adds a resource rather than removing one, so it keeps rule "b": the owner of ANY
investigation holding the parent that the caller can see (``press_refusal``, with its own words).

The routes answer 403 with the words (``require_removal``). ``removal_refusals`` checks a whole set first (a file system
and its parts, ``children=remove``), so a refusal of any one refuses the request and nothing is half-removed.
"""
from __future__ import annotations

from resource_explorer.egeria_roles import with_your_role

#: The words for each kind, as a sentence names it.
KIND_NOUN = {
    "filesystem": "file system",
    "database": "database",
    "repo": "repository",
    "server": "database server",
    "discovery_source": "discovery source",
    "portal": "open-data portal",
    "open_data": "dataset",
}

WORDS = {
    "sign_in": "Sign in to {action}.",
    "no_owner": ("This {kind} is in no investigation, so nobody owns it here: only a member of ResourceExplorerCurators or ResourceExplorerAdmins can "
                 "{action}."),
    "not_owner": "Only the owner of an investigation that holds this {kind}, or a member of ResourceExplorerCurators or ResourceExplorerAdmins, can {action}.",
    "not_every": ("Only a member of ResourceExplorerCurators or ResourceExplorerAdmins, or the owner of every investigation that holds this {kind}, can "
                  "{action}."),
    "others": ("Other investigations also hold this {kind}, so only a member of ResourceExplorerCurators or ResourceExplorerAdmins can {action}. You can "
               "remove it from your own investigation instead."),
    "not_held": ("A {kind} is not held by investigations, so only a member of ResourceExplorerCurators or ResourceExplorerAdmins can {action}."),
    "children": "Nothing was removed: you cannot remove {names}. {words}",
}

#: The action words of a removal.
REMOVE = "remove it"


def is_curator(identity) -> bool:
    """A admin or curator: the role ``curation_access`` overrides with."""
    from resource_explorer.workflows.curate import CURATOR_ROLES

    return (getattr(identity, "role", "") or "").lower() in CURATOR_ROLES


def signed_in(identity) -> bool:
    return not (identity is None or getattr(identity, "auth_source", "") == "anonymous"
                or not getattr(identity, "user_id", ""))


def holding_investigations(registry, entity_type: str, slug: str, identity) -> list[dict]:
    """The investigations holding this resource that this caller can see. A member row keeps the slug it was added
    with, and the registry normalises slugs ('-' to '_'), so both spellings are asked."""
    from resource_explorer.registry import SIGNED_OUT_VIEWER

    # A signed-out caller sees no private investigation; "" (the service view) is never theirs
    uid = identity.user_id if signed_in(identity) else SIGNED_OUT_VIEWER
    seen, out = set(), []
    for s in dict.fromkeys((slug, registry._normalize_slug(slug))):
        for inv in registry.find_entity_investigations(entity_type, s, user_id=uid):
            if inv["investigation_slug"] not in seen:
                seen.add(inv["investigation_slug"])
                out.append(inv)
    return out


def all_holding_investigations(registry, entity_type: str, slug: str) -> list[dict]:
    """EVERY investigation holding this resource, private ones included (asked as the shared identity, which sees all).
    For the decision only: these rows are never shown or named to the caller."""
    from resource_explorer.registry import SHARED_USER_ID

    seen, out = set(), []
    for s in dict.fromkeys((slug, registry._normalize_slug(slug))):
        for inv in registry.find_entity_investigations(entity_type, s, user_id=SHARED_USER_ID):
            if inv["investigation_slug"] not in seen:
                seen.add(inv["investigation_slug"])
                out.append(inv)
    return out


def refusal(registry, entity_type: str, slug: str, identity, *, action: str = REMOVE,
            words: dict | None = None, every: bool = True) -> str:
    """The words refusing this caller ``action`` on this resource, or "" when they may (the rule in the module doc).

    ``every`` (removal, rule b1): the caller must be able to change every holder, visible or not. ``every=False`` is
    P1's press (rule b): any holder the caller can see and change will do. ``words`` overrides any of ``WORDS``."""
    from resource_explorer.investigation_rights import change_rights
    from resource_explorer.member_assets import MEMBER_ENTITY_TYPES

    w = {**WORDS, **(words or {})}
    kind = KIND_NOUN.get(entity_type, entity_type.replace("_", " "))
    if not signed_in(identity):
        return w["sign_in"].format(action=action, kind=kind)
    if is_curator(identity):
        return ""
    if entity_type not in MEMBER_ENTITY_TYPES:
        return with_your_role(w["not_held"].format(action=action, kind=kind), identity)
    if not every:
        held = holding_investigations(registry, entity_type, slug, identity)
        if not held:
            return with_your_role(w["no_owner"].format(action=action, kind=kind), identity)
        if any(change_rights(inv, identity)[0] for inv in held):
            return ""
        return with_your_role(w["not_owner"].format(action=action, kind=kind), identity)
    held = all_holding_investigations(registry, entity_type, slug)
    if not held:
        return with_your_role(w["no_owner"].format(action=action, kind=kind), identity)
    mine = [change_rights(inv, identity)[0] for inv in held]
    if all(mine):
        return ""
    return with_your_role(w["others" if any(mine) else "not_every"].format(action=action, kind=kind), identity)


def removal_refusal(registry, entity_type: str, slug: str, identity=None) -> str:
    """The words refusing this caller the removal of this resource, or "" when they may. ``identity`` defaults to the
    caller of this request (``a2a_auth.caller()``)."""
    if identity is None:
        from resource_explorer.a2a_auth import caller

        identity = caller()
    return refusal(registry, entity_type, slug, identity)


def removal_refusals(registry, targets: list[tuple[str, str]], identity=None) -> dict[str, str]:
    """``{slug: words}`` for every refused target of ``[(entity_type, slug), ...]``; {} when every one may go."""
    if identity is None:
        from resource_explorer.a2a_auth import caller

        identity = caller()
    out = {}
    for entity_type, slug in targets:
        words = refusal(registry, entity_type, slug, identity)
        if words:
            out[slug] = words
    return out


def require_removal(registry, entity_type: str, slug: str) -> None:
    """403 with the words unless this request's caller may remove this resource. Call it after the 404 and before
    any write."""
    from fastapi import HTTPException

    words = removal_refusal(registry, entity_type, slug)
    if words:
        raise HTTPException(status_code=403, detail=words)
