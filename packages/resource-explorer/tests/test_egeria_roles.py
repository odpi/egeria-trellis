"""What a person may do in RE comes from their Egeria groups, read at sign-in (egeria_roles.py).

Both sign-ins; each group and none; an account that is not AVAILABLE or not there; Egeria not reachable (a young copy,
an old one, none) and refusing; an install with no Egeria; a Portal token, and an app token from another app with the
same secret, that claim admin; the words of a refusal. Egeria is faked at ``read_account``, and once at the client."""
from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from resource_explorer import egeria_roles as er
from resource_explorer.registry import ProjectRegistry

SECRET, PORTAL = "test-secret-for-roles", "test-portal-secret-for-roles"


def _account(*groups, status="AVAILABLE"):
    return {"userId": "x", "userAccountStatus": status, "securityGroups": ["allOfUs", *groups]}


@pytest.fixture
def world(tmp_path, monkeypatch):
    import resource_explorer.auth as re_auth

    reg = ProjectRegistry(db_path=str(tmp_path / "roles.db"))
    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **kw: setattr(self, "__dict__", reg.__dict__) or None)
    monkeypatch.setenv("RE_JWT_SECRET", SECRET)
    monkeypatch.setenv("RE_PORTAL_SECRET", PORTAL)
    re_auth.reset_auth_secrets_cache()
    monkeypatch.setattr(re_auth, "login_with_password", lambda u, p: _bearer(u))
    monkeypatch.setattr("resource_explorer.egeria_clients.check_token_accepted", lambda u, t: "accepted")
    monkeypatch.setattr(er, "egeria_configured", lambda: True)
    from resource_explorer.web.app import app

    yield reg, TestClient(app)
    re_auth.reset_auth_secrets_cache()


def _bearer(user: str) -> str:
    return jwt.encode({"sub": user, "exp": 9999999999}, "k" * 32, algorithm="HS256")


def _egeria(monkeypatch, answer):
    """Egeria answers with this account (None: it returned none), or raises."""
    asked = []

    def read(user_id, token, account=""):
        asked.append((user_id, token))
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(er, "read_account", read)
    return asked


def _sign_in(client, how, user="erin", portal_role="user"):
    if how == "re":
        r = client.post("/api/auth/login", json={"username": user, "password": "p"})
    else:
        token = jwt.encode({"sub": user, "role": portal_role, "display_name": user, "egeria_token": _bearer(user),
                            "exp": 9999999999}, PORTAL, algorithm="HS256")
        r = client.post("/api/auth/portal", json={"portal_token": token})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _me(client, headers) -> dict:
    return client.get("/api/auth/me", headers=headers).json()


# ── both sign-ins ───────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("how", ["re", "portal"])
@pytest.mark.parametrize("groups, role", [
    ([er.ADMIN_GROUP], "admin"), ([er.CURATOR_GROUP], "curator"), ([er.CURATOR_GROUP, er.ADMIN_GROUP], "admin"),
    ([], "user"), (["someOtherAdmins"], "user"),
])
def test_the_group_gives_the_role_on_both_sign_ins(world, monkeypatch, how, groups, role):
    _reg, client = world
    asked = _egeria(monkeypatch, _account(*groups))
    me = _me(client, _sign_in(client, how))
    assert me["role"] == role and me["role_source"] == "egeria"
    assert me["role_words"].startswith(f"{role}, from Egeria at ")
    assert asked == [("erin", _bearer("erin"))], "their own account, with their own token, once"


@pytest.mark.parametrize("how", ["re", "portal"])
@pytest.mark.parametrize("status", ["DISABLED", "LOCKED", "CREDENTIALS_EXPIRED", None])
def test_an_account_that_is_not_available_is_a_user(world, monkeypatch, how, status):
    _reg, client = world
    _egeria(monkeypatch, _account(er.ADMIN_GROUP, status=status))
    me = _me(client, _sign_in(client, how))
    assert me["role"] == "user" and "your Egeria account is" in me["role_words"]


def test_a_portal_token_claiming_admin_is_a_user_unless_egeria_says_so(world, monkeypatch):
    _reg, client = world
    _egeria(monkeypatch, _account())
    assert _me(client, _sign_in(client, "portal", portal_role="admin"))["role"] == "user"


