"""Named logins for a database: a login a person saves under a name, theirs alone until they share it.

The login on the database's own row (`databases.db_user`) is the database's SHARED login and is not one of these: schedules,
publishing and Egeria's own surveys use that one, and nothing here changes it. A named login is used only by a run a person
started and chose it for. It is never written to the file Egeria reads.

**Who may use a login is decided in one place, `may_use`.** Its owner may; anyone else only while it is shared. Every other
function asks it, and a run asks it twice: when it is started and again when the worker picks it up.

**A login that a person may not use answers exactly as one that does not exist** (`NOT_AVAILABLE`), so a refusal never tells
anyone that somebody else's private login is there. Names are unique for each owner on a database for the same reason.

**A login is used only at the address it was tested against.** A database's row can be pointed at another server by anyone who may
edit it; without this, the owner's next run would hand their password to that server.

The password is encrypted as the database's own is (`credential_crypto`), leaves this module only in `Login.password`, and is in no
listing, message or repr.
"""
from __future__ import annotations

import logging
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone

log = logging.getLogger(__name__)

#: `ran_as.scope` of a run made with a named login (beside "this run", a login typed for one run).
SCOPE = "saved login"
NAME_LIMIT = 60
PURPOSE_LIMIT = 200

NOT_AVAILABLE = ("That login is not available to you for this database. It may have been removed, or may no longer be shared. "
                 "Choose another login.")
SIGN_IN = "Sign in to use saved logins."
NEEDS_A_KEY = ("Saving a login needs an encryption key to be set. You can still use one for this run only. An administrator can make "
               "a key with openssl rand -hex 32, set it as TRELLIS_DB_CREDENTIAL_KEY, restart Resource Explorer's web and worker "
               "processes, and then enter the saved database passwords again.")


class LoginRefused(Exception):
    """A named login was not saved, changed or handed out. `str(exc)` is safe to show; `status` is the HTTP status."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Login:
    """A login handed out for one run. The password is in no generated text form."""

    id: str
    name: str
    owner: str
    shared: bool
    user: str
    password: str = field(repr=False)

    def ran_as(self) -> dict:
        """What the run and its results record. The id and the owner are kept so that results could one day be shown to their
        owner only; today everyone sees them, labelled with the name."""
        return {"user": self.user, "scope": SCOPE, "login": self.name, "login_id": self.id, "login_owner": self.owner,
                "login_shared": self.shared}


def may_use(login: dict, person: str) -> bool:
    """THE rule: the owner, or anyone signed in while it is shared."""
    return bool(person) and (login["owner"] == person or bool(login["shared"]))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _name_key(name: str) -> str:
    return " ".join(name.split()).casefold()


def _address(db) -> str:
    return f"{(db.host or '').strip().lower()}:{db.port}/{db.database_name}"


def _signed_in(person: str) -> str:
    if not (person or "").strip():
        raise LoginRefused(401, SIGN_IN)
    return person.strip()


def _row(registry, slug: str, login_id: str) -> dict | None:
    with registry._conn() as conn:
        row = conn.execute("SELECT * FROM database_logins WHERE id = ? AND database_slug = ?",
                           (login_id or "", registry._normalize_slug(slug))).fetchone()
    return dict(row) if row else None


def _usable(registry, slug: str, login_id: str, person: str) -> dict:
    row = _row(registry, slug, login_id)
    if row is None or not may_use(row, person):
        raise LoginRefused(404, NOT_AVAILABLE)
    return row


def _owned(registry, slug: str, login_id: str, person: str) -> dict:
    """The row, for a change only its owner may make. Another person's shared login is known to them, so that refusal says why."""
    row = _usable(registry, slug, login_id, person)
    if row["owner"] != person:
        raise LoginRefused(403, f"Only {row['owner']}, who saved this login, can change it.")
    return row


def _public(row: dict, person: str, db) -> dict:
    """What a person who may use the login sees of it. Never the password, encrypted or not."""
    return {"id": row["id"], "name": row["name"], "purpose": row["purpose"], "user": row["db_user"], "owner": row["owner"],
            "mine": row["owner"] == person, "shared": bool(row["shared"]), "created_at": row["created_at"],
            "last_worked_at": row["last_worked_at"], "address_changed": row["address"] != _address(db)}


def list_for(registry, db, person: str) -> list[dict]:
    """The logins `person` may use on this database, theirs first. Somebody else's private one is not counted or hinted at."""
    if not person:
        return []
    with registry._conn() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM database_logins WHERE database_slug = ?", (db.slug,)).fetchall()]
    return sorted((_public(r, person, db) for r in rows if may_use(r, person)),
                  key=lambda r: (not r["mine"], r["name"].casefold(), r["owner"]))


def _is_clash(exc: Exception) -> bool:
    return "unique" in str(exc).lower()


