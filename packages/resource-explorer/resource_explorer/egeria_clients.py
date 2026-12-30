"""The one place RE builds a pyegeria client, and decides who it acts as.

Brief I (owner, 2026-10-09): "There should be a common factory routine to generate Egeria Client
objects that is passed around". Every pyegeria client in RE comes from `egeria_client()`; a test
(`tests/test_egeria_client_factory_ban.py`) fails on any other construction or token mint.

The rule (owner, 2026-10-09 scope update): a person's direct actions run as that person;
daemon-like or governance-action work runs under a named RE daemon identity, with the requester
recorded. Who a client acts as is always named, never defaulted:

* `Caller()` — the signed-in person, from `a2a_auth.current_caller`. Their Egeria bearer token
  (from the app JWT) is set on every
  sub-client, so Egeria's own provenance names them. With no caller it raises
  `NoCallerIdentity`; it NEVER falls back to the daemon. A token past its `exp` raises
  `CallerTokenExpired`, which the web app maps to 401 with `EXPIRED_SENTENCE`.
  **No refresh for a caller:** pyegeria's refresh re-mints from a password, and RE holds no
  caller password (the login exchange keeps only the token). Adding one is out of scope.
* `Daemon(reason, requested_by=None)` — RE's daemon identity, for a named job only. `reason` is a
  `DaemonReason`, a closed enum, so a new use is added on purpose. With `requested_by` the
  identity's `user_id` is the requester (what `Ownership` is stamped with) while the client is
  built for the daemon. Refreshable: the factory re-mints from the daemon credential when the
  shared token nears its `exp`. The credential comes from ONE function, `_daemon_credential()`
  (today `config.egeria`, a development bootstrap; the product source is an open decision).

Ambient identity. A web request needs nothing: `current_principal()` is `Caller()`. A daemon job
declares itself once at its entry with `acting_as(Daemon(...))`, and code below it asks
`current_principal()`. A bare `threading.Thread` drops ContextVars, so a thread body
re-declares (or receives) its identity explicitly.

One client per identity per scope. Inside a `client_scope()` (every web request, every
`acting_as` block) `egeria_client()` returns the same `EgeriaClients` for the same identity, so
sub-clients share one token.
"""
from __future__ import annotations

import contextvars
import logging
import threading
import time
from contextlib import contextmanager
from dataclasses import replace
from enum import Enum
from typing import Any, Iterator, Optional

from resource_explorer.egeria_identity import EgeriaIdentity

log = logging.getLogger(__name__)

__all__ = [
    "Caller",
    "CallerTokenExpired",
    "Daemon",
    "DaemonReason",
    "EXPIRED_SENTENCE",
    "EgeriaClients",
    "EgeriaRefused",
    "is_person_token_refused",
    "unwrap_client",
    "NoCallerIdentity",
    "PlatformNotAllowed",
    "acting_as",
    "client_scope",
    "current_principal",
    "egeria_client",
    "last_egeria_identity",
    "refusal",
]

KIND_CALLER = "caller"
KIND_DAEMON = "daemon"
_KINDS = (KIND_CALLER, KIND_DAEMON)

EXPIRED_SENTENCE = "your Egeria sign-in expired; sign in again"
NO_CALLER_SENTENCE = "no one is signed in, so RE will not call Egeria; sign in again"
#: F58: the person's Egeria bearer token is dead while the RE session that carries it is still valid (Egeria restarted
#: since they signed in, invalidating every token it issued). The RE session's own expiry cannot see this; only
#: Egeria's refusal of the token can. The sentence a route answers; a route adds what was NOT done after it.
EGERIA_TOKEN_REFUSED_SENTENCE = ("your Egeria sign-in is no longer valid (Egeria restarted since you signed in) · "
                                 "sign in again")
#: The machine marker of that answer (`{"error": EGERIA_TOKEN_REFUSED_CODE, "detail": <sentence>}`, HTTP 401): the
#: shell branches on it, never on the words, and shows the sign-in form with the Egeria words — distinct from the RE
#: session's own 401 (`{"error": "login_required"}`).
EGERIA_TOKEN_REFUSED_CODE = "egeria_token_refused"

#: Seconds before a daemon token's `exp` at which the factory re-mints it.
_DAEMON_REFRESH_MARGIN = 120


class NoCallerIdentity(PermissionError):
    """An Egeria call that must run as a person found no signed-in person. Maps to 401."""

    status_code = 401

    def __init__(self, message: str = NO_CALLER_SENTENCE) -> None:
        super().__init__(message)


