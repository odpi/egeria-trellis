"""Who may change an investigation (W8 row 24): its owner, or an admin or curator. Nobody else.

Until this rule, only Delete checked the caller (``investigation_delete.delete_rights``). Every other write route on
``/api/investigations/{slug}`` answered "404 if missing" and then wrote: a signed-in person who was not the owner could
add or remove members, close, suspend or reopen it, set dispositions, bind it to an Egeria Project, or PATCH it,
which includes ``visibility``, so they could make someone's private investigation shared. The screen hid some of
those presses (S8b); the server did not refuse them.

One rule, written once, used by Delete and by every other write route (``web/routes/investigations.py``):

- **owner**: the signed-in user whose id equals the investigation's ``created_by``;
- **admin**: a signed-in user whose role (``egeria_roles``: their Egeria groups) is in ``CURATOR_ROLES`` (the override ``curation_access`` uses);
- **anyone else**, and anyone not signed in, is refused, with words. An investigation with no recorded owner is an
  admin's alone.

Visibility is not this module's question: a private investigation is not readable by anyone but its owner
(``ProjectRegistry.get_investigation``), so a route answers 404 for it before this rule is asked, exactly as
``GET /api/investigations/{slug}`` does.
"""
from __future__ import annotations

from resource_explorer.egeria_roles import with_your_role

#: The words of a refused change (403). Delete keeps its own (``investigation_delete.WORDS``), same rule.
CHANGE_WORDS = {
    "sign_in": "Sign in to change an investigation.",
    "not_yours": "Only the person who created this investigation, or a member of ResourceExplorerCurators or ResourceExplorerAdmins, can change it.",
    "ownerless": "This investigation has no recorded owner, so only a member of ResourceExplorerCurators or ResourceExplorerAdmins can change it, "
                 "or give it an owner.",
}

#: The words of a refused set-owner (403): only an admin or curator assigns an owner.
OWNER_WORDS = {
    "sign_in": "Sign in to set an investigation's owner.",
    "not_admin": "Only a member of ResourceExplorerCurators or ResourceExplorerAdmins can set an investigation's owner.",
}


def rights(inv: dict, identity, words: dict) -> tuple[bool, str]:
    """``(allowed, words)`` for this caller on this investigation; words are "" when allowed.

    ``identity`` is ``a2a_auth.caller()``. ``words`` holds ``sign_in``, ``not_yours`` and ``ownerless``."""
    from resource_explorer.workflows.curate import CURATOR_ROLES

    if identity is None or getattr(identity, "auth_source", "") == "anonymous" or not getattr(identity, "user_id", ""):
        return False, words["sign_in"]
    if (getattr(identity, "role", "") or "").lower() in CURATOR_ROLES:
        return True, ""
    owner = (inv.get("created_by") or "").strip()
    if owner and owner == identity.user_id:
        return True, ""
    return False, with_your_role(words["not_yours"] if owner else words["ownerless"], identity)


def change_rights(inv: dict, identity) -> tuple[bool, str]:
    """May this caller change this investigation? The rule every write route asks."""
    return rights(inv, identity, CHANGE_WORDS)


def caller_refusal(inv: dict) -> str:
    """The signed-in caller's refusal words for changing ``inv``, or "" when they may. For a route outside
    ``/api/investigations`` that changes an investigation's scope (a work list's add-to-investigation, a repair's
    drop-membership): it answers 403 with these words, before it writes anything."""
    from resource_explorer.a2a_auth import caller

    return change_rights(inv, caller())[1]


def is_admin(identity) -> bool:
    """A signed-in admin or curator (``CURATOR_ROLES``): may change any investigation and set its owner."""
    from resource_explorer.workflows.curate import CURATOR_ROLES

    return (identity is not None and getattr(identity, "auth_source", "") != "anonymous"
            and bool(getattr(identity, "user_id", "")) and (getattr(identity, "role", "") or "").lower() in CURATOR_ROLES)


def owner_rights(identity) -> tuple[bool, str]:
    """May this caller set an investigation's owner? Only an admin or curator."""
    if identity is None or getattr(identity, "auth_source", "") == "anonymous" or not getattr(identity, "user_id", ""):
        return False, OWNER_WORDS["sign_in"]
    return (True, "") if is_admin(identity) else (False, with_your_role(OWNER_WORDS["not_admin"], identity))


def page_rights(inv: dict, identity) -> dict:
    """What the investigation page may offer this caller, asked once from the same rules the write routes use:
    ``can_change`` with the refusal's ``words`` (shown once, near the top), ``can_delete`` with Delete's own words
    (``investigation_delete.delete_rights``), and ``can_set_owner``."""
    from resource_explorer.investigation_delete import delete_rights

    allowed, words = change_rights(inv, identity)
    may_delete, delete_words = delete_rights(inv, identity)     # Delete's own rule and words, as its route asks
    return {"can_change": allowed, "words": words, "can_delete": may_delete, "delete_words": delete_words,
            "can_set_owner": owner_rights(identity)[0], "owner": (inv.get("created_by") or "").strip()}

