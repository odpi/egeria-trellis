"""Named logins: whose they are, who may use one, and what a run does with one.

Two people, `ann` and `ben`. Everything goes through the web routes and the run queue; only the connection to the surveyed database is
stood in for. Every value is invented.
"""
from __future__ import annotations

import inspect
import json
import logging
import sqlite3
import types

import pytest
from fastapi.testclient import TestClient

from resource_explorer import credential_crypto
from resource_explorer import database_logins as dl
from resource_explorer.registry import DatabaseEntity, ProjectRegistry
from resource_explorer.run_queue import execute_run

SECRET = "Quartz-Lantern#7291"
SHARED_DB_SECRET = "stored-pass-5520"
LOGINS = "/api/databases/shop/logins"
RUN = "/api/databases/shop/analyses/schema_inventory/run"
SURVEY = "/api/survey-definitions/database/shop/run"
DEFINITION = "PostgresFullSurvey"


def _db(slug="shop", **over):
    return DatabaseEntity(**{**dict(slug=slug, display_name="Shop", db_type="postgresql", host="db.example", port=5432,
                                    database_name="shop", db_user="shared_reader", db_password=SHARED_DB_SECRET), **over})


@pytest.fixture
def registry(tmp_path, monkeypatch):
    monkeypatch.setenv("RE_DB_CREDENTIAL_KEY", "x" * 40)
    credential_crypto.reset_credential_key_cache()
    r = ProjectRegistry(db_path=str(tmp_path / "logins.db"))
    r.register_database(_db())
    r.register_database(_db("other"))
    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None: setattr(self, "__dict__", r.__dict__) or None)
    yield r
    credential_crypto.reset_credential_key_cache()


@pytest.fixture(autouse=True)
def tested(monkeypatch):
    """Each login the database was asked about, as (user, password). Accepted, unless the password is "wrong"."""
    from resource_explorer import credential_check as cc

    seen = []

    def check(db, user, password, *a, **k):
        seen.append((user, password))
        if password == "wrong":
            raise cc.CredentialCheckError("credential", f"Credential not saved: the database refused {user}.")

    monkeypatch.setattr(cc, "check_database_credential", check)
    monkeypatch.setattr(cc, "check_run_credential", check)
    return seen


@pytest.fixture
def scans(monkeypatch):
    """What each scan of the surveyed database connected with."""
    seen = []

    def scan(*a, **k):
        seen.append(k["credentials"])
        return {"annotations": [], "errors": []}

    monkeypatch.setattr("resource_explorer.surveyors.database.database_surveyor.run_database_survey", scan)
    return seen


@pytest.fixture
def denied(monkeypatch):
    """People who may not start a run on the database."""
    who = set()

    def decide(reg, entity_type, slug, write, **kw):
        from resource_explorer.run_queue import requested_by

        no = requested_by() in who
        return types.SimpleNamespace(allowed=not no, reason="you may not start actions here" if no else "")

    monkeypatch.setattr("resource_explorer.workflows.curate.resource_access", decide)
    return who


@pytest.fixture
def web(registry, denied, monkeypatch):
    """`web(person, method, path, json)`, as the browser of that person ("" is nobody signed in)."""
    from resource_explorer.web import app as app_module

    now = {"person": ""}
    claims = lambda *a, **k: ({"user_id": now["person"], "sub": now["person"], "egeria_token": "t", "auth_source": "app-jwt"}
                              if now["person"] else None)
    monkeypatch.setattr("resource_explorer.auth.get_current_user", claims)
    client = TestClient(app_module.app)

    def call(person, method, path, body=None):
        now["person"] = person
        return client.request(method, path, json=body)

    return call


def _save(web, person="ann", name="Payroll", **over):
    r = web(person, "POST", LOGINS, {"name": name, "user": "payroll_reader", "password": SECRET, **over})
    assert r.status_code == 201, r.text
    return r.json()


def _names(web, person):
    return [login["name"] for login in web(person, "GET", LOGINS).json()["logins"]]


def _everything_stored(registry) -> str:
    conn = sqlite3.connect(registry.database_url.split("sqlite:///", 1)[-1])
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    dump = {t: [list(r) for r in conn.execute(f'SELECT * FROM "{t}"')] for t in tables}
    conn.close()
    return json.dumps(dump, default=str)


def _work(registry):
    """The worker takes the next run. Nobody is signed in there: the row says who asked."""
    row = registry.claim_next_run("worker")
    assert row, "nothing was queued"
    return execute_run(row, registry)