class CallerTokenExpired(PermissionError):
    """The signed-in person's Egeria token is past its expiry. Maps to 401 with EXPIRED_SENTENCE."""

    status_code = 401

    def __init__(self, message: str = EXPIRED_SENTENCE) -> None:
        super().__init__(message)


class EgeriaTokenRefused(PermissionError):
    """F58: Egeria refused the signed-in person's token on a call that needed it (a 401/403 read as
    `classify_token_check_failure` reads one) while the RE session is still valid — Egeria restarted since they
    signed in. A Caller's clients cannot be refreshed by RE: the person signs in again. Maps to 401 with the
    `EGERIA_TOKEN_REFUSED_CODE` marker and the sentence (the raiser may add what was not done)."""

    status_code = 401

    def __init__(self, message: str = EGERIA_TOKEN_REFUSED_SENTENCE) -> None:
        super().__init__(message)


class PlatformNotAllowed(PermissionError):
    """A credential would go to an Egeria platform RE is not configured for. Nothing is sent.
    Maps to 403 with the sentence."""

    status_code = 403

    def __init__(self, origin: str) -> None:
        super().__init__(f"this resource names an Egeria platform RE is not configured for: {origin}")
        self.origin = origin


class EgeriaRefused(PermissionError):
    """Egeria's security refused the identity that made the call. A route raises it (from the
    pyegeria error) so the page shows "refused by Egeria" with Egeria's sentence; it is never
    retried as anyone else. Maps to 403."""

    status_code = 403


def refusal(exc: BaseException) -> Optional["EgeriaRefused"]:
    """`EgeriaRefused` carrying Egeria's sentence when `exc` is an Egeria security refusal, else None."""
    from resource_explorer.egeria_outbox import _refusal_sentence, is_security_refusal

    if isinstance(exc, Exception) and is_security_refusal(exc):
        return EgeriaRefused(_refusal_sentence(exc))
    return None


class DaemonReason(str, Enum):
    """The closed list of jobs that may act as RE's daemon identity. Add a member on purpose."""

    BOOTSTRAP = "bootstrap"            # bootstrap heal, its canary reads and post-heal checks
    RESYNC = "egeria_resync"           # the Egeria resync loop and its heals
    SCHEDULER = "scheduler"            # scheduled surveys, the native-survey sweep, RFA reconcile
    OUTBOX = "outbox_drain"            # the outbox drain
    RUN_QUEUE = "run_queue"            # queued surveys and analyses (requester recorded)
    REACHABILITY = "reachability"      # file-system reachability checks
    ZONE_SETUP = "zone_setup"          # draft/private zone and security-officer bootstrap
    ACCESS_CHECK = "access_check"      # curation access: an element's zones, their controls, the caller's account
    STARTUP_WARM = "startup_warm"      # the worker's one-shot cache warm at start
    PREFECT_FLOW = "prefect_flow"      # a survey flow run in a Prefect worker process (no caller there)
    IDENTITY_BOOTSTRAP = "identity_bootstrap"  # RE's own ITProfile / UserIdentity / ProfileIdentity (7h)
    ACTOR_LOOKUP = "actor_lookup"      # read-only: a person's UserIdentity and profile, for Ownership (7h)
    OWNER_LOGINS = "owner_logins"      # `repair owner-logins`: the login of owners RE wrote earlier
    ENGINE_HOST = "engine_host"        # Egeria engine actions RE accepts as an engine host (requester recorded)
    DR_EGERIA = "dr_egeria"            # an admin's ad-hoc Dr.Egeria document run (dr_egeria_runner), and its pyegeria steps
    OPENLINEAGE = "openlineage"        # RE's own OpenLineage run events posted to an integration daemon (R21)


# ---------------------------------------------------------------------------
# The identities
# ---------------------------------------------------------------------------

def _token_expiry(token: str) -> Optional[int]:
    from trellis_auth.auth import egeria_token_expiry

    return egeria_token_expiry(token)


def Caller() -> EgeriaIdentity:  # noqa: N802 - named as the brief names it
    """The signed-in person. Raises `NoCallerIdentity` / `CallerTokenExpired`; never the daemon."""
    from resource_explorer.egeria_identity import current_identity

    identity = current_identity()
    if identity is None or not identity.token:
        raise NoCallerIdentity()
    exp = _token_expiry(identity.token)
    if exp is not None and exp <= time.time():
        raise CallerTokenExpired()
    return replace(identity, kind=KIND_CALLER, is_service_account=False)


