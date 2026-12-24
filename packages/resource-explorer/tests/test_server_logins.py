"""Database server logins are saved the same way as database logins, and a command moves saved logins to a new encryption
key (credential_rekey.py)."""
from __future__ import annotations

import json
import logging
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from resource_explorer import credential_crypto as cc
from resource_explorer import credential_rekey, registry as registry_module
from resource_explorer.credential_rekey import RekeyRefused, move_saved_logins
from resource_explorer.registry import DatabaseEntity, DatabaseServer, ProjectRegistry

TABLES = {"databases": "slug", "db_servers": "slug", "database_logins": "id"}
SECRETS = [f"made-up-{n}" for n in ("new", "host", "former", "plain", "lost", "server", "login")]


def _key(monkeypatch, value="", host="this-host"):
    for name in ("RE_DB_CREDENTIAL_KEY", "TRELLIS_DB_CREDENTIAL_KEY"):
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("RE_DB_CREDENTIAL_KEY", value)
    monkeypatch.setenv("HOSTNAME", host)
    cc.reset_credential_key_cache()


@pytest.fixture(autouse=True)
def _keys(monkeypatch):
    _key(monkeypatch, "key-one")
    registry_module._UNREADABLE_LOGGED.clear()
    yield
    monkeypatch.undo()
    cc.reset_credential_key_cache()


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.requires_pgvector)])
def reg(request, tmp_path):
    if request.param == "sqlite":
        yield ProjectRegistry(db_path=str(tmp_path / "r.db"))
        return
    # A schema of its own for each test (the tables are made once per address in a process): the command reads whole
    # tables, and the session's test schema holds other tests' rows.
    import psycopg2

    shared, own = request.getfixturevalue("pg_registry").database_url, f"{request.getfixturevalue('pg_test_schema')}_{uuid.uuid4().hex[:8]}"

    def ddl(*statements):
        conn = psycopg2.connect(shared)
        conn.autocommit = True
        with conn.cursor() as cur:
            for statement in statements:
                cur.execute(statement)
        conn.close()

    ddl(f'DROP SCHEMA IF EXISTS "{own}" CASCADE', f'CREATE SCHEMA "{own}"')
    r = ProjectRegistry(database_url=shared.replace(f"search_path%3D{request.getfixturevalue('pg_test_schema')}", f"search_path%3D{own}"))
    with r._conn() as conn:
        assert conn.execute("SELECT current_schema()").fetchone()[0] == own
    yield r
    r.engine.dispose()
    ddl(f'DROP SCHEMA "{own}" CASCADE')


def _server(r, slug, password="made-up-server"):
    r.register_server(DatabaseServer(slug=slug, display_name=slug, host="db.example", port=5432, db_user="reader", db_password=password))


def _database(r, slug, password):
    r.register_database(DatabaseEntity(slug=slug, display_name=slug, db_type="postgresql", host="db.example", port=5432,
                                       database_name=slug, db_user="reader", db_password=password))


def _login(r, login_id, database, password):
    with r._conn() as conn:
        conn.execute("INSERT INTO database_logins (id, database_slug, owner, name, name_key, db_user, db_password, address, created_at) "
                     "VALUES (?, ?, 'ann', ?, ?, 'reader', ?, 'a', 't')",
                     (login_id, database, login_id, login_id, cc.encrypt_db_password(password)))


def _raw(r):
    with r._conn() as conn:
        return {f"{t}.{row[k]}": row["db_password"] for t, k in TABLES.items()
                for row in conn.execute(f"SELECT {k}, db_password FROM {t}").fetchall()}


def _store(r, table, slug, value):
    with r._conn() as conn:
        conn.execute(f"UPDATE {table} SET db_password = ? WHERE slug = ?", (value, slug))


# ── server entries ──────────────────────────────────────────────────────────

def test_a_server_login_is_stored_encrypted_and_read_back(reg):
    _server(reg, "s1")
    assert cc.is_encrypted(_raw(reg)["db_servers.s1"])
    for s in (reg.get_server("s1"), *reg.list_servers()):
        assert (s.db_password, s.credential_status) == ("made-up-server", "ok")
    _server(reg, "s2", "")
    assert _raw(reg)["db_servers.s2"] == "" and reg.get_server("s2").credential_status == "none"