def test_a_role_re_did_not_record_is_not_honoured(world):
    """EA, Studio and the Portal can share the signing secret: an app token of theirs decodes here, role and all."""
    from resource_explorer.auth import identity_from_claims

    _reg, client = world
    foreign = jwt.encode({"sub": "erin", "user_id": "erin", "role": "admin", "egeria_token": _bearer("erin"),
                          "exp": 9999999999}, SECRET, algorithm="HS256")
    assert _me(client, {"Authorization": f"Bearer {foreign}"})["role"] == "user"
    assert identity_from_claims({"sub": "erin", "role": "admin"}).role == "user"
    assert identity_from_claims({"sub": "erin", "role": "admin", "role_source": "made up"}).role == "user"
    assert identity_from_claims({"sub": "erin", "role": "admin", "role_source": "egeria"}).role == "admin"


# ── the local copy ──────────────────────────────────────────────────────────────────────────────────────────────────

NOT_REACHED = er.RoleNotReadable("Egeria not reachable")


def _keep(reg, days_old: float, role="admin"):
    at = (datetime.now(UTC) - timedelta(days=days_old)).isoformat(timespec="seconds")
    er.save_copy(reg, "erin", er.Role(role, er.EGERIA, [er.ADMIN_GROUP], at))
    return at[:10]


def test_not_reachable_uses_a_young_copy_and_says_as_of(world, monkeypatch):
    reg, client = world
    day = _keep(reg, 6.9)
    _egeria(monkeypatch, NOT_REACHED)
    me = _me(client, _sign_in(client, "re"))
    assert me["role"] == "admin" and me["role_source"] == "cached"
    assert me["role_words"] == f"admin (as of {day}; Egeria not reachable)"


def test_not_reachable_with_an_old_copy_or_none_is_a_user(world, monkeypatch):
    reg, client = world
    _egeria(monkeypatch, NOT_REACHED)
    assert _me(client, _sign_in(client, "re"))["role"] == "user"
    _keep(reg, 7.1)
    me = _me(client, _sign_in(client, "re"))
    assert me["role"] == "user" and "too old to use" in me["role_words"]
    monkeypatch.setenv(er.CACHE_DAYS_ENV, "30")
    assert _me(client, _sign_in(client, "re"))["role"] == "admin"
    monkeypatch.setenv(er.CACHE_DAYS_ENV, "0")
    assert _me(client, _sign_in(client, "re"))["role"] == "user"
    _keep(reg, -2)
    assert er.role_at_sign_in("erin", "t", registry=reg).role == "user", "a copy from the future is not believed"


@pytest.mark.parametrize("kept, role, source", [("curator", "curator", "cached"), (None, "user", "not_read")])
def test_a_portal_sign_in_with_egeria_out_of_reach_never_takes_the_portals_role(world, monkeypatch, kept, role, source):
    """It signs in without having been checked, so its role is the kept copy's or user, whatever the Portal says."""
    reg, client = world
    if kept:
        _keep(reg, 1, role=kept)
    _egeria(monkeypatch, NOT_REACHED)
    monkeypatch.setattr("resource_explorer.egeria_clients.check_token_accepted", lambda u, t: "unreachable")
    me = _me(client, _sign_in(client, "portal", portal_role="admin"))
    assert (me["role"], me["role_source"]) == (role, source)


def test_a_refusal_is_an_answer_so_the_copy_is_not_used(world, monkeypatch):
    reg, _client = world
    _keep(reg, 1)
    _egeria(monkeypatch, er.RoleNotReadable("Egeria refused the read", refused=True))
    got = er.role_at_sign_in("erin", "t", registry=reg)
    assert got.role == "user" and got.why == "Egeria refused the read"


@pytest.mark.parametrize("answer", [_account(), _account(er.ADMIN_GROUP, status="DISABLED")])
def test_egeria_wins_over_the_copy_removals_included(world, monkeypatch, answer):
    reg, _client = world
    _keep(reg, 1)
    _egeria(monkeypatch, answer)
    assert er.role_at_sign_in("erin", "t", registry=reg).role == "user"
    assert er.read_copy(reg, "erin").role == "user"
    _egeria(monkeypatch, NOT_REACHED)
    assert er.role_at_sign_in("erin", "t", registry=reg).role == "user", "and it stays removed when Egeria goes away"