SOURCE_ENV = "env"
SOURCE_DEFAULT = "default"          # the id was not set by name; config.py has no default for it

_source_lock = threading.Lock()
_source_logged = False


def _daemon_source(egeria) -> str:
    """`env` when RE_DAEMON_USER_ID (or the deprecated EGERIA_USER_ID) was set (environment or .env file), `default` when the value
    was not set by name (pydantic's `model_fields_set` says which). config.py has no default for the id: unset refuses."""
    fields_set = getattr(egeria, "model_fields_set", None)
    if fields_set is None:
        return SOURCE_ENV
    return SOURCE_ENV if "user_id" in fields_set else SOURCE_DEFAULT


def daemon_identity_source_line(user_id: str, source: str = SOURCE_ENV) -> str:
    """The one line naming where the daemon identity came from. The userId only, never a password."""
    if source == SOURCE_DEFAULT:
        return (f"daemon identity: {user_id!r} not set by name (RE_DAEMON_USER_ID); "
                "set RE_DAEMON_USER_ID to RE's own account")
    return (f"daemon identity: {user_id!r} from .env (RE_DAEMON_USER_ID) — development bootstrap; "
            "not for a shipped product")


def _daemon_credential() -> tuple[str, str]:
    """THE one place RE's daemon credential is loaded.

    Today: `config.egeria` (RE_DAEMON_USER_ID / RE_DAEMON_USER_PASSWORD; the old EGERIA_USER_ID / EGERIA_USER_PASSWORD are read for one release), set to RE's own Egeria account
    `resourceexplorernpa` (ITProfile `ITProfile::ResourceExplorer`). **Development bootstrap; not
    for a shipped product** (owner, 2026-10-09: ".env is ok for the short term — we just can't ship
    that as product"). The product source (an RE-side secret store, or an Egeria API path) is an
    open decision; it replaces THIS function and no caller changes.

    Logs `daemon_identity_source_line` once per process: INFO when RE_DAEMON_USER_ID is set, WARNING
    when the id was not set by name. An unset id raises `NoServiceAccount`: there is no default. Never a value."""
    global _source_logged
    from resource_explorer.config import get_config

    egeria = get_config().egeria
    if not (egeria.user_id or "").strip():
        raise NoServiceAccount()
    if not (egeria.user_password or "").strip():
        raise NoServiceAccount(NO_SERVICE_PASSWORD_SENTENCE)
    with _source_lock:
        first = not _source_logged
        _source_logged = True
    if first:
        source = _daemon_source(egeria)
        level = logging.WARNING if source == SOURCE_DEFAULT else logging.INFO
        log.log(level, "%s", daemon_identity_source_line(egeria.user_id, source))
    return egeria.user_id, egeria.user_password


def log_daemon_identity_at_startup() -> None:
    """Called once from the web app's start, so the INFO source line is in the log at boot."""
    try:
        _daemon_credential()
    except NoServiceAccount as exc:
        log.warning("daemon identity: %s", exc)


def daemon_identity_status() -> dict:
    """Who background and queued work runs as, for whoami and the connection popover: the userId
    the credential seam loaded, and its source. No Egeria call, never a password."""
    from resource_explorer.config import get_config

    try:
        user, _password = _daemon_credential()
    except NoServiceAccount:
        return {"user_id": None, "source": "unset"}
    return {"user_id": user or None, "source": _daemon_source(get_config().egeria)}


DAEMON_SIGN_IN_SENTENCE = "this is Resource Explorer's own service account; sign in as yourself"


NO_SERVICE_ACCOUNT_SENTENCE = "RE_DAEMON_USER_ID not set: RE has no service account; set it in .env"
NO_SERVICE_PASSWORD_SENTENCE = "RE_DAEMON_USER_PASSWORD not set: RE has no service account credential; set it in .env"


class NoServiceAccount(PermissionError):
    """RE's service account is not configured (RE_DAEMON_USER_ID, or its password, is blank). Anything that needs the
    service account refuses with this; it never falls back to a person's name (a missing RE_DAEMON_USER_ID once
    fell back to a person's persona)."""

    def __init__(self, message: str = NO_SERVICE_ACCOUNT_SENTENCE) -> None:
        super().__init__(message)


def daemon_user_id() -> str:
    """RE's service account's userId from config (RE_DAEMON_USER_ID, or the deprecated EGERIA_USER_ID), for code
    that records WHICH account it is, not for one that authenticates. Fails closed: unset raises NoServiceAccount,
    never a person's persona (TR-37; the two surveyors that read the variable themselves used to default to one)."""
    from resource_explorer.config import get_config

    user_id = (get_config().egeria.user_id or "").strip()
    if not user_id:
        raise NoServiceAccount()
    return user_id