def test_without_a_key_a_new_login_is_encrypted_and_a_stored_row_is_not_rewritten(reg, monkeypatch):
    _key(monkeypatch)
    _server(reg, "s1")
    assert cc.is_encrypted(_raw(reg)["db_servers.s1"])
    _store(reg, "db_servers", "s1", "made-up-plain")
    assert reg.get_server("s1").db_password == reg.list_servers()[0].db_password == "made-up-plain"
    assert _raw(reg)["db_servers.s1"] == "made-up-plain"
    _key(monkeypatch, "key-one")
    assert reg.get_server("s1").db_password == "made-up-plain"
    assert cc.is_encrypted(_raw(reg)["db_servers.s1"])
    assert reg.get_server("s1").db_password == "made-up-plain"


def test_an_unreadable_login_leaves_the_server_listed_and_is_never_used(reg, monkeypatch, caplog):
    from resource_explorer.batch_io import build_database_entity
    from resource_explorer.catalog_and_survey import _server_login
    from resource_explorer.web.routes import db_servers

    _server(reg, "s1")
    _server(reg, "s2")
    stored = _raw(reg)["db_servers.s1"]
    _key(monkeypatch, "key-two")
    _server(reg, "s3")
    with caplog.at_level(logging.DEBUG):
        assert {s.slug: s.credential_status for s in reg.list_servers()} == {"s1": "unreadable", "s2": "unreadable", "s3": "ok"}
        s = reg.get_server("s1")
    assert s.db_password == "" and stored not in caplog.text and "made-up" not in caplog.text
    with pytest.raises(ValueError, match="cannot be read"):
        build_database_entity(s, "sales")
    own = DatabaseEntity(slug="d", display_name="d", db_type="postgresql", host="db.example", port=5432, database_name="d",
                         server_slug="s1", db_user="own", db_password="made-up-new")
    assert _server_login(reg, own) == ("own", "made-up-new")

    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry", lambda *a, **k: reg)
    monkeypatch.setattr("resource_explorer.web.visibility.signed_in_user_id", lambda *a, **k: "ann")
    monkeypatch.setattr("resource_explorer.resource_rights.refusal", lambda *a, **k: "")
    tried = []
    monkeypatch.setattr("resource_explorer.surveyors.database.connection.server_connection", lambda *a, **k: tried.append(a))
    app = FastAPI()
    app.include_router(db_servers.router, prefix="/s")
    client = TestClient(app)
    paths = [r.path for r in db_servers.router.routes if "slug" in r.path and "test" in r.path]
    for path in ["/{slug}/run", "/{slug}/add-database?database_name=sales", *paths]:
        res = client.post("/s" + path.replace("{slug}", "s1"), json={})
        assert res.status_code == 409 and "removes its databases" in res.json()["detail"], (path, res.text)
    assert tried == []
    listed = {row["slug"]: row for row in client.get("/s/").json()}
    assert listed["s1"]["credential_status"] == client.get("/s/s1").json()["credential_status"] == "unreadable"
    assert "password" not in json.dumps(listed)


# ── the command ─────────────────────────────────────────────────────────────

def _mixed(reg, monkeypatch):
    """Each kind of row, then key-one set."""
    _key(monkeypatch, host="this-host")
    _database(reg, "d_host", "made-up-host")
    _server(reg, "s_host")
    _login(reg, "l_host", "d_host", "made-up-login")
    _key(monkeypatch, host="former-host")
    _database(reg, "d_former", "made-up-former")
    _key(monkeypatch, "key-gone")
    _database(reg, "d_lost", "made-up-lost")
    _key(monkeypatch, "key-one")
    _database(reg, "d_new", "made-up-new")
    _database(reg, "d_none", "")
    _database(reg, "d_plain", "x")
    _store(reg, "databases", "d_plain", "made-up-plain")
    _server(reg, "s_plain")
    _store(reg, "db_servers", "s_plain", "made-up-plain")