def test_an_empty_answer_is_a_user_now_and_leaves_the_copy_alone(world, monkeypatch):
    """Egeria returns nothing both when it has no such account and when its own read failed."""
    reg, client = world
    _keep(reg, 1)
    before = reg.get_setting("re_role::erin")
    _egeria(monkeypatch, None)
    me = _me(client, _sign_in(client, "re"))
    assert me["role"] == "user" and me["role_words"].endswith("Egeria returned no account for you")
    assert reg.get_setting("re_role::erin") == before
    _egeria(monkeypatch, NOT_REACHED)
    assert er.role_at_sign_in("erin", "t", registry=reg).role == "admin", "the last real answer still stands"


def test_a_token_check_that_failed_does_not_stand_for_the_role_read(world, monkeypatch):
    """The check answers "unreachable" for anything but a refusal (a 500, a slow or unreadable answer), so it cannot say
    that Egeria is out of reach: someone removed from the admin group would keep the copy's role."""
    reg, client = world
    _keep(reg, 1)
    asked = _egeria(monkeypatch, _account())
    monkeypatch.setattr("resource_explorer.egeria_clients.check_token_accepted", lambda u, t: "unreachable")
    me = _me(client, _sign_in(client, "re"))
    assert len(asked) == 1 and (me["role"], me["role_source"]) == ("user", "egeria")
    assert er.read_copy(reg, "erin").role == "user"


def test_the_read_is_given_up_at_the_bound_and_the_copy_answers(world, monkeypatch):
    import threading
    import time

    reg, _client = world
    _keep(reg, 1)
    release = threading.Event()

    class Slow(_Officer):
        def get_user_account(self, *a, **k):
            release.wait(10)

    assert er.READ_TIMEOUT_SECONDS <= 5
    monkeypatch.setattr(er, "READ_TIMEOUT_SECONDS", 0.1)
    monkeypatch.setattr("resource_explorer.zone_access._platform", lambda: ("plat", None))
    monkeypatch.setattr("resource_explorer.egeria_clients.egeria_client", lambda identity, **kw: Slow(None))
    t0 = time.monotonic()
    try:
        got = er.role_at_sign_in("erin", "t", registry=reg)
    finally:
        release.set()
    assert time.monotonic() - t0 < 5 and (got.role, got.source) == ("admin", "cached")


def test_the_copy_holds_the_role_and_nothing_else_of_the_account(world, monkeypatch):
    reg, _client = world
    _egeria(monkeypatch, {**_account(er.CURATOR_GROUP), "email": "erin@example.org"})
    er.role_at_sign_in("erin", "t", registry=reg)
    kept = json.loads(reg.get_setting("re_role::erin"))
    assert sorted(kept) == ["checked_at", "groups", "role"] and kept["groups"] == [er.CURATOR_GROUP]