class DaemonSignInRefused(PermissionError):
    """An interactive sign-in (password, Portal token or raw Egeria bearer) as RE's daemon userId.
    The daemon is RE's service account, never a person's session. Maps to 403."""

    status_code = 403

    def __init__(self, message: str = DAEMON_SIGN_IN_SENTENCE) -> None:
        super().__init__(message)


def is_daemon_user(user_id: Optional[str]) -> bool:
    """`user_id` is RE's daemon account (from THE seam, `_daemon_credential()`)."""
    try:
        daemon = (_daemon_credential()[0] or "").strip()
    except NoServiceAccount:
        return False
    return bool(daemon) and (user_id or "").strip().casefold() == daemon.casefold()


def refuse_daemon_sign_in(user_id: Optional[str]) -> None:
    """Raise `DaemonSignInRefused` when `user_id` is RE's daemon account. Every interactive
    sign-in path calls this before a session is issued."""
    if is_daemon_user(user_id):
        log.warning("auth: refused an interactive sign-in as RE's daemon account %r", (user_id or "").strip())
        raise DaemonSignInRefused()


def Daemon(reason: DaemonReason, requested_by: Optional[str] = None) -> EgeriaIdentity:  # noqa: N802
    """RE's daemon identity for one named job; `requested_by` recorded as the Ownership owner.

    A reason outside `DaemonReason` is refused. This is also the seam where a later decision
    about queued work plugs in (encrypted credential, longer token, Egeria delegation).
    """
    if not isinstance(reason, DaemonReason):
        raise ValueError(
            f"Daemon identity refused: {reason!r} is not a DaemonReason. A new daemon use is "
            "added to DaemonReason on purpose, never passed as a free string.")
    user, password = _daemon_credential()
    requester = (requested_by or "").strip()
    return EgeriaIdentity(user_id=requester or user, password=password, is_service_account=True,
                          kind=KIND_DAEMON, reason=reason.value, client_user=user,
                          requested_by=requester)


def Named(user_id: str, password: str, reason: DaemonReason) -> EgeriaIdentity:  # noqa: N802
    """A NAMED Egeria user with a password (an ad-hoc `--as` run), declared like a Daemon job so `acting_as`
    accepts it: the client mints its token as `user_id`, not as RE's service account. `user_id` is never
    defaulted: blank raises `NoServiceAccount`'s sibling `ValueError`."""
    if not isinstance(reason, DaemonReason):
        raise ValueError(f"Named identity refused: {reason!r} is not a DaemonReason")
    if not (user_id or "").strip() or not password:
        raise ValueError("a named Egeria identity needs a user id and a password")
    # A PERSON with a password, not RE's service account: `is_service_account` False, so `_record` labels the run as
    # theirs. The kind stays KIND_DAEMON because `acting_as` / the factory take a declared job with a reason.
    return EgeriaIdentity(user_id=user_id, password=password, is_service_account=False, kind=KIND_DAEMON,
                          reason=reason.value, client_user=user_id, requested_by=user_id)


# ---------------------------------------------------------------------------
# Where a credential may go
# ---------------------------------------------------------------------------

def origin_of(url: str) -> str:
    """`scheme://host:port`, lower-cased, with the scheme's default port made explicit."""
    from urllib.parse import urlsplit

    u = urlsplit((url or "").strip())
    scheme = (u.scheme or "").lower()
    host = (u.hostname or "").lower()
    if not scheme or not host:
        return (url or "").strip().lower()
    try:
        port = u.port or {"https": 443, "http": 80}.get(scheme, 0)
    except ValueError:                 # a bad or out-of-range port: refused like any other origin
        raise PlatformNotAllowed(f"{scheme}://{host} (unreadable port)") from None
    return f"{scheme}://{host}:{port}"


def _configured_platform() -> str:
    from resource_explorer.config import get_config

    return get_config().egeria.platform_url


def allowed_platforms() -> frozenset[str]:
    """The origins a Caller, Daemon or stored credential may be sent to: the configured
    `EGERIA_PLATFORM_URL`, plus any in `EGERIA_ALLOWED_PLATFORM_URLS` (comma separated)."""
    from resource_explorer.config import get_config

    egeria = get_config().egeria
    configured = getattr(egeria, "platform_url", "")
    listed = getattr(egeria, "allowed_platform_urls", "")
    extra = [u for u in (listed.split(",") if isinstance(listed, str) else []) if u.strip()]
    out = set()
    for u in [configured, *extra]:
        if isinstance(u, str) and u.strip():
            try:
                out.add(origin_of(u))
            except PlatformNotAllowed:
                log.warning("EGERIA allowed platform %r has an unreadable port; ignored", u)
    return frozenset(out)


