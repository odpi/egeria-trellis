"""A secrets file that exists and can't be read is never written over: each caller that stores a login says so, and the
file's bytes do not change. Every key and password here is made up; nothing contacts a server."""
from __future__ import annotations

import logging
import os
import traceback

import pytest
import yaml
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from resource_explorer import omsecrets_reproject, omsecrets_store
from resource_explorer.registry import DatabaseEntity, ProjectRegistry

IN_FILE = "held-in-the-file-1a2b"
TYPED = "typed-just-now-9f3c"
KEY_ID = "AKIAMADEUPKEYID0W7QX"
SAYS = "the secrets file exists and can't be read"

BROKEN = {
    "damaged yaml": f"secretsCollections:\n  a: {{clearPassword: {IN_FILE}\n  : :".encode(),
    "not text": b"\xff\xfe\x00" + IN_FILE.encode(),
    "a list": f"- {IN_FILE}\n".encode(),
    "a plain word": IN_FILE.encode(),
    "collections is a list": f"secretsCollections:\n  - {IN_FILE}\n".encode(),
}


@pytest.fixture(params=[*BROKEN, "no read permission"])
def broken(request, tmp_path, monkeypatch, caplog):
    """The path of a file that can't be read. On the way out: its bytes are unchanged and the log has none of its text."""
    path = tmp_path / "re.omsecrets"
    before = BROKEN.get(request.param) or yaml.safe_dump(
        {"secretsCollections": {"a": {"secrets": {"clearPassword": IN_FILE}}}}).encode()
    path.write_bytes(before)
    if request.param == "no read permission":
        if os.geteuid() == 0:
            pytest.skip("root reads every file")
        path.chmod(0o200)
    monkeypatch.setattr(omsecrets_store, "local_path", lambda: str(path))
    caplog.set_level(logging.DEBUG)
    yield path
    path.chmod(0o600)
    assert path.read_bytes() == before and [p.name for p in tmp_path.glob("*.tmp")] == []
    assert IN_FILE not in caplog.text and TYPED not in caplog.text


@pytest.fixture
def reg(tmp_path, monkeypatch):
    from resource_explorer.surveyors.database.connection import PostgreSQLConnection

    r = ProjectRegistry(db_path=str(tmp_path / "t.db"))
    r.register_database(DatabaseEntity(slug="mydb", display_name="My DB", db_type="postgresql", host="db.example.invalid",
                                       port=5999, database_name="appdb", db_user="old_user", db_password="old-made-up"))
    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **k: setattr(self, "__dict__", r.__dict__) or None)
    monkeypatch.setattr(PostgreSQLConnection, "connect", lambda self: None)
    return r


@pytest.fixture
def client(reg):
    from resource_explorer.web.app import app
    from tests.test_run_rights import as_user

    return TestClient(app, headers=as_user("cora", "curator"))


def _quiet(*texts) -> None:
    for text in texts:
        assert IN_FILE not in text and TYPED not in text


def _activity(reg) -> str:
    return str(reg.list_activity(limit=200))


# ── the store ───────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_write_is_refused_and_a_reader_gets_an_empty_store(broken):
    with pytest.raises(omsecrets_store.SecretsFileUnreadable, match=SAYS) as said:
        omsecrets_store.write_credential("x::y", "u", TYPED)
    _quiet("".join(traceback.format_exception(said.value)))
    assert omsecrets_store.collection_names() == set()


def test_a_damaged_file_is_said_with_its_line(tmp_path):
    path = tmp_path / "f"
    path.write_bytes(BROKEN["damaged yaml"])
    with pytest.raises(omsecrets_store.SecretsFileUnreadable, match=r"ParserError at line \d+\)$"):
        omsecrets_store.read(str(path))


@pytest.mark.parametrize("content", [None, "", "---\n", "other: 1\n", "secretsCollections:\n"])
def test_no_file_an_empty_one_and_one_without_collections_are_written(tmp_path, content):
    path = tmp_path / "f"
    if content is not None:
        path.write_text(content)
    assert omsecrets_store.write_credential("x::y", "u", TYPED, path=str(path)) is True
    assert yaml.safe_load(path.read_text())["secretsCollections"]["x::y"]["secrets"] == {"userId": "u", "clearPassword": TYPED}


def test_a_write_leaves_every_other_entry_as_it_was(tmp_path):
    path, others = tmp_path / "f", {"a::S3 reader": {"secrets": {"userId": "k", "clearPassword": IN_FILE, "sessionToken": "t"}},
                                    "by hand": {"displayName": "d", "extra": [1, 2]}}
    path.write_text(yaml.safe_dump({"top": "kept", "secretsCollections": others}))
    omsecrets_store.write_credential("x::y", "u", TYPED, path=str(path))
    after = yaml.safe_load(path.read_text())
    assert after["top"] == "kept" and after["secretsCollections"].pop("x::y") and after["secretsCollections"] == others


