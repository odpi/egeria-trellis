"""What a signed-in person may do in RE comes from Egeria: their security groups, read at sign-in.

One list of people, in Egeria. A member of ``ResourceExplorerAdmins`` is an admin here, of ``ResourceExplorerCurators``
a curator, and everyone else a user. RE reads the person's OWN account with their OWN token (Security Officer
``get_user_account``), which needs no operator right; Egeria has already resolved nested lists into the account's
groups. No role carried by a token from elsewhere is trusted: not the Portal's, and not one re-signed by another app
that shares the signing secret (``role_of_claims``).

**The answer, in this order** (``role_at_sign_in``):

- Egeria answered: its answer, removals included, and the local copy is updated. An account that is not ``AVAILABLE``
  is a user whatever its groups;
- Egeria returned no account: a user for this session, and the local copy is left as it was. Egeria answers the same way
  when it has no such account and when its own read of it failed, so nothing is known that could replace the copy;
- Egeria refused the read (401/403): a user. It was reached, so the copy is not used;
- Egeria could not be reached: the local copy when it is younger than ``RE_ROLE_CACHE_DAYS`` (default 7), said as
  "as of"; an older one, or none, is a user;
- this install has no Egeria at all (``EGERIA_PLATFORM_URL`` is set to empty; left unset, it is a local address): the
  host's ``RE_BOOTSTRAP_ADMINS``, each use logged.

The role is written into RE's session, so a removed admin keeps it until that session ends; every sign-in reads again.

**The local copy** is one ``app_settings`` key per person (``re_role::<user id>``): the role, the RE groups that gave
it and when it was read. No table is added, and nothing else of the account is kept."""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

log = logging.getLogger(__name__)

ADMIN_GROUP, CURATOR_GROUP = "ResourceExplorerAdmins", "ResourceExplorerCurators"
ADMIN, CURATOR, USER = "admin", "curator", "user"
#: The groups that give a role, strongest first.
GROUP_ROLES = ((ADMIN_GROUP, ADMIN), (CURATOR_GROUP, CURATOR))
AVAILABLE = "AVAILABLE"

#: Where a role came from. The session says it, and a role without one is not RE's to honour.
EGERIA, CACHED, BOOTSTRAP, NOT_READ = "egeria", "cached", "bootstrap", "not_read"
SOURCES = (EGERIA, CACHED, BOOTSTRAP, NOT_READ)

CACHE_DAYS_ENV, DEFAULT_CACHE_DAYS = "RE_ROLE_CACHE_DAYS", 7
BOOTSTRAP_ENV = "RE_BOOTSTRAP_ADMINS"
COPY_PREFIX = "re_role::"
#: The longest a sign-in waits for this one read; past it, Egeria counts as not reachable.
READ_TIMEOUT_SECONDS = 5
NO_ACCOUNT = "Egeria returned no account for you"
#: Said on the session: an older copy may still be there, and would be used when Egeria is next out of reach.
COPY_NOT_KEPT = "Resource Explorer could not keep this answer for when Egeria is out of reach"


@dataclass
class Role:
    role: str = USER
    source: str = NOT_READ
    groups: list[str] = field(default_factory=list)
    checked_at: str = ""
    #: Why it is not simply Egeria's answer: "Egeria not reachable", "Egeria refused the read", the account's status.
    why: str = ""

    def claims(self) -> dict:
        """What the session carries beside ``role`` (``auth.create_access_token``)."""
        return {"role_source": self.source, "role_checked_at": self.checked_at, "role_why": self.why}


class RoleNotReadable(Exception):
    """Egeria gave no answer about the account. ``refused``: it was reached and said no."""

    def __init__(self, why: str, *, refused: bool = False):
        super().__init__(why)
        self.refused = refused


def _now() -> datetime:
    return datetime.now(UTC)


def _cache_days() -> int:
    try:
        return max(0, int(os.environ.get(CACHE_DAYS_ENV, "") or DEFAULT_CACHE_DAYS))
    except ValueError:
        return DEFAULT_CACHE_DAYS


def egeria_configured() -> bool:
    from resource_explorer.config import get_config

    return bool(str(getattr(get_config().egeria, "platform_url", "") or "").strip())


def bootstrap_admins() -> set[str]:
    return {u.strip() for u in (os.environ.get(BOOTSTRAP_ENV) or "").split(",") if u.strip()}


# ── reading Egeria ──────────────────────────────────────────────────────────────────────────────────────────────────