def _check_platform(identity: EgeriaIdentity, platform_url: str) -> None:
    origin = origin_of(platform_url)
    if origin not in allowed_platforms():
        raise PlatformNotAllowed(origin)


def _client_user(identity: EgeriaIdentity) -> str:
    """The Egeria user a client is built for: the person, or the daemon it mints as."""
    return identity.client_user or identity.user_id


# ---------------------------------------------------------------------------
# Ambient identity and the per-scope client cache
# ---------------------------------------------------------------------------

_acting: contextvars.ContextVar[Optional[EgeriaIdentity]] = contextvars.ContextVar(
    "re_egeria_acting_as", default=None)
_scope: contextvars.ContextVar[Optional[dict]] = contextvars.ContextVar(
    "re_egeria_client_scope", default=None)
_scope_lock = threading.Lock()


@contextmanager
def client_scope() -> Iterator[None]:
    """One `EgeriaClients` per identity inside this block (a request, a job pass)."""
    reset = _scope.set({})
    try:
        yield
    finally:
        _scope.reset(reset)


def current_scope() -> Optional[dict]:
    """The current `client_scope()`'s dict (one request, one job pass), or None outside one.
    Other modules may memoize per-scope answers in it under a key of their own (a tuple whose
    first item names the module), never a client key."""
    return _scope.get()


@contextmanager
def acting_as(identity: EgeriaIdentity) -> Iterator[EgeriaIdentity]:
    """Declare who the code in this block acts as — a system job's or a queued run's entry point.

    Only a Daemon is accepted: a person is published by the web/A2A middleware or
    the CLI's `use_identity`, never declared here. Opens its own client scope.
    """
    if identity is None or identity.kind != KIND_DAEMON:
        raise ValueError("acting_as takes Daemon(reason, requested_by=None)")
    reset = _acting.set(identity)
    try:
        with client_scope():
            yield identity
    finally:
        _acting.reset(reset)


@contextmanager
def no_identity() -> Iterator[None]:
    """Run a block with NO Egeria identity: no declared Daemon, no signed-in caller, no client scope, so
    `current_principal()` raises `NoCallerIdentity` inside it. Used around a user step's own code
    (survey_step_host.SurveyStepHost): the step measures, the host publishes afterwards, as whoever it runs as."""
    from resource_explorer.a2a_auth import current_caller

    acting, scope, caller = _acting.set(None), _scope.set(None), current_caller.set(None)
    try:
        yield
    finally:
        current_caller.reset(caller)
        _scope.reset(scope)
        _acting.reset(acting)


@contextmanager
def acting_as_held_caller(person: str, token: str) -> Iterator[None]:
    """Run a block as a PERSON from a session RE held in memory for them (`presser_hold`): no declared Daemon, the
    caller is `person` with `token`, and the block opens its own client scope. `current_principal()` inside it is
    `Caller()`, so an expired token raises `CallerTokenExpired` and never falls back to the daemon. The only caller is
    `presser_hold.publishing_as_presser`: a queued run's publish as the person who pressed it."""
    from resource_explorer.a2a_auth import CallerIdentity, current_caller

    acting = _acting.set(None)
    caller = current_caller.set(
        CallerIdentity(user_id=person, egeria_token=token, auth_source="held-session", role="user"))
    try:
        with client_scope():
            yield
    finally:
        current_caller.reset(caller)
        _acting.reset(acting)


#: Set in a Prefect WORKER's flow-run process (Prefect's process worker exports it for every
#: flow run it starts); never set by RE's own in-process flows, which run in RE's context.
PREFECT_WORKER_MARKER = "PREFECT__FLOW_RUN_ID"


def in_prefect_worker_process() -> bool:
    import os

    return bool((os.environ.get(PREFECT_WORKER_MARKER) or "").strip())