def save(registry, db, person: str, name: str, user: str, password: str, *, purpose: str = "") -> dict:
    """Test the login against the database, then keep it for `person` alone. Blocking: call off the event loop.

    Repeated refused logins lock the person out for ten minutes, by the same count Table preview keeps."""
    from resource_explorer import table_preview as tp
    from resource_explorer.credential_check import CredentialCheckError, check_database_credential
    from resource_explorer.credential_crypto import encrypt_db_password

    person = _signed_in(person)
    if cannot_save():
        raise LoginRefused(409, cannot_save())
    name, purpose, user = " ".join((name or "").split()), (purpose or "").strip(), (user or "").strip()
    if not name or len(name) > NAME_LIMIT:
        raise LoginRefused(422, f"Give the login a name of at most {NAME_LIMIT} characters.")
    if len(purpose) > PURPOSE_LIMIT:
        raise LoginRefused(422, f"What it is for can be at most {PURPOSE_LIMIT} characters.")
    if not user or not password:
        raise LoginRefused(422, "A login needs both a user and a password.")
    taken = LoginRefused(409, f"You already have a login named {name} for this database. Choose another name.")
    with registry._conn() as conn:
        if conn.execute("SELECT 1 FROM database_logins WHERE database_slug = ? AND owner = ? AND name_key = ?",
                        (db.slug, person, _name_key(name))).fetchone():
            raise taken

    held = tp._THROTTLE.reserve(person, db.slug, user)
    if not held.allowed:
        raise LoginRefused(429, "Not tested: too many refused logins for this database. Try again in 10 minutes.")
    failed = False
    try:
        check_database_credential(db, user, password)
    except CredentialCheckError as exc:
        failed = exc.kind == "credential"
        raise LoginRefused(400, str(exc).replace("Credential not saved", "Login not saved", 1)) from None
    finally:
        tp._THROTTLE.settle(held, failed=failed)

    now, login_id = _now(), str(uuid.uuid4())
    try:
        with registry._conn() as conn:
            conn.execute(
                "INSERT INTO database_logins (id, database_slug, owner, name, name_key, purpose, db_user, db_password, address, "
                "shared, created_at, last_worked_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)",
                (login_id, db.slug, person, name, _name_key(name), purpose, user, encrypt_db_password(password), _address(db),
                 now, now))
    except Exception as exc:
        if _is_clash(exc):                              # saved twice at once
            raise taken from None
        raise
    return _public(_row(registry, db.slug, login_id), person, db)


def set_shared(registry, db, person: str, login_id: str, shared: bool) -> dict:
    """Share a login with everyone who can run a survey on this database, or stop sharing it. Its owner only."""
    person = _signed_in(person)
    row = _owned(registry, db.slug, login_id, person)
    if bool(row["shared"]) != shared:
        clash = LoginRefused(409, f"Another shared login of this database is already named {row['name']}. Save yours under another "
                                  f"name to share it.")
        try:
            with registry._conn() as conn:
                conn.execute("UPDATE database_logins SET shared = ? WHERE id = ? AND owner = ?", (int(shared), login_id, person))
        except Exception as exc:
            if _is_clash(exc):
                raise clash from None
            raise
        _record(registry, db, person, f"{person} {'shared' if shared else 'stopped sharing'} the login {row['name']}")
    return _public(_row(registry, db.slug, login_id), person, db)


def remove(registry, db, person: str, login_id: str) -> None:
    """Remove a login. Its owner only. A run waiting to start with it will stop and say so."""
    person = _signed_in(person)
    row = _owned(registry, db.slug, login_id, person)
    with registry._conn() as conn:
        conn.execute("DELETE FROM database_logins WHERE id = ? AND owner = ?", (login_id, person))
    if row["shared"]:
        _record(registry, db, person, f"{person} removed the shared login {row['name']}")


def _record(registry, db, person: str, summary: str) -> None:
    """An Activity row, for what happens to a SHARED login only: Activity is read by everyone, and a row about a private one would
    tell them it exists."""
    import json

    from resource_explorer.registry import ActivityEntry

    registry.write_activity(ActivityEntry(
        id=str(uuid.uuid4()), ts=datetime.now(timezone.utc).isoformat(), operation="credential_change", intent="enrichment",
        entity_type="database", entity_slug=db.slug, entity_name=db.display_name or db.slug, status="ok", summary=summary,
        detail=json.dumps({"by": person})))


def resolve(registry, db, login_id: str, person: str) -> Login:
    """The login, for a run `person` started. Raises `LoginRefused`; never falls back to another login."""
    from resource_explorer.credential_crypto import decrypt_db_password

    person = _signed_in(person)
    row = _usable(registry, db.slug, login_id, person)
    if row["address"] != _address(db):
        raise LoginRefused(409, f"The login {row['name']} was saved for this database at another address, so it was not used. "
                                f"Its owner can save it again for the new address.")
    try:
        password = decrypt_db_password(row["db_password"])
    except ValueError:
        raise LoginRefused(409, f"The login {row['name']} cannot be read on this machine. Its owner needs to save it "
                                f"again.") from None
    return Login(id=row["id"], name=row["name"], owner=row["owner"], shared=bool(row["shared"]), user=row["db_user"],
                 password=password)


def for_start(registry, db, login_id: str, person: str) -> Login:
    """`resolve`, then the same test a login typed for one run gets before anything starts. Blocking."""
    from resource_explorer.credential_check import CredentialCheckError, check_run_credential

    login = resolve(registry, db, login_id, person)
    try:
        check_run_credential(db, login.user, login.password)
    except CredentialCheckError as exc:
        raise LoginRefused(400, str(exc)) from None
    worked(registry, login.id)
    return login


#: `Login.ran_as()` of the named login the current run uses, so that what it stores can say so. No password is in it.
_current: ContextVar[dict | None] = ContextVar("re_database_login", default=None)


@contextmanager
def recorded_as(record: dict | None):
    token = _current.set(record)
    try:
        yield
    finally:
        _current.reset(token)


def current_record() -> dict | None:
    """`Login.ran_as()` of the run in progress; None when it uses no named login."""
    return _current.get()


def worked(registry, login_id: str) -> None:
    """The database accepted this login just now."""
    with registry._conn() as conn:
        conn.execute("UPDATE database_logins SET last_worked_at = ? WHERE id = ?", (_now(), login_id))


def cannot_save() -> str:
    """Why nobody can save a login on this Resource Explorer, and what an administrator does about it; "" when they can."""
    from resource_explorer.credential_crypto import key_is_set

    return "" if key_is_set() else NEEDS_A_KEY