def test_no_path_configured_is_not_a_refusal():
    assert omsecrets_store.write_credential("x::y", "u", TYPED, path="") is False


# ── databases: the registry keeps the login, and the answer says what is left to do ─────────────────────────────────────

def test_changing_a_databases_login_stores_it_and_says_the_file_was_not_updated(broken, client, reg):
    r = client.patch("/api/databases/mydb/credentials", json={"db_user": "new_user", "db_password": TYPED})
    assert r.status_code == 200, r.text
    note = r.json()["secrets_file_note"]
    assert SAYS in note and note.endswith("run: resource-explorer database reproject-secrets mydb")
    assert reg.get_database("mydb").db_password == TYPED
    _quiet(r.text, _activity(reg))


def test_registering_a_database_stores_it_and_says_the_file_was_not_updated(broken, client, reg):
    r = client.post("/api/databases/register", json={
        "slug": "newdb", "display_name": "New", "db_type": "postgresql", "host": "db.example.invalid", "port": 5999,
        "database_name": "n", "db_user": "u", "db_password": TYPED})
    assert r.status_code == 200, r.text
    assert SAYS in r.json()["secrets_file_note"] and "reproject-secrets newdb" in r.json()["secrets_file_note"]
    assert reg.get_database("newdb").db_password == TYPED
    _quiet(r.text, _activity(reg))


def test_the_shell_command_stores_it_says_so_and_succeeds(broken, reg):
    from resource_explorer.cli.main import app

    res = CliRunner().invoke(app, ["database", "update-credentials", "mydb", "--user", "new_user"], input=TYPED + "\n")
    said = " ".join(res.output.split())
    assert res.exit_code == 0 and SAYS in said and "reproject-secrets mydb" in said
    assert reg.get_database("mydb").db_password == TYPED
    _quiet(res.output)


def test_the_rebuild_refuses_and_then_finishes_once_the_file_is_repaired(broken, client, reg):
    client.patch("/api/databases/mydb/credentials", json={"db_user": "new_user", "db_password": TYPED})
    out = omsecrets_reproject.reproject(reg, ["mydb"])
    assert [o.status for o in out] == [omsecrets_reproject.ERROR] and SAYS in out[0].message
    _quiet(out[0].message, _activity(reg))
    fixed = broken.parent / "fixed.omsecrets"          # an old login for the same database, as a repaired file would hold
    omsecrets_store.write_credential("mydb::PostgreSQL Secret", "old_user", "old-made-up", path=str(fixed))
    assert omsecrets_reproject.reproject(reg, ["mydb"], path=str(fixed))[0].status == omsecrets_reproject.WRITTEN
    held = omsecrets_store.read(str(fixed))["secretsCollections"]["mydb::PostgreSQL Secret"]["secrets"]
    assert held == {"userId": "new_user", "clearPassword": TYPED}


@pytest.mark.parametrize("configured", [True, False])
def test_nothing_is_said_when_the_file_was_updated_or_none_is_configured(client, tmp_path, monkeypatch, configured):
    monkeypatch.setattr(omsecrets_store, "local_path", lambda: str(tmp_path / "ok.omsecrets") if configured else "")
    r = client.patch("/api/databases/mydb/credentials", json={"db_user": "new_user", "db_password": TYPED})
    assert r.status_code == 200 and r.json()["secrets_file_note"] == ""


# ── keys that live only in the file: refused before any row ─────────────────────────────────────────────────────────────

def test_an_s3_file_system_is_not_registered(broken, client, reg, monkeypatch):
    monkeypatch.setattr("resource_explorer.web.routes.filesystems._require_registration_right", lambda registry: None)
    r = client.post("/api/filesystems/", json={
        "slug": "dl", "display_name": "DL", "protocol": "s3", "bucket": "datalake", "region": "us-east-1",
        "credential_kind": "secret_ref", "access_key_id": KEY_ID, "secret_access_key": TYPED})
    assert r.status_code == 400 and SAYS in r.json()["detail"], r.text
    assert reg.list_filesystems() == []
    assert KEY_ID not in r.text
    _quiet(r.text, _activity(reg))


def test_an_s3_read_says_the_file_is_the_problem_not_the_key(broken):
    from resource_explorer.reach_mechanisms import ReachError, s3

    with pytest.raises(ReachError, match=SAYS) as said:
        s3._read_key("dl::S3 reader")
    assert "holds no S3 key" not in str(said.value)
    _quiet(str(said.value))


def test_a_portal_with_a_key_is_not_registered(broken, reg):
    from resource_explorer.open_data import service
    from resource_explorer.open_data.store import OpenDataStore

    store = OpenDataStore(reg)
    with pytest.raises(service.OpenDataError, match=SAYS) as said:
        service.register_portal(store, display_name="K", api_kind="CKAN", base_url="https://k.example.invalid", api_key=TYPED)
    assert store.portal_by_url("https://k.example.invalid") is None
    _quiet(str(said.value), _activity(reg))