# ── whose a login is ─────────────────────────────────────────────────────────────────────────────────────────────

def test_a_saved_login_is_its_owners_alone_until_shared(web):
    login = _save(web)
    assert login["mine"] and not login["shared"]
    assert _names(web, "ann") == ["Payroll"]
    assert _names(web, "ben") == [] and _names(web, "") == []
    web("ann", "PUT", f"{LOGINS}/{login['id']}/shared", {"shared": True})
    assert _names(web, "ben") == ["Payroll"]
    web("ann", "PUT", f"{LOGINS}/{login['id']}/shared", {"shared": False})
    assert _names(web, "ben") == []


def test_somebody_elses_private_login_answers_on_every_route_as_one_that_does_not_exist(web, registry):
    theirs, missing = _save(web)["id"], "00000000-0000-0000-0000-000000000000"
    for method, path, body in [
        ("PUT", LOGINS + "/{}/shared", {"shared": True}),
        ("DELETE", LOGINS + "/{}", None),
        ("POST", RUN, {"login_id": "{}"}),
        ("POST", SURVEY, {"survey_definition_ref": DEFINITION, "login_id": "{}"}),
        ("POST", "/api/native-surveys/database/shop/run", {"process_qualified_name": DEFINITION, "login_id": "{}"}),
    ]:
        answers = []
        for login_id in (theirs, missing):
            sent = {k: v.replace("{}", login_id) if isinstance(v, str) else v for k, v in (body or {}).items()} or None
            answers.append(web("ben", method, path.replace("{}", login_id), sent))
        assert answers[0].status_code == 404 and answers[0].json()["detail"] == dl.NOT_AVAILABLE, (path, answers[0].text)
        assert (answers[0].status_code, answers[0].json()) == (answers[1].status_code, answers[1].json()), path
    assert registry.list_runs(limit=10) == [] and _names(web, "ann") == ["Payroll"]


def test_two_people_may_use_the_same_name_and_neither_is_told(web):
    _save(web)
    _save(web, "ben")
    again = web("ann", "POST", LOGINS, {"name": " payroll ", "user": "u", "password": "p"})
    assert again.status_code == 409 and "already have" in again.json()["detail"]


def test_a_name_already_shared_is_told_only_to_the_person_sharing(web):
    a, b = _save(web), _save(web, "ben")
    assert web("ann", "PUT", f"{LOGINS}/{a['id']}/shared", {"shared": True}).status_code == 200
    r = web("ben", "PUT", f"{LOGINS}/{b['id']}/shared", {"shared": True})
    assert r.status_code == 409 and "already named Payroll" in r.json()["detail"]


def test_a_shared_login_can_be_used_but_not_changed_by_others(web):
    login = _save(web)
    web("ann", "PUT", f"{LOGINS}/{login['id']}/shared", {"shared": True})
    for r in (web("ben", "DELETE", f"{LOGINS}/{login['id']}"),
              web("ben", "PUT", f"{LOGINS}/{login['id']}/shared", {"shared": False})):
        assert r.status_code == 403 and "Only ann" in r.json()["detail"]
    assert _names(web, "ben") == ["Payroll"]


def test_saving_needs_a_sign_in_and_the_right_to_run(web, denied, tested):
    body = {"name": "n", "user": "u", "password": "p"}
    assert web("", "POST", LOGINS, body).status_code == 401
    denied.add("ben")
    assert web("ben", "POST", LOGINS, body).status_code == 403
    assert tested == []


def test_a_login_the_database_refuses_is_not_kept(web):
    r = web("ann", "POST", LOGINS, {"name": "n", "user": "u", "password": "wrong"})
    assert r.status_code == 400 and r.json()["detail"].startswith("Login not saved")
    assert _names(web, "ann") == []


# ── what a run does with one ─────────────────────────────────────────────────────────────────────────────────────

def test_an_analysis_runs_with_the_login_chosen_and_its_results_say_which(web, registry, scans):
    login = _save(web)
    started = web("ann", "POST", RUN, {"login_id": login["id"]}).json()
    target = registry.get_run(started["run_id"])
    assert login["id"] in json.dumps(target["target"]) and target["requested_by"] == "ann"
    assert _work(registry).state == "succeeded"
    assert scans == [{"user": "payroll_reader", "password": SECRET}]
    detail = json.loads(registry.get_activity(started["activity_id"])["detail"])
    assert detail["ran_as"] == {"user": "payroll_reader", "scope": "saved login", "login": "Payroll", "login_id": login["id"],
                                "login_owner": "ann", "login_shared": False}