def daemon_entry(reason: DaemonReason):
    """Decorator for a Prefect flow entry point. In a Prefect WORKER process (the explicit marker,
    `PREFECT__FLOW_RUN_ID`) there is no person, and the flow is declared `Daemon(reason)`.
    Anywhere else the call keeps whatever identity it carries — and with none, the first Egeria
    call raises `NoCallerIdentity`. A missing caller is never turned into the daemon."""
    import functools

    def wrap(fn):
        @functools.wraps(fn)
        def inner(*args, **kwargs):
            from resource_explorer.egeria_identity import current_identity

            if in_prefect_worker_process() and _acting.get() is None and current_identity() is None:
                with acting_as(Daemon(reason)):
                    return fn(*args, **kwargs)
            return fn(*args, **kwargs)
        return inner
    return wrap


def current_principal() -> EgeriaIdentity:
    """Who an Egeria call here acts as: the declared Daemon job, else the signed-in Caller.

    Raises `NoCallerIdentity` when neither is present — never the service account by default.
    """
    declared = _acting.get()
    if declared is not None:
        return declared
    return Caller()


# ---------------------------------------------------------------------------
# What the last call used (the connection popover's recorded value)
# ---------------------------------------------------------------------------

_last_lock = threading.Lock()
_last_by_user: dict[str, dict] = {}


def _person_in_request() -> str:
    from resource_explorer.egeria_identity import current_identity

    person = current_identity()
    return person.user_id if person is not None and person.token else ""