def test_a_mixed_table_is_moved_once_and_only_where_needed(reg, monkeypatch):
    _mixed(reg, monkeypatch)
    before = _raw(reg)
    plan = move_saved_logins(reg, dry_run=True)
    assert _raw(reg) == before
    done = move_saved_logins(reg)
    assert (plan.moved, plan.already, plan.unreadable) == (done.moved, done.already, done.unreadable)
    assert done.moved == [("database", "d_host"), ("database", "d_plain"), ("database server", "s_host"),
                          ("database server", "s_plain"), ("named login", "d_host / ann / l_host")]
    assert done.already == [("database", "d_new")]
    assert done.unreadable == [("database", "d_former"), ("database", "d_lost")]
    after = _raw(reg)
    assert {k for k in after if after[k] != before[k]} == {
        "databases.d_host", "databases.d_plain", "db_servers.s_host", "db_servers.s_plain", "database_logins.l_host"}
    assert reg.get_database("d_host").db_password == "made-up-host"
    assert reg.get_server("s_host").db_password == "made-up-server"
    assert cc.decrypt_db_password(after["database_logins.l_host"]) == "made-up-login"

    again = move_saved_logins(reg)
    assert again.moved == [] and _raw(reg) == after

    assert move_saved_logins(reg, former_hosts=("former-host",)).moved == [("database", "d_former")]
    assert reg.get_database("d_former").db_password == "made-up-former"


def test_it_refuses_without_a_key(reg, monkeypatch):
    _mixed(reg, monkeypatch)
    before = _raw(reg)
    _key(monkeypatch)
    for dry_run in (True, False):
        with pytest.raises(RekeyRefused, match="No encryption key is set"):
            move_saved_logins(reg, dry_run=dry_run)
    assert _raw(reg) == before


def test_an_interrupted_run_changes_nothing(reg, monkeypatch):
    _mixed(reg, monkeypatch)
    before, seen, real = _raw(reg), [], cc.encrypt_db_password

    def stops_at_the_fourth(plain):
        seen.append(1)
        if len(seen) == 4:
            raise KeyboardInterrupt
        return real(plain)

    monkeypatch.setattr(credential_rekey, "encrypt_db_password", stops_at_the_fourth)
    with pytest.raises(KeyboardInterrupt):
        move_saved_logins(reg)
    assert _raw(reg) == before


def test_the_command_prints_names_and_counts_and_no_value(reg, monkeypatch, caplog):
    from resource_explorer.cli.main import app

    _mixed(reg, monkeypatch)
    stored = [v for v in _raw(reg).values() if v]
    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry", lambda *a, **k: reg)
    run = CliRunner().invoke
    with caplog.at_level(logging.DEBUG):
        dry = run(app, ["repair", "move-saved-logins", "--dry-run"])
        asked = run(app, ["repair", "move-saved-logins"], input="n\n")
        done = run(app, ["repair", "move-saved-logins", "--yes"])
        _key(monkeypatch)
        refused = run(app, ["repair", "move-saved-logins", "--yes"])
    assert "would move: 2 databases, 2 database servers, 1 named login" in dry.output
    assert asked.exit_code == 1 and "only way back" in " ".join(asked.output.split())
    assert "moved: 2 databases, 2 database servers, 1 named login" in done.output
    assert "could not be moved: database d_lost" in done.output and "copy of the" in done.output
    said_why = " ".join(done.output.split())
    assert "--former-host" in said_why and "have to be entered again" in said_why and "also removes its databases" not in done.output
    assert (dry.exit_code, done.exit_code) == (3, 3), "one was left, so a script stops"
    assert refused.exit_code == 1 and "No encryption key is set" in refused.output
    said = dry.output + asked.output + done.output + refused.output + caplog.text
    assert not [s for s in SECRETS + stored if s in said]


# ── the inventory script ────────────────────────────────────────────────────

def test_the_exit_code_is_0_when_nothing_was_left(reg, monkeypatch):
    from resource_explorer.cli.main import app

    _key(monkeypatch)
    _server(reg, "s1")
    _key(monkeypatch, "key-one")
    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry", lambda *a, **k: reg)
    for args in (["--dry-run"], ["--yes"], ["--yes"]):
        assert CliRunner().invoke(app, ["repair", "move-saved-logins", *args]).exit_code == 0