def test_with_no_login_chosen_the_shared_one_is_used(web, registry, scans):
    _save(web)
    web("ann", "POST", RUN)
    _work(registry)
    assert scans == [{"user": "shared_reader", "password": SHARED_DB_SECRET}]


@pytest.mark.parametrize("path,body", [(RUN, {}), (SURVEY, {"survey_definition_ref": DEFINITION})], ids=["analysis", "survey"])
@pytest.mark.parametrize("then", ["removed", "unshared", "moved"])
def test_a_run_whose_login_went_away_before_it_started_stops_and_says_so(web, registry, scans, monkeypatch, path, body, then):
    ran = []
    monkeypatch.setattr("resource_explorer.workflows.survey_definition.run_definition", lambda *a, **k: ran.append(a))
    login = _save(web)
    web("ann", "PUT", f"{LOGINS}/{login['id']}/shared", {"shared": True})
    started = web("ben", "POST", path, {**body, "login_id": login["id"]})
    assert started.status_code == 200, started.text
    if then == "removed":
        web("ann", "DELETE", f"{LOGINS}/{login['id']}")
    elif then == "unshared":
        web("ann", "PUT", f"{LOGINS}/{login['id']}/shared", {"shared": False})
    else:
        with registry._conn() as conn:
            conn.execute("UPDATE databases SET host = 'elsewhere.example' WHERE slug = 'shop'")
    assert _work(registry).state == "failed"
    assert scans == [] and ran == []                       # neither with that login nor with the shared one
    entry = registry.get_activity(started.json()["activity_id"])
    assert entry["status"] == "error" and entry["summary"].startswith("Not run: ")
    assert ("another address" if then == "moved" else "not available to you") in entry["summary"]


def test_a_survey_gets_the_login_and_the_queue_never_holds_it(web, registry, monkeypatch):
    got = []

    def run(entity_type, slug, params):
        got.append((params.db_user, params.db_pwd, params.credential_scope, params.engine_override, dl.current_record()))
        raise RuntimeError(f"could not connect with {params.db_pwd}")

    monkeypatch.setattr("resource_explorer.workflows.survey_definition.run_definition", run)
    login = _save(web)
    started = web("ann", "POST", SURVEY, {"survey_definition_ref": DEFINITION, "login_id": login["id"], "engine": "prefect"}).json()
    params = registry.get_run(started["run_id"])["target"]
    params = (json.loads(params) if isinstance(params, str) else params)["params"]
    assert params["login_id"] == login["id"] and SECRET not in json.dumps(params) and not params.get("db_user")
    _work(registry)
    assert got[0][:4] == ("payroll_reader", SECRET, "saved login", "resource-explorer")      # never a Prefect worker
    assert got[0][4]["login"] == "Payroll"
    assert SECRET not in _everything_stored(registry)


def test_the_password_is_in_no_answer_row_or_log(web, registry, scans, monkeypatch, caplog):
    def fails(*a, **k):
        raise RuntimeError(f"connection to db failed: password={k['credentials']['password']}")

    caplog.set_level(logging.DEBUG)
    answers = []
    login = _save(web)
    answers.append(json.dumps(login))
    answers.append(web("ann", "GET", LOGINS).text)
    answers.append(web("ann", "PUT", f"{LOGINS}/{login['id']}/shared", {"shared": True}).text)
    monkeypatch.setattr("resource_explorer.surveyors.database.database_surveyor.run_database_survey", fails)
    started = web("ann", "POST", RUN, {"login_id": login["id"]})
    answers.append(started.text)
    outcome = _work(registry)
    answers.append(str(outcome))
    answers.append(json.dumps(registry.get_activity(started.json()["activity_id"]), default=str))
    answers.append(web("ann", "POST", LOGINS, {"name": ["x"], "password": SECRET}).text)       # the 422 answer
    answers.append(repr(dl.resolve(registry, registry.get_database("shop"), login["id"], "ann")))
    assert not [a for a in answers if SECRET in a]
    assert SECRET not in caplog.text
    assert SECRET not in _everything_stored(registry)


@pytest.mark.parametrize("path,body", [
    ("/api/schedules/database/shop", {"analysis_id": "schema_inventory", "schedule": "daily"}),
    ("/api/databases/shop/chain", {"name": "scouting"}),
])
def test_schedules_and_runs_of_several_analyses_take_no_saved_login(web, registry, path, body):
    login = _save(web)
    r = web("ann", "POST", path, {**body, "login_id": login["id"]})
    assert r.status_code == 422 and "shared login" in r.json()["detail"], r.text
    assert registry.list_runs(limit=10) == []


