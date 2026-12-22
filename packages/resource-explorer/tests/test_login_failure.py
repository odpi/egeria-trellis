"""A database that refuses the login: told apart from every other failure, said with who and why, and offered another login.
No connection is made and every password here is an obvious fake."""
import json

import pytest

from resource_explorer import native_survey_run as nsr
from resource_explorer.credential_check import (
    CredentialCheckError,
    check_database_credential,
    check_run_credential,
    login_failure,
    probe_database_connection,
    run_login_failure,
)
from resource_explorer.registry import DatabaseEntity, ProjectRegistry

PW = "typed-password-not-real"
AT = 'connection to server at "db.example.invalid" (192.0.2.1), port 5432 failed: '
WRONG = AT + 'FATAL:  password authentication failed for user "erin"'


@pytest.mark.parametrize("text,user,why", [
    (WRONG, "erin", "the user or password was not accepted"),
    (AT + 'FATAL:  Peer authentication failed for user "erin"', "erin", "the user or password was not accepted"),
    (AT + 'FATAL:  role "erin" does not exist', "erin", "this user cannot log in to the database"),
    (AT + 'FATAL:  role "erin" is not permitted to log in', "erin", "this user cannot log in to the database"),
    (AT + 'FATAL:  no pg_hba.conf entry for host "192.0.2.9", user "erin", database "shop", no encryption', "erin",
     "the server does not accept this user from this address"),
    (AT + "fe_sendauth: no password supplied", "", "no password was given"),
    (AT + 'FATAL:  permission denied for database "shop"\nDETAIL:  User does not have CONNECT privilege.', "",
     "this user may not connect to this database"),
])
def test_a_refused_login_is_named_with_the_user_and_why(text, user, why):
    got = login_failure(text)
    assert got["user"] == user and got["words"] == f"could not log in{f' as {user}' if user else ''}: {why}"


NOT_LOGIN = [
    AT + "FATAL:  sorry, too many clients already",
    AT + 'FATAL:  database "shop" does not exist',
    AT + "FATAL:  the database system is starting up",
    AT + "Connection refused\n\tIs the server running on that host?",
    'permission denied for table orders', 'role "erin" does not exist', "", None, 5,
]


@pytest.mark.parametrize("text", NOT_LOGIN)
def test_other_failures_are_never_called_a_refused_login(text):
    assert login_failure(text) is None


@pytest.fixture
def db():
    return DatabaseEntity(slug="shop", display_name="Shop", db_type="postgresql", host="db.example.invalid", port=5432, database_name="shop")


def _connect_raises(monkeypatch, text):
    def refuse(*a, **k):
        raise RuntimeError(text)
    monkeypatch.setattr("resource_explorer.surveyors.database.connection.database_connection", refuse)


@pytest.mark.parametrize("text,kind,words", [
    (WRONG + f" ({PW})", "credential", "refused this credential"),
    (NOT_LOGIN[0], "server", "answered but did not accept the connection"),
    (NOT_LOGIN[1], "server", "answered but did not accept the connection"),
    (NOT_LOGIN[3], "unreachable", "could not reach"),
])
def test_the_connect_test_blames_the_login_only_when_it_was_the_login(monkeypatch, db, text, kind, words):
    _connect_raises(monkeypatch, text)
    for check, lead in ((check_database_credential, "Credential not saved"), (check_run_credential, "Not started")):
        with pytest.raises(CredentialCheckError) as err:
            check(db, "erin", PW)
        assert err.value.kind == kind and str(err.value).startswith(lead) and words in str(err.value) and PW not in str(err.value)
    sentence = probe_database_connection("postgresql", db.host, db.port, "shop", "erin", PW)["sentence"]
    assert words in sentence and PW not in sentence


@pytest.mark.parametrize("detail,user", [
    ({"error": WRONG}, "erin"),
    (json.dumps({"error": WRONG}), "erin"),
    ({"errors": ["skipped", WRONG]}, "erin"),
    ({"steps": [{"status": "ok", "detail": "fine"}, {"status": "error", "detail": WRONG}]}, "erin"),
    ({"error": AT + "fe_sendauth: no password supplied", "ran_as": {"user": "one_off", "scope": "this run"}}, "one_off"),
])
def test_a_stored_run_says_its_login_was_refused(detail, user):
    assert run_login_failure(detail)["user"] == user