def test_an_answer_that_could_not_be_kept_says_so(world, monkeypatch):
    reg, _client = world
    _egeria(monkeypatch, _account(er.CURATOR_GROUP))

    def broken(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(er, "save_copy", broken)
    got = er.role_at_sign_in("erin", "t", registry=reg)
    assert got.role == "curator" and got.why == er.COPY_NOT_KEPT


@pytest.mark.parametrize("junk", ["", "{", "[]", '{"role": "admin"}', '{"role": "root", "checked_at": "2026-12-15T00:00:00+00:00"}',
                                  '{"role": "admin", "checked_at": "2026-12-15T00:00:00"}'])
def test_a_copy_that_cannot_be_read_gives_nothing(world, monkeypatch, junk):
    reg, _client = world
    reg.set_setting("re_role::erin", junk)
    _egeria(monkeypatch, NOT_REACHED)
    assert er.role_at_sign_in("erin", "t", registry=reg).role == "user"


# ── no Egeria at all ────────────────────────────────────────────────────────────────────────────────────────────────

def test_bootstrap_admins_only_without_an_egeria_and_each_use_is_logged(world, monkeypatch, caplog):
    reg, _client = world
    monkeypatch.setenv(er.BOOTSTRAP_ENV, "erin, sam")
    _egeria(monkeypatch, _account())
    with caplog.at_level(logging.WARNING):
        got = er.role_at_sign_in("erin", "t", registry=reg)
    assert got.role == "user" and "is not used" in caplog.text, "an Egeria is configured: the list is ignored, and the log says so"
    caplog.clear()
    _egeria(monkeypatch, NOT_REACHED)
    assert er.role_at_sign_in("sam", "t", registry=reg).role == "user", "not reachable is not the same as none"
    monkeypatch.setattr(er, "egeria_configured", lambda: False)
    asked = _egeria(monkeypatch, _account(er.ADMIN_GROUP))
    with caplog.at_level(logging.WARNING):
        got = er.role_at_sign_in("erin", "t", registry=reg)
    assert (got.role, got.source) == ("admin", "bootstrap") and "RE_BOOTSTRAP_ADMINS" in caplog.text
    assert er.role_at_sign_in("mallory", "t", registry=reg).role == "user" and asked == []


# ── the read itself ─────────────────────────────────────────────────────────────────────────────────────────────────

class _Officer:
    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def of(self, cls):
        return self

    def get_user_account(self, platform, user_id, **kw):
        self.calls.append((platform, user_id, kw))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def test_the_account_is_read_as_the_person(monkeypatch):
    officer, made = _Officer(_account(er.ADMIN_GROUP)), []
    monkeypatch.setattr("resource_explorer.zone_access._platform", lambda: ("plat", "g-1"))
    monkeypatch.setattr("resource_explorer.egeria_clients.egeria_client",
                        lambda identity, **kw: made.append(identity) or officer)
    assert er.role_of_account(er.read_account("erin", "tok")).role == "admin"
    assert (made[0].user_id, made[0].token, made[0].kind) == ("erin", "tok", "caller")
    assert officer.calls == [("plat", "erin", {"platform_guid": "g-1"})]


def test_a_failed_read_is_never_no_groups(monkeypatch):
    monkeypatch.setattr("resource_explorer.zone_access._platform", lambda: ("plat", None))
    monkeypatch.setattr("resource_explorer.egeria_clients.egeria_client",
                        lambda identity, **kw: _Officer(ConnectionError("down")))
    with pytest.raises(er.RoleNotReadable) as e:
        er.read_account("erin", "tok")
    assert str(e.value) == "Egeria not reachable" and e.value.refused is False


# ── the words, and the command ──────────────────────────────────────────────────────────────────────────────────────

def test_a_refusal_names_the_groups_and_the_callers_role(world, monkeypatch):
    from resource_explorer.a2a_auth import CallerIdentity
    from resource_explorer.investigation_rights import change_rights, owner_rights
    from resource_explorer.resource_rights import refusal

    reg, client = world
    who = CallerIdentity("erin", None, "app-jwt", role_words="user, from Egeria at 2026-12-15 02:40 UTC")
    both = "a member of ResourceExplorerCurators or ResourceExplorerAdmins"
    mine = "(Your role: user, from Egeria at 2026-12-15 02:40 UTC.)"
    for said in (change_rights({"created_by": "owen"}, who)[1], change_rights({}, who)[1], owner_rights(who)[1],
                 refusal(reg, "filesystem", "share", who)):
        assert both in said and said.endswith(mine), said
    assert change_rights({"created_by": "erin"}, who) == (True, "")
    # End to end: the session's own words reach the refusal.
    _egeria(monkeypatch, _account())
    inv = reg.create_investigation("Looking", egeria_binding="local")
    with reg._conn() as conn:
        conn.execute("UPDATE investigations SET created_by = 'owen', visibility = 'shared' WHERE slug = ?", (inv["slug"],))
    r = client.put(f"/api/investigations/{inv['slug']}/owner", headers=_sign_in(client, "re"), json={"owner": "erin"})
    assert r.status_code == 403 and both in r.json()["detail"] and "(Your role: user, from Egeria at " in r.json()["detail"]
    _egeria(monkeypatch, _account(er.CURATOR_GROUP))
    r = client.put(f"/api/investigations/{inv['slug']}/owner", headers=_sign_in(client, "re"), json={"owner": "erin"})
    assert r.status_code == 200, r.text


def test_roles_list_prints_the_copies_and_changes_nothing(world, monkeypatch):
    from types import SimpleNamespace
    from unittest import mock

    from resource_explorer.cli import main as cli

    reg, _client = world
    _egeria(monkeypatch, _account(er.ADMIN_GROUP))
    er.role_at_sign_in("erin", "t", registry=reg)
    out = CliRunner().invoke(cli.app, ["roles", "list"]).output
    assert "erin: admin · read " in out and out.strip().endswith(er.ADMIN_GROUP)
    _egeria(monkeypatch, _account())
    with mock.patch("resource_explorer.cli.session.require_and_activate",
                    return_value=SimpleNamespace(user_id="op", token="t")):
        out = CliRunner().invoke(cli.app, ["roles", "list", "erin"])
    assert out.exit_code == 0 and "erin: user, from Egeria at " in out.output
    assert er.read_copy(reg, "erin").role == "admin", "a look from the command line does not change anyone's copy"


# ── what the connection panel says under the role ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("groups, role, note", [([er.ADMIN_GROUP], "admin", ""), ([er.CURATOR_GROUP], "curator", ""),
                                                ([], "user", er.ROLE_NOTE)])