def test_a_login_is_for_the_database_it_was_saved_on(web):
    login = _save(web)
    r = web("ann", "POST", RUN.replace("/shop/", "/other/"), {"login_id": login["id"]})
    assert r.status_code == 404 and r.json()["detail"] == dl.NOT_AVAILABLE


def test_a_saved_login_and_a_typed_one_together_are_refused(web):
    login = _save(web)
    for path, body in ((RUN, {}), (SURVEY, {"survey_definition_ref": DEFINITION})):
        assert web("ann", "POST", path, {**body, "login_id": login["id"], "db_user": "u", "db_pwd": "p"}).status_code == 422


# ── what stays private, and what stays as it was ─────────────────────────────────────────────────────────────────

def test_activity_tells_about_shared_logins_only(web, registry):
    login = _save(web)
    web("ann", "DELETE", f"{LOGINS}/{login['id']}")
    assert registry.list_activity(limit=50) == []
    login = _save(web)
    web("ann", "PUT", f"{LOGINS}/{login['id']}/shared", {"shared": True})
    assert [r["summary"] for r in registry.list_activity(limit=50)] == ["ann shared the login Payroll"]


@pytest.mark.parametrize("empty", [None, "  "])
def test_with_no_encryption_key_set_a_login_is_not_saved_and_one_already_saved_still_works(web, registry, tested, monkeypatch, empty):
    assert web("ann", "GET", LOGINS).json()["cannot_save"] == ""
    _save(web)
    before, asked = _everything_stored(registry), len(tested)
    monkeypatch.delenv("RE_DB_CREDENTIAL_KEY")
    if empty:
        monkeypatch.setenv("RE_DB_CREDENTIAL_KEY", empty)
    credential_crypto.reset_credential_key_cache()
    r = web("ann", "POST", LOGINS, {"name": "Second", "user": "u", "password": "p"})
    assert r.status_code == 409 and r.json()["detail"] == dl.NEEDS_A_KEY == web("ann", "GET", LOGINS).json()["cannot_save"]
    assert "TRELLIS_DB_CREDENTIAL_KEY" in dl.NEEDS_A_KEY and "for this run only" in dl.NEEDS_A_KEY
    assert _everything_stored(registry) == before and len(tested) == asked, "nothing kept, and the database not asked"
    assert _names(web, "ann") == ["Payroll"]


def test_the_databases_own_login_is_untouched_and_removing_the_database_removes_its_logins(web, registry):
    login = _save(web)
    db = registry.get_database("shop")
    assert (db.db_user, db.db_password) == ("shared_reader", SHARED_DB_SECRET)
    registry.remove_database("shop")
    assert login["id"] not in _everything_stored(registry)


def test_a_survey_row_says_which_login_it_was_made_with(registry):
    record = {"user": "u", "login": "Payroll", "login_id": "1", "login_owner": "ann"}
    with dl.recorded_as(record):
        registry.record_database_survey("shop", 1, 1, 1, {"schema_info": {"schemas": []}}, surveyed_at="2026-12-23T10:00:00")
    registry.record_database_survey("shop", 1, 1, 1, {"schema_info": {"schemas": []}}, surveyed_at="2026-12-23T11:00:00")
    rows = {r["surveyed_at"]: r["login_json"] for r in registry.get_database_surveys("shop")}
    assert sorted(map(bool, rows.values())) == [False, True]
    assert json.loads(next(v for v in rows.values() if v)) == record


def test_a_registry_with_data_gains_the_table_and_keeps_its_rows(tmp_path):
    path = str(tmp_path / "old.db")
    r = ProjectRegistry(db_path=path)
    r.register_database(_db())
    with r._conn() as conn:
        conn.execute("DROP TABLE database_logins")
    r = ProjectRegistry(db_path=path)
    assert r.get_database("shop").db_user == "shared_reader"
    assert dl.list_for(r, r.get_database("shop"), "ann") == []


# ── one place decides ────────────────────────────────────────────────────────────────────────────────────────────

def test_the_password_is_read_only_after_the_rule():
    source = inspect.getsource(dl)
    assert source.count("decrypt_db_password(") == 1 and "decrypt_db_password(" in inspect.getsource(dl.resolve)
    assert "_usable(" in inspect.getsource(dl.resolve) and "may_use(" in inspect.getsource(dl._usable)
    assert source.count('["owner"] == person or') == 1