@pytest.mark.parametrize("detail", [None, "", "not json", [], {}, {"error": NOT_LOGIN[0]}, {"steps": "x", "errors": 3},
                                    {"steps": [{"status": "ok", "detail": WRONG}]}])
def test_a_stored_run_that_was_not_refused_says_nothing(detail):
    assert run_login_failure(detail) is None


@pytest.fixture
def registry(tmp_path, db):
    reg = ProjectRegistry(db_path=str(tmp_path / "t.db"))
    db.db_user, db.db_password = "erin", PW
    reg.register_database(db)
    return reg


@pytest.fixture
def client(registry, monkeypatch):
    from fastapi.testclient import TestClient
    from tests.zone_fakes import open_access

    open_access(monkeypatch, caller_if_none="login-tester")
    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None: setattr(self, "__dict__", registry.__dict__) or None)
    from resource_explorer.web.app import app
    return TestClient(app)


def test_the_analysis_row_and_the_activity_row_carry_it_from_the_stored_run(registry, client, monkeypatch):
    from resource_explorer.activity_logger import log_analysis_run
    from resource_explorer.workflows.analysis import execute_and_record_database_analysis

    def refuse(*a, **k):
        raise RuntimeError(WRONG)
    monkeypatch.setattr("resource_explorer.surveyors.database.database_surveyor.run_database_survey", refuse)
    aid = log_analysis_run(registry, "database", "shop", "Shop", "running", "Running", "schema_inventory", published=None)
    execute_and_record_database_analysis("shop", "schema_inventory", aid, registry=registry)
    want = {"user": "erin", "words": "could not log in as erin: the user or password was not accepted"}
    assert registry.get_analysis_last_run("database", "shop")["schema_inventory"]["login_failure"] == want
    assert client.get(f"/api/activity/{aid}").json()["login_failure"] == want


def test_a_login_for_one_run_is_tested_before_anything_starts(registry, client, monkeypatch):
    _connect_raises(monkeypatch, WRONG)
    started = []
    monkeypatch.setattr("resource_explorer.workflows.survey_definition.start_in_process", lambda *a, **k: started.append(a))
    submitted = []
    monkeypatch.setattr(nsr, "submit_native_survey", lambda *a, **k: submitted.append(a))
    monkeypatch.setattr("resource_explorer.web.routes.native_surveys._run_credential", lambda body, by: (body.db_user, body.db_pwd))
    body = {"db_user": "erin", "db_pwd": PW}
    for url, extra in (("/api/databases/shop/analyses/schema_inventory/run", {}),
                       ("/api/survey-definitions/database/shop/run", {"survey_definition_ref": "SurveyDefinition::x"}),
                       ("/api/native-surveys/database/shop/run", {"process_qualified_name": "SurveyDefinition::x"})):
        r = client.post(url, json={**body, **extra})
        assert r.status_code == 400 and r.json()["detail"].startswith("Not started: the server at"), (url, r.text)
        assert PW not in r.text
    assert not started and not submitted
    assert PW not in json.dumps(registry.list_activity(limit=100), default=str)
    assert registry.get_database("shop").db_user == "erin"


def _problem(step, kind, message, credential=False):
    return {"step": step, "kind": kind, "reason": message, "credential": credential, "login_failure": login_failure(message)}


def test_a_coordinated_run_offers_another_login_for_a_failed_step_too():
    got = nsr._fixable([_problem(2, "failed", WRONG), _problem(3, "failed", WRONG), _problem(4, "failed", "disk full")])
    assert got["kind"] == "login" and got["steps"] == [2, 3] and got["action"] == "use another login"
    assert got["words"] == "steps 2–3 failed · could not log in as erin: the user or password was not accepted"
    assert nsr._fixable([_problem(2, "refused", WRONG)])["words"].startswith("step 2 not run · could not log in as erin")


def test_other_failed_steps_stay_unfixable_and_a_credential_gap_reads_as_before():
    assert nsr._fixable([_problem(2, "failed", NOT_LOGIN[0])]) is None
    gap = nsr._fixable([_problem(2, "refused", "needs `read`: connected as erin, which has SELECT on 3 of 61 relation(s) — grant it", True)])
    assert gap["kind"] == "credential" and gap["action"] == "set the database credential"
