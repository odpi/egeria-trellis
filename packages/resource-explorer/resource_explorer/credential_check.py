"""Connect test for a database credential change, run BEFORE anything is saved.

Design session 2026-10-03 (credential change safety): a stored credential that
is wrong must be refused at the door, not discovered by the next survey. The
test connects to the database's OWN host/port/database_name from the registry
row with the supplied user and password, through the repo's existing
`database_connection` (no new driver call), with a short timeout.

The refusal wording distinguishes "wrong credential" (the server answered and
said no) from "cannot reach" (nothing answered), and never contains the
supplied password.
"""
from __future__ import annotations

import json
import re

CONNECT_TIMEOUT_SECONDS = 5

#: What PostgreSQL says when it refuses the LOGIN, and why in words. libpq gives no error code for a failed connection,
#: so its known sentences are read. A FATAL that is not one of these ("too many connections", "database ... does not
#: exist", "is starting up") is not about the login and is never called one.
_LOGIN_REFUSALS = (
    (re.compile(r'authentication failed for user "(?P<user>[^"]*)"', re.IGNORECASE), "the user or password was not accepted"),
    (re.compile(r"no password supplied", re.IGNORECASE), "no password was given"),
    (re.compile(r'FATAL:\s+role "(?P<user>[^"]*)" (?:does not exist|is not permitted to log in)', re.IGNORECASE),
     "this user cannot log in to the database"),
    (re.compile(r'FATAL:\s+permission denied for database', re.IGNORECASE), "this user may not connect to this database"),
    (re.compile(r'(?:no pg_hba\.conf entry|pg_hba\.conf rejects connection) for .*?user "(?P<user>[^"]*)"', re.IGNORECASE | re.DOTALL),
     "the server does not accept this user from this address"),
)


def login_failure(text, user: str = "") -> dict | None:
    """{"user", "words"} when `text` is a database refusing the login, else None. `user` is used when the text names none."""
    text = text if isinstance(text, str) else ""
    for pattern, why in _LOGIN_REFUSALS:
        m = pattern.search(text)
        if m:
            who = m.groupdict().get("user") or user or ""
            return {"user": who, "words": f"could not log in{f' as {who}' if who else ''}: {why}"}
    return None


def run_login_failure(detail) -> dict | None:
    """The login refusal a run's stored detail records (its own error, its errors, or a failed step's), or None. Read from the
    stored words, so a run made before this check existed says it too."""
    if isinstance(detail, str):
        try:
            detail = json.loads(detail)
        except ValueError:
            return None
    if not isinstance(detail, dict):
        return None
    ran_as = detail.get("ran_as")
    user = str(ran_as.get("user") or "") if isinstance(ran_as, dict) else ""
    texts = [detail.get("error"), *(detail["errors"] if isinstance(detail.get("errors"), list) else [])]
    for step in detail["steps"] if isinstance(detail.get("steps"), list) else []:
        if isinstance(step, dict) and step.get("status") not in ("ok", "skipped_by_design"):
            texts += [step.get("detail"), step.get("error")]
    return next((f for f in (login_failure(t, user) for t in texts) if f), None)


def _refusal_kind(msg: str) -> str:
    """'credential' (the server refused the login), 'server' (it answered and refused for another reason) or 'unreachable'."""
    if login_failure(msg) or "authentication" in msg.lower():
        return "credential"
    return "server" if "FATAL" in msg else "unreachable"


class CredentialCheckError(Exception):
    """The supplied credential was not saved. `kind` is 'credential', 'server'
    (the server answered, and refused for a reason that is not the login) or
    'unreachable'; `str(exc)` is safe to show (password scrubbed)."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


def scrub(text: str, *secrets: str) -> str:
    for secret in secrets:
        if secret:
            text = text.replace(secret, "***")
    return text


def check_database_credential(db, user: str, password: str) -> None:
    """Raise CredentialCheckError unless (user, password) connects to `db`.

    Blocking: call off the event loop from async code.
    """
    from resource_explorer.surveyors.database.connection import database_connection

    where = f"{db.host}:{db.port}"
    if not user or not password:
        raise CredentialCheckError(
            "credential",
            f"Credential not saved: a user and a password are both required to test the connection to {where}.",
        )
    try:
        with database_connection(
            db, {"user": user, "password": password},
            connect_timeout=CONNECT_TIMEOUT_SECONDS,
        ):
            return
    except Exception as exc:  # driver errors; classified below
        msg = " ".join(scrub(str(exc), password).split())
        kind = _refusal_kind(msg)
        if kind == "credential":
            raise CredentialCheckError(
                kind, f"Credential not saved: the server at {where} refused this credential ({msg})",
            ) from None
        if kind == "server":
            raise CredentialCheckError(
                kind, f"Credential not saved: the server at {where} answered but did not accept the connection ({msg})",
            ) from None
        raise CredentialCheckError(
            "unreachable",
            f"Credential not saved: could not reach {where} ({msg})",
        ) from None


def check_run_credential(db, user: str, password: str) -> None:
    """`check_database_credential` for a login typed for one run: the same test, in words about the run."""
    try:
        check_database_credential(db, user, password)
    except CredentialCheckError as exc:
        raise CredentialCheckError(exc.kind, str(exc).replace("Credential not saved", "Not started", 1)) from None


def probe_database_connection(db_type: str, host: str, port: int, database_name: str,
                              user: str, password: str) -> dict:
    """Test one database's connection BEFORE it is registered (parity G2,
    PI-015: test-then-register). Never raises, never stores anything.

    Returns ``{"status": "ok"|"error", "sentence": str}``. The sentence is the
    only thing shown: it names where and as whom the connection was made and
    how many tables that credential can read, or says why nothing was
    registered. The supplied password is scrubbed from every sentence and is
    never part of the returned dict.

    Blocking: call off the event loop from async code.
    """
    from resource_explorer.registry import DatabaseEntity
    from resource_explorer.surveyors.database import connection

    where = f"{host}:{port}/{database_name}"
    if not user or not password:
        return {"status": "error", "sentence":
                f"Not registered: a user and a password are both required to test the connection to {where}."}
    entity = DatabaseEntity(slug="_probe", display_name="_probe", db_type=db_type or "postgresql",
                            host=host, port=int(port), database_name=database_name)
    try:
        with connection.database_connection(
            entity, {"user": user, "password": password},
            connect_timeout=CONNECT_TIMEOUT_SECONDS,
        ) as conn:
            who = (conn.execute_query("SELECT current_user AS who") or [{}])[0].get("who") or user
            n = (conn.execute_query(
                "SELECT count(*) AS n FROM information_schema.tables "
                "WHERE table_schema NOT IN ('pg_catalog', 'information_schema')") or [{}])[0].get("n")
        return {"status": "ok", "sentence": scrub(
            f"Connected to {where} as {who} · {n} table(s) readable with this credential.", password)}
    except Exception as exc:  # driver errors; classified below
        msg = " ".join(scrub(str(exc), password).split())
        kind = _refusal_kind(msg)
        if kind == "credential":
            return {"status": "error", "sentence":
                    f"Not registered: the server at {host}:{port} refused this credential ({msg})"}
        if kind == "server":
            return {"status": "error", "sentence":
                    f"Not registered: the server at {host}:{port} answered but did not accept the connection ({msg})"}
        return {"status": "error", "sentence":
                f"Not registered: could not reach {host}:{port} ({msg})"}