def read_account(user_id: str, token: str, account: str = "") -> dict | None:
    """The person's own account as Egeria holds it, None when Egeria returned none (it has none, or could not read it). Read as them, with the token
    they just signed in with. ``account`` names someone else's, which Egeria gives only to a platform operator. Raises RoleNotReadable when there is no answer, which is never read as "no groups"."""
    from resource_explorer.concurrency import run_sync
    from resource_explorer.egeria_clients import (
        KIND_CALLER,
        TOKEN_REFUSED,
        EgeriaIdentity,
        classify_token_check_failure,
        egeria_client,
    )
    from resource_explorer.zone_access import _catch_wrapped, _close, _platform

    def read():
        from pyegeria.omvs.security_officer import SecurityOfficer

        name, guid = _platform()
        client = egeria_client(EgeriaIdentity(user_id=user_id, token=token, kind=KIND_CALLER),
                               purpose="own account: RE role", shared=False).of(SecurityOfficer)
        try:
            got = client.get_user_account(name, account or user_id, **({"platform_guid": guid} if guid else {}))
            if got is None and _catch_wrapped(client, "get_user_account", "_async_get_user_account"):
                raise RoleNotReadable("pyegeria's error catch is installed, so 'no account' cannot be told from a "
                                      "failed read")
            return got
        finally:
            _close(client)

    try:
        got = run_sync(read, timeout=READ_TIMEOUT_SECONDS)
    except RoleNotReadable:
        raise
    except Exception as exc:
        refused = classify_token_check_failure(exc) == TOKEN_REFUSED
        log.warning("roles: the account of %r could not be read (%s: %s)", user_id,
                    "refused" if refused else "not reachable", type(exc).__name__)
        raise RoleNotReadable("Egeria refused the read" if refused else "Egeria not reachable", refused=refused) from exc
    return got if isinstance(got, dict) else None


def role_of_account(account: dict | None) -> Role:
    """The role an account's groups give. Pure."""
    at = _now().isoformat(timespec="seconds")
    if account is None:
        return Role(USER, EGERIA, [], at, NO_ACCOUNT)
    status = str(account.get("userAccountStatus") or "")
    if status != AVAILABLE:
        return Role(USER, EGERIA, [], at, f"your Egeria account is {status or 'not marked available'}")
    held = set(account.get("securityGroups") or [])
    mine = [(g, r) for g, r in GROUP_ROLES if g in held]
    return Role(mine[0][1] if mine else USER, EGERIA, [g for g, _ in mine], at)


# ── the local copy ──────────────────────────────────────────────────────────────────────────────────────────────────

def save_copy(registry, user_id: str, role: Role) -> None:
    registry.set_setting(COPY_PREFIX + user_id, json.dumps(
        {"role": role.role, "groups": role.groups, "checked_at": role.checked_at}, sort_keys=True))


def _copy_of(raw: str | None) -> Role | None:
    try:
        d = json.loads(raw or "")
        at = datetime.fromisoformat(d["checked_at"])
    except (ValueError, KeyError, TypeError):
        return None
    if at.tzinfo is None or d.get("role") not in (ADMIN, CURATOR, USER):
        return None
    return Role(d["role"], CACHED, list(d.get("groups") or []), d["checked_at"])


def read_copy(registry, user_id: str) -> Role | None:
    return _copy_of(registry.get_setting(COPY_PREFIX + user_id))


def copies(registry) -> list[tuple[str, Role]]:
    """Every local copy, by user id: who RE last saw with which role. What ``resource-explorer roles list`` prints."""
    out = [(k[len(COPY_PREFIX):], _copy_of(v)) for k, v in registry.list_settings_with_prefix(COPY_PREFIX)]
    return [(u, r) for u, r in out if r is not None]


# ── the answer ──────────────────────────────────────────────────────────────────────────────────────────────────────

def role_at_sign_in(user_id: str, token: str, *, registry=None) -> Role:
    """The role for the session being made. Never raises: what cannot be established is a user, with why."""
    if not egeria_configured():
        if user_id in bootstrap_admins():
            log.warning("roles: %r is an admin from %s (this install has no Egeria)", user_id, BOOTSTRAP_ENV)
            return Role(ADMIN, BOOTSTRAP, [], _now().isoformat(timespec="seconds"))
        return Role(why="this install has no Egeria to read groups from")
    if user_id in bootstrap_admins():
        log.warning("roles: %s names %r but is not used: this install has an Egeria (EGERIA_PLATFORM_URL is not empty)",
                    BOOTSTRAP_ENV, user_id)
    try:
        account = read_account(user_id, token)
        role = role_of_account(account)
    except RoleNotReadable as exc:
        if exc.refused:
            return Role(why=str(exc))
        return _from_copy(user_id, str(exc), registry)
    except Exception as exc:  # noqa: BLE001 -- a sign-in is never lost to its role; it is a user, and says why
        log.warning("roles: no role read for %r: %s", user_id, type(exc).__name__)
        return _from_copy(user_id, "Egeria not reachable", registry)
    if account is None:
        log.warning("roles: Egeria returned no account for %r; the kept copy is left as it was", user_id)
        return role
    try:
        save_copy(registry or _registry(), user_id, role)
    except Exception as exc:  # noqa: BLE001 -- the answer stands without its copy, and the session says so
        log.warning("roles: the copy for %r was not kept: %s", user_id, type(exc).__name__)
        role.why = "; ".join(w for w in (role.why, COPY_NOT_KEPT) if w)
    return role


