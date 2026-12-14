"""Who may remove a registered resource: one rule, asked by every route that removes one, before anything is written.

The project owner's rule (2026-12-14, "b"): a resource has no owner of its own, so

- a **Portal admin or curator** (a role in ``CURATOR_ROLES``) may remove it;
- so may anyone ``investigation_rights.change_rights`` allows on an **investigation that holds it** (its owner);
- a resource **in no investigation** can be removed only by a Portal admin or curator;
- anyone **not signed in** is refused.

A kind an investigation cannot hold (a database server, a discovery source, an open-data portal: not in
``MEMBER_ENTITY_TYPES``) is therefore an admin's or curator's alone, and its refusal says so rather than "in no
investigation".

The holding investigations are the ones this caller can see (``find_entity_investigations``): an investigation that is
private to someone else is never named, and does not make its owner's resource removable by anyone else.

P1's "Make it a resource" press asks the same rule (``sub_resources.press_refusal``), with its own action words.

The routes answer 403 with the words (``require_removal``). ``removal_refusals`` checks a whole set first (a file system
and its parts, ``children=remove``), so a refusal of any one refuses the request and nothing is half-removed.
"""
from __future__ import annotations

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
    "no_owner": ("This {kind} is in no investigation, so nobody owns it here: only a Portal admin or curator can "
                 "{action}."),
    "not_owner": "Only the owner of an investigation that holds this {kind}, or a Portal admin or curator, can {action}.",
    "not_held": ("A {kind} is not held by investigations, so only a Portal admin or curator can {action}."),
    "children": "Nothing was removed: you cannot remove {names}. {words}",
}

#: The action words of a removal.
REMOVE = "remove it"


def is_curator(identity) -> bool:
    """A Portal admin or curator: the role ``curation_access`` overrides with."""
    from resource_explorer.workflows.curate import CURATOR_ROLES

    return (getattr(identity, "role", "") or "").lower() in CURATOR_ROLES


def signed_in(identity) -> bool:
    return not (identity is None or getattr(identity, "auth_source", "") == "anonymous"
                or not getattr(identity, "user_id", ""))


def holding_investigations(registry, entity_type: str, slug: str, identity) -> list[dict]:
    """The investigations holding this resource that this caller can see. A member row keeps the slug it was added
    with, and the registry normalises slugs ('-' to '_'), so both spellings are asked."""
    uid = getattr(identity, "user_id", "") or ""
    seen, out = set(), []
    for s in dict.fromkeys((slug, registry._normalize_slug(slug))):
        for inv in registry.find_entity_investigations(entity_type, s, user_id=uid):
            if inv["investigation_slug"] not in seen:
                seen.add(inv["investigation_slug"])
                out.append(inv)
    return out


def refusal(registry, entity_type: str, slug: str, identity, *, action: str = REMOVE,
            words: dict | None = None) -> str:
    """The words refusing this caller ``action`` on this resource, or "" when they may (the rule in the module doc).
    ``words`` overrides any of ``WORDS`` (P1 keeps its own sign-in sentence)."""
    from resource_explorer.investigation_rights import change_rights
    from resource_explorer.member_assets import MEMBER_ENTITY_TYPES

    w = {**WORDS, **(words or {})}
    kind = KIND_NOUN.get(entity_type, entity_type.replace("_", " "))
    if not signed_in(identity):
        return w["sign_in"].format(action=action, kind=kind)
    if is_curator(identity):
        return ""
    if entity_type not in MEMBER_ENTITY_TYPES:
        return w["not_held"].format(action=action, kind=kind)
    held = holding_investigations(registry, entity_type, slug, identity)
    if not held:
        return w["no_owner"].format(action=action, kind=kind)
    if any(change_rights(inv, identity)[0] for inv in held):
        return ""
    return w["not_owner"].format(action=action, kind=kind)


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