def test_the_command_says_not_to_remove_a_server_over_its_login(reg, monkeypatch):
    from resource_explorer.cli.main import app

    _key(monkeypatch, "key-gone")
    _server(reg, "s_lost")
    _key(monkeypatch, "key-one")
    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry", lambda *a, **k: reg)
    out = " ".join(CliRunner().invoke(app, ["repair", "move-saved-logins", "--dry-run"]).output.split())
    assert "could not be moved: database server s_lost" in out
    assert "Removing a server entry also removes its databases" in out


def test_the_inventory_leaves_logins_out_and_says_which_to_enter_again(reg, monkeypatch):
    from resource_explorer.inventory_export import export_inventory, notes, verify

    _mixed(reg, monkeypatch)
    stored = [v for v in _raw(reg).values() if v]
    payload = export_inventory(reg)
    text = json.dumps(payload)
    assert not [s for s in SECRETS + stored if s in text] and "db_password" not in text
    assert {(e["entity_type"], e["slug"]) for e in payload["logins_left_out"]} == {
        ("database", s) for s in ("d_former", "d_host", "d_lost", "d_new", "d_plain")} | {("server", "s_host"), ("server", "s_plain")}
    assert "server s_host" in notes(payload)[0] and "d_none" not in notes(payload)[0]
    assert verify(payload) == []


# -- what the start of the web and worker processes says -------------------------------------------------------------

def _said_at_start(reg, monkeypatch, caplog):
    monkeypatch.setattr(registry_module, "ProjectRegistry", lambda *a, **k: reg)
    caplog.clear()
    with caplog.at_level(logging.INFO):
        credential_rekey.log_at_startup(logging.getLogger("t"))
    assert not any(s in caplog.text for s in SECRETS)
    return [r.getMessage() for r in caplog.records if r.name == "t"]


def test_the_start_says_when_no_key_is_set(reg, monkeypatch, caplog):
    _key(monkeypatch)
    assert _said_at_start(reg, monkeypatch, caplog) == [credential_rekey.NO_KEY_AT_START]


def test_the_start_names_the_command_until_every_login_is_moved(reg, monkeypatch, caplog):
    _key(monkeypatch)
    _server(reg, "one")
    _key(monkeypatch, "key-one")
    [said] = _said_at_start(reg, monkeypatch, caplog)
    assert said.startswith("1 saved login(s) not yet under") and "repair move-saved-logins" in said
    move_saved_logins(reg)
    assert _said_at_start(reg, monkeypatch, caplog) == []


def test_the_start_counts_logins_no_key_reads_and_never_stops(reg, monkeypatch, caplog):
    _key(monkeypatch, "key-lost")
    _server(reg, "one")
    _key(monkeypatch, "key-one")
    [said] = _said_at_start(reg, monkeypatch, caplog)
    assert said.startswith("1 saved login(s) can't be read")
    monkeypatch.setattr(credential_rekey, "move_saved_logins", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("made-up-new")))
    [said] = _said_at_start(reg, monkeypatch, caplog)
    assert said.startswith("could not check") and said.endswith("RuntimeError")


def test_the_web_and_the_worker_say_it():
    import inspect

    from resource_explorer import worker
    from resource_explorer.web import app as web_app

    assert "log_saved_login_key_at_startup" in inspect.getsource(web_app._lifespan)
    assert "log_saved_login_key_at_startup" in inspect.getsource(worker.run_worker)


def test_the_guide_copies_and_puts_back_the_tables_the_command_changes():
    from pathlib import Path

    guide = (Path(__file__).resolve().parents[1] / "docs" / "configuration-guide.md").read_text(encoding="utf-8")
    for _kind, table, key, _names in credential_rekey._TABLES:
        assert f"CREATE TABLE saved_logins_copy.{table} AS SELECT {key}, db_user, db_password FROM resource_explorer.{table};" in guide
        assert f"UPDATE resource_explorer.{table} t SET" in guide and f"FROM saved_logins_copy.{table} c WHERE t.{key} = c.{key};" in guide