def _record(identity: EgeriaIdentity, purpose: str) -> None:
    if identity.kind == KIND_CALLER:
        key, as_words = identity.user_id, "you"
    elif identity.kind == KIND_DAEMON and identity.password and not identity.is_service_account:
        # A named person with a password (an `--as` run): theirs, not the service account's.
        key, as_words = identity.user_id, "you (named account, password)"
    elif identity.kind == KIND_DAEMON and identity.requested_by:
        # Queued work for a person (owner's wording, 2026-10-09).
        key, as_words = identity.requested_by, "service account (Resource Explorer) on your behalf"
    elif identity.kind == KIND_DAEMON and _person_in_request():
        # A daemon call made inside a person's request (e.g. reachability): theirs to see.
        key, as_words = _person_in_request(), "service account (background)"
    else:
        key, as_words = "", "service account (daemon)"
    entry = {"as": as_words, "kind": identity.kind, "purpose": purpose,
             "reason": identity.reason if identity.kind != KIND_CALLER else "",
             "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    with _last_lock:
        _last_by_user[key] = entry


def last_egeria_identity(user_id: str) -> Optional[dict]:
    """What this process recorded for `user_id`'s most recent Egeria client, or None (not recorded)."""
    if not user_id:
        return None
    with _last_lock:
        entry = _last_by_user.get(user_id)
        return dict(entry) if entry else None


# ---------------------------------------------------------------------------
# The clients
# ---------------------------------------------------------------------------

def _build(cls: Any, view_server: str, platform_url: str, user_id: str, password: str) -> Any:
    """The one constructor call. (Tests guard it so no real client can reach a platform.)"""
    return cls(view_server, platform_url, user_id, password)


def is_person_token_refused(exc: BaseException) -> bool:
    """F60: Egeria refused a PERSON's token (a 401: pyegeria's PyegeriaUnauthorizedException from a transport 401,
    or an HTTP 401 from Egeria, wrapped or bare) — and NOT Egeria's security connector refusing what this person may
    do (a 403): that is Brief I's `EgeriaRefused` ("refused by Egeria"), which a route raises itself and which a new
    sign-in would not change. A timeout or a refused connection is neither. By class and code (TR-22)."""
    from trellis_auth.egeria_errors import SIGN_IN_AGAIN, auth_error_status

    return auth_error_status(exc) == SIGN_IN_AGAIN


class _GuardedCall:
    """One method of a person's pyegeria client (F60). Calling it is calling the method; a failure Egeria answered
    as a refusal of the person's token is raised as `EgeriaTokenRefused` (the original exception as its cause),
    every other failure passes unchanged. Attribute reads and writes go to the method itself, so a test's mock
    (`.return_value`, `.assert_called_once()`) and pyegeria's own function attributes still work."""

    __slots__ = ("_fn",)

    def __init__(self, fn: Any) -> None:
        object.__setattr__(self, "_fn", fn)

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        try:
            return self._fn(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001 - classified, re-raised unchanged unless it is the token refusal
            if is_person_token_refused(exc):
                raise EgeriaTokenRefused() from exc
            raise

    def __getattr__(self, name: str) -> Any:
        return getattr(self._fn, name)

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(self._fn, name, value)

    def __repr__(self) -> str:
        return f"<guarded {self._fn!r}>"


class _PersonClient:
    """F60: the one seam every call as a signed-in PERSON passes through. `EgeriaClients.of()` hands a route (or
    anything acting as the caller) this wrapper around the pyegeria sub-client; every method called on it is a
    `_GuardedCall`, so Egeria refusing the person's token — the platform restarted since they signed in and every
    token it issued died (live 2026-11-05: the Profile press showed sixteen raw AUTHORIZATION_ERROR_401 lines) —
    becomes `egeria_clients.EgeriaTokenRefused` (401 + the `egeria_token_refused` marker, answered by the app) at
    the call, whichever route made it, instead of pyegeria's raw text through whatever that route says about an
    error. A Caller's clients cannot be refreshed by RE (no password is held): the person signs in again. The
    daemon's clients are never wrapped (F57: they re-mint). Non-callable attributes, and attribute writes, go to
    the client itself; `unwrap_client` gives the client back for a class-level check."""

    __slots__ = ("_client",)

    def __init__(self, client: Any) -> None:
        object.__setattr__(self, "_client", client)

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._client, name)
        if callable(attr) and not isinstance(attr, type):
            return _GuardedCall(attr)
        return attr

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(self._client, name, value)

    def __repr__(self) -> str:
        return f"<as the person: {self._client!r}>"


def unwrap_client(client: Any) -> Any:
    """The pyegeria client inside a person's `_PersonClient` wrapper (F60); anything else unchanged. For a check on
    the client's CLASS (`zone_access._catch_wrapped`), which the wrapper would otherwise hide."""
    return client._client if isinstance(client, _PersonClient) else client


class EgeriaClients:
    """pyegeria sub-clients for ONE identity, created lazily, sharing one token (EgeriaTech's shape).

    `of(cls)` returns the sub-client of pyegeria class `cls`, built and authenticated here and
    nowhere else. `server` overrides the view server (the catalogue gateway's ServerOps talks to
    the integration daemon).
    """

    def __init__(self, identity: EgeriaIdentity, *, purpose: str,
                 view_server: Optional[str] = None, platform_url: Optional[str] = None) -> None:
        from resource_explorer.config import get_config

        egeria = get_config().egeria
        self.identity = identity
        self.purpose = purpose
        self.view_server = view_server or egeria.view_server
        self.platform_url = platform_url or egeria.platform_url
        # Before anything is built or sent: a credential goes only to an allowed platform.
        _check_platform(identity, self.platform_url)
        self.user_id = _client_user(identity)
        self._clients: dict[tuple, Any] = {}
        self._guarded: dict[tuple, _PersonClient] = {}     # F60: a person's wrappers, one per sub-client
        self._token: Optional[str] = identity.token if identity.is_person else None
        self._lock = threading.Lock()

    @property
    def acting_as(self) -> str:
        return self.user_id

    def _password(self) -> str:
        return "" if self.identity.is_person else (self.identity.password or "")

    def _mint(self, client: Any) -> None:
        """Daemon/stored only: mint (or reuse) the shared token for `client`."""
        if self._token and not self._daemon_token_due():
            client.set_bearer_token(self._token)
            return
        token = client.create_egeria_bearer_token()
        if isinstance(token, str) and token and token != "FAILED":
            self._token = token
            for other in self._clients.values():
                if other is not client:
                    other.set_bearer_token(token)

    def _daemon_token_due(self) -> bool:
        if not self._token:
            return True
        exp = _token_expiry(self._token)
        return exp is not None and exp - _DAEMON_REFRESH_MARGIN <= time.time()

    def of(self, cls: Any, *, server: Optional[str] = None) -> Any:
        """The sub-client of pyegeria class `cls` for this identity. For a PERSON it is wrapped (`_PersonClient`,
        F60): a call Egeria refuses as a dead token raises `EgeriaTokenRefused`. The daemon's is the bare client."""
        key = (cls, server or self.view_server)
        with self._lock:
            client = self._clients.get(key)
            if client is None:
                if self.identity.is_person:
                    exp = _token_expiry(self._token or "")
                    if exp is not None and exp <= time.time():
                        raise CallerTokenExpired()
                client = _build(cls, server or self.view_server, self.platform_url, self.user_id,
                                self._password())
                self._clients[key] = client
                if self.identity.is_person:
                    client.set_bearer_token(self._token)
                else:
                    self._mint(client)
            elif not self.identity.is_person and self._daemon_token_due():
                self.refresh()
            if self.identity.is_person:
                guarded = self._guarded.get(key)
                if guarded is None:
                    guarded = self._guarded[key] = _PersonClient(client)
                client = guarded
        _record(self.identity, self.purpose)
        return client

    def refresh(self) -> None:
        """Re-mint the daemon token on every sub-client. A Caller cannot refresh (no password held)."""
        if self.identity.is_person:
            raise CallerTokenExpired()
        clients = list(self._clients.values())
        if not clients:
            return
        token = clients[0].create_egeria_bearer_token()
        if isinstance(token, str) and token and token != "FAILED":
            self._token = token
            for other in clients[1:]:
                other.set_bearer_token(token)


def identity_key(identity: EgeriaIdentity) -> tuple:
    """A hashable key for `identity` that holds no credential (the token is hashed)."""
    return _scope_key(identity, None, None)


def _scope_key(identity: EgeriaIdentity, view_server: Optional[str], platform_url: Optional[str]) -> tuple:
    import hashlib

    token_key = hashlib.sha256(identity.token.encode()).hexdigest() if identity.token else ""
    return (identity.kind, identity.user_id, identity.reason, token_key, view_server, platform_url)


def egeria_client(identity: EgeriaIdentity, *, purpose: str,
                  view_server: Optional[str] = None, platform_url: Optional[str] = None,
                  shared: bool = True) -> EgeriaClients:
    """THE factory. `identity` is `Caller()`, `Daemon(reason, requested_by)` or
    `current_principal()` — never omitted. `purpose` names the use (recorded, logged).
    `shared=False` skips the scope cache: a client one pool thread owns (pyegeria ISSUE-96 binds
    a client's HTTP pool to the event loop of the thread that first drives it)."""
    if not isinstance(identity, EgeriaIdentity) or identity.kind not in _KINDS:
        raise ValueError("egeria_client needs Caller() or Daemon(reason, requested_by=None)")
    if identity.kind == KIND_CALLER and not identity.token:
        raise NoCallerIdentity()
    if identity.kind == KIND_DAEMON and identity.reason not in {r.value for r in DaemonReason}:
        raise ValueError(f"Daemon identity with an unknown reason {identity.reason!r}")
    cache = _scope.get() if shared else None
    if cache is None:
        return EgeriaClients(identity, purpose=purpose, view_server=view_server, platform_url=platform_url)
    key = _scope_key(identity, view_server, platform_url)
    with _scope_lock:
        clients = cache.get(key)
        if clients is None:
            clients = EgeriaClients(identity, purpose=purpose, view_server=view_server,
                                    platform_url=platform_url)
            cache[key] = clients
        else:
            clients.purpose = purpose
    return clients


# ---------------------------------------------------------------------------
# Login check: does Egeria honour the token it just issued?
# ---------------------------------------------------------------------------

TOKEN_ACCEPTED = "accepted"
TOKEN_REFUSED = "refused"
TOKEN_UNREACHABLE = "unreachable"


def classify_token_check_failure(exc: BaseException) -> str:
    """`TOKEN_REFUSED` when Egeria answered and refused this user (a 401 or a 403), else `TOKEN_UNREACHABLE`.

    Decided by exception class and HTTP code along the cause chain (TR-22, `trellis_auth.egeria_errors`), never by
    message text: the old "AUTHORIZATION_ERROR_401" / "User not authorized" / any-403 reading also took a
    relatedHTTPCode 403 that is not a refusal (OMAG-GENERIC-HANDLERS-403-005) for one. A timeout, a refused
    connection or any error that is not Egeria's answer is not a refusal."""
    from trellis_auth.egeria_errors import auth_error_status

    return TOKEN_REFUSED if auth_error_status(exc) is not None else TOKEN_UNREACHABLE


def check_token_accepted(user_id: str, token: str) -> str:
    """ONE cheap read on the view server that needs authorization, made as `user_id` with the
    token just issued, through the same factory every caller call uses. Blocking: run it in an
    executor. Returns `TOKEN_ACCEPTED`, `TOKEN_REFUSED` or `TOKEN_UNREACHABLE`; never raises."""
    try:
        from pyegeria import AutomatedCuration

        identity = EgeriaIdentity(user_id=user_id, token=token, kind=KIND_CALLER)
        client = egeria_client(identity, purpose="login check", shared=False).of(AutomatedCuration)
        client.find_technology_types("*", page_size=1)
        return TOKEN_ACCEPTED
    except Exception as exc:                      # noqa: BLE001 - classified, never swallowed silently
        verdict = classify_token_check_failure(exc)
        log.info("auth: login check for %r read as %s — %s: %s", user_id, verdict, type(exc).__name__, exc)
        return verdict
