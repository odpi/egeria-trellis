"""Type a registered S3 file system's key in again.

The key is held only in the secrets store. When it is missing there, has expired or was changed at the source, this puts
the new one in its place without removing the file system and losing its history. The typed key is tried first, against the
address, bucket and root the registry holds, and nothing is written unless it works.
"""
from __future__ import annotations

import logging

log = logging.getLogger(__name__)

NOT_S3 = "Only an S3 file system has a stored key, and this isn't one."
NO_STORED_KEY = "This file system doesn't use a stored key: it is read as a {name}."
OWNER_REMOVED = ("This file system uses the key of a file system that has been removed, so the key can't be typed in here.")
NO_STORE = "No secrets store is configured on this server, so a key can't be held."
BLANK = "Give both the access key id and the secret access key."


class Refused(Exception):
    """Nothing was written. The message is the sentence to show."""

    def __init__(self, why: str, status: int = 400):
        super().__init__(why)
        self.status = status


def uses_stored_key(fs) -> bool:
    from resource_explorer.reach_mechanisms import CREDENTIAL_SECRET_REF

    return getattr(fs, "protocol", "") == "s3" and getattr(fs, "credential_kind", "") == CREDENTIAL_SECRET_REF


def _holds_its_own_key(registry, fs) -> bool:
    from resource_explorer.reach_mechanisms.s3 import secret_ref

    return (fs.credential_ref or "") == secret_ref(registry._normalize_slug(fs.slug))


def owner(registry, fs):
    """The registered file system whose key this one uses: itself, the one it was made from (the same bucket at the same
    address), or None when that one has been removed."""
    if _holds_its_own_key(registry, fs):
        return fs
    def points_at(o):
        return (o.endpoint_url or "").strip(), (o.bucket or "").strip()

    return next((o for o in registry.list_filesystems() if uses_stored_key(o) and o.credential_ref == fs.credential_ref
                 and _holds_its_own_key(registry, o) and points_at(o) == points_at(fs)), None)


def refusal(registry, fs) -> str:
    """Why a key can't be typed in on this file system, whoever asks; "" when it can."""
    from resource_explorer.reach_mechanisms.s3 import S3Settings, secrets_store_configured

    if getattr(fs, "protocol", "") != "s3":
        return NOT_S3
    if not uses_stored_key(fs):
        return NO_STORED_KEY.format(name=S3Settings.from_filesystem(fs).credential_name())
    held_by = owner(registry, fs)
    if held_by is None:
        return OWNER_REMOVED
    if held_by.slug != fs.slug:
        return f"This file system uses the key of {held_by.display_name or held_by.slug}. Type the key in there."
    if not secrets_store_configured():
        return NO_STORE
    return ""


def offer(registry, fs) -> dict:
    """What the page draws: whether this caller may type the key in here, why not, and whose key it is when it is another
    file system's."""
    from resource_explorer.workflows.curate import resource_access

    why = refusal(registry, fs)
    held_by = owner(registry, fs) if uses_stored_key(fs) else None
    if not why:
        d = resource_access(registry, "filesystem", fs.slug, "decision")
        why = "" if d.allowed else d.reason
    return {"can_press": not why, "refusal": why,
            "owner": ({"slug": held_by.slug, "name": held_by.display_name or held_by.slug}
                      if held_by is not None and held_by.slug != fs.slug else None)}


def replace_key(registry, fs, access_key_id: str, secret_access_key: str, session_token: str = "", *, by: str = "") -> dict:
    """Try the typed key, store it, then bring the registry up to date. Raises Refused with nothing written. Once the key is
    stored nothing raises: `not_updated` names what could not be brought up to date."""
    from resource_explorer import file_reach
    from resource_explorer.reach_mechanisms import ReachError
    from resource_explorer.reach_mechanisms.s3 import S3Mechanism, S3Settings, key_tail, store_key

    if why := refusal(registry, fs):
        raise Refused(why)
    key = tuple((v or "").strip() for v in (access_key_id, secret_access_key, session_token))
    if not (key[0] and key[1]):
        raise Refused(BLANK)
    try:
        check = S3Mechanism(S3Settings.from_filesystem(fs).with_key_id(key[0]), key=key).check_reach()
    except ReachError as exc:
        raise Refused(f"The key was not stored: {exc}") from None
    if not check.get("reachable"):
        raise Refused(f"The key was not stored: {check.get('error') or 'the bucket could not be read with it'}")
    try:
        store_key(registry._normalize_slug(fs.slug), *key)
    except ReachError as exc:
        raise Refused(str(exc)) from None
    except OSError as exc:
        raise Refused(f"The key was not stored: the secrets file can't be written ({type(exc).__name__})", 500) from None

    old, new = key_tail(fs.access_key_id), key_tail(key[0])
    not_updated: list[str] = []

    def after(what: str, fn):
        try:
            return fn()
        except Exception:  # noqa: BLE001 -- the key is stored; a later step that fails is said, never raised
            log.warning("%s: the key is stored, but %s could not be updated", fs.slug, what, exc_info=True)
            not_updated.append(what)
            return None

    after("the last four characters shown for the key", lambda: registry.set_filesystem_key_tail(fs.credential_ref, new))
    reach = after("whether it can be reached (press Check again)",
                  lambda: file_reach.record_remote(fs, registry, check).as_dict())
    after("the activity log", lambda: _log(registry, fs, old, new, by))
    words = "The key is stored and the bucket can be reached."
    if not_updated:
        words = f"The key is stored. Not updated: {'; '.join(not_updated)}."
    return {"slug": fs.slug, "key": new, "reach": reach, "not_updated": not_updated, "words": words}


def _log(registry, fs, old: str, new: str, by: str) -> None:
    import json
    import uuid
    from datetime import datetime, timezone

    from resource_explorer.activity_logger import ActivityEntry

    registry.write_activity(ActivityEntry(
        id=str(uuid.uuid4()), ts=datetime.now(timezone.utc).isoformat(timespec="seconds"), operation="credential_change",
        intent="enrichment", entity_type="filesystem", entity_slug=fs.slug, entity_name=fs.display_name, status="ok",
        summary=f"Key typed in again · by {by or 'an unnamed caller'} · {old or 'no key id shown'} → {new or 'a short key id'}",
        detail=json.dumps({"by": by, "key_before": old, "key_after": new})))