def test_me_says_what_the_role_allows(world, monkeypatch, groups, role, note):
    _reg, client = world
    _egeria(monkeypatch, _account(*groups))
    me = _me(client, _sign_in(client, "re"))
    assert (me["role"], me["role_allows"], me["role_note"]) == (role, er.ROLE_ALLOWS[role], note)


def test_a_kept_role_says_what_it_allows_and_a_role_not_read_says_how_roles_are_set(world, monkeypatch):
    reg, client = world
    er.save_copy(reg, "erin", er.role_of_account(_account(er.CURATOR_GROUP)))
    _egeria(monkeypatch, er.RoleNotReadable("Egeria not reachable"))
    me = _me(client, _sign_in(client, "re"))
    assert "(as of " in me["role_words"] and me["role_allows"] == er.ROLE_ALLOWS["curator"] and me["role_note"] == ""
    _egeria(monkeypatch, er.RoleNotReadable("Egeria refused the read", refused=True))
    me = _me(client, _sign_in(client, "re"))
    assert me["role_words"] == "user; Egeria refused the read"
    assert me["role_allows"] == er.ROLE_ALLOWS["user"] and me["role_note"] == er.ROLE_NOTE


def test_signed_out_and_an_install_with_no_egeria_get_no_note(world, monkeypatch):
    _reg, client = world
    assert _me(client, {}) == {"authenticated": False}
    monkeypatch.setattr(er, "egeria_configured", lambda: False)
    assert er.role_details({})["role_note"] == "", "there are no groups to sign in again for"


def test_the_words_match_the_checks(world, monkeypatch):
    """One line for admin and curator because the checks are one. If either changes, the words must."""
    from types import SimpleNamespace

    from resource_explorer.a2a_auth import CallerIdentity
    from resource_explorer.config import FeedbackConfig
    from resource_explorer.investigation_rights import change_rights
    from resource_explorer.resource_rights import refusal
    from resource_explorer.web import admin_auth
    from resource_explorer.workflows.curate import CURATOR_ROLES

    reg, _client = world
    assert CURATOR_ROLES == {er.ADMIN, er.CURATOR} and er.ROLE_ALLOWS[er.ADMIN] == er.ROLE_ALLOWS[er.CURATOR]
    assert "published only by the investigation's owner" in er.ROLE_ALLOWS[er.CURATOR]
    for role, may in ((er.ADMIN, True), (er.CURATOR, True), (er.USER, False)):
        who = CallerIdentity("erin", None, "app-jwt", role=role)
        assert change_rights({"created_by": "owen"}, who)[0] is may
        assert change_rights({"created_by": "erin"}, who)[0] is True
        assert (refusal(reg, "filesystem", "share", who) == "") is may
    # "set separately": the Admin page's check reads the host's list, not the role.
    monkeypatch.setattr("resource_explorer.auth.get_current_user",
                        lambda request: {"sub": "erin", "role": "admin", "role_source": "egeria"})
    request = SimpleNamespace(headers={})
    assert admin_auth.is_admin_request(request, FeedbackConfig(admin_users=["owen"], admin_token="")) is False
    assert admin_auth.is_admin_request(request, FeedbackConfig(admin_users=["erin"], admin_token="")) is True