def _registry():
    from resource_explorer.registry import ProjectRegistry

    return ProjectRegistry()


def _from_copy(user_id: str, why: str, registry) -> Role:
    try:
        kept = read_copy(registry or _registry(), user_id)
    except Exception as exc:  # noqa: BLE001
        log.warning("roles: the copy for %r could not be read: %s", user_id, type(exc).__name__)
        kept = None
    if kept is None:
        return Role(why=why)
    age = _now() - datetime.fromisoformat(kept.checked_at)
    if not timedelta(0) <= age < timedelta(days=_cache_days()):
        return Role(why=f"{why}, and the last answer ({kept.checked_at[:10]}) is too old to use")
    kept.why = why
    return kept


# ── reading it back off a session, and the words ────────────────────────────────────────────────────────────────────

def role_of_claims(claims: dict) -> str:
    """The role a session may act with. Only one RE itself recorded, with where it came from: an app token made by the
    Portal, or by another app that shares the signing secret, carries a role nobody here checked, and is a user's."""
    role = str(claims.get("role") or USER).lower()
    return role if claims.get("role_source") in SOURCES and role in (ADMIN, CURATOR) else USER


def words(role: str, source: str = "", checked_at: str = "", why: str = "") -> str:
    """"curator, from Egeria at 2026-12-15 02:40 UTC", "admin (as of 2026-12-14; Egeria not reachable)"."""
    at = checked_at[:16].replace("T", " ")
    if source == EGERIA:
        return f"{role}, from Egeria at {at} UTC" + (f"; {why}" if why else "")
    if source == CACHED:
        return f"{role} (as of {checked_at[:10]}; {why or 'Egeria not reachable'})"
    if source == BOOTSTRAP:
        return f"{role}, from this host's {BOOTSTRAP_ENV}"
    return f"{role}; {why}" if why else role


def session_words(claims: dict) -> str:
    return words(role_of_claims(claims), *(str(claims.get(k) or "") for k in
                                           ("role_source", "role_checked_at", "role_why")))


#: What a role lets its holder do here, in one line. A curator and an admin pass the same checks
#: (``workflows.curate.CURATOR_ROLES``); the Admin page's own actions ask a different question, whether this host
#: names the person as its administrator (``web.admin_auth``), so neither role claims them.
_MAY_CURATE = ("Work on or remove any resource, and change or delete any investigation you can see. Publish any that is not "
               "in a private investigation; those are published only by the investigation's owner. "
               "Admin page actions are set separately.")
ROLE_ALLOWS = {
    ADMIN: _MAY_CURATE,
    CURATOR: _MAY_CURATE,
    USER: "Work on resources where Egeria's zones allow you, and change or delete the investigations you own.",
}
#: Said to a user, or to someone whose role was not read: how a role is given, and how to pick up a change.
ROLE_NOTE = "Roles come from your Egeria groups, read when you sign in. Sign in again to pick up a change."


def role_details(claims: dict) -> dict:
    """What the connection panel says under the role: ``role_allows``, and ``role_note`` ("" when there is nothing to
    add: the role is above user, or this install has no Egeria to read groups from)."""
    role = role_of_claims(claims)
    unread = (claims.get("role_source") or NOT_READ) == NOT_READ
    return {"role_allows": ROLE_ALLOWS[role],
            "role_note": ROLE_NOTE if (role == USER or unread) and egeria_configured() else ""}


def with_your_role(refusal: str, identity) -> str:
    """A refusal for lack of role, ending with the caller's own and where it came from: "... can change it. (Your role:
    user, from Egeria at 2026-12-15 02:40 UTC.)" Unchanged when there is no refusal, or when the session says nothing
    of its role (the CLI, a raw Egeria token)."""
    mine = getattr(identity, "role_words", "") or ""
    return f"{refusal} (Your role: {mine}.)" if refusal and mine else refusal
