"""Type an S3 file system's key in again: tried against the registered address first, stored only if it works, then every
file system that uses it follows. Every key here is made up. Against `moto`, or a stand-in for the store's answer."""
from __future__ import annotations

import logging

import pytest
import yaml

from resource_explorer import omsecrets_store, stored_key
from resource_explorer.reach_mechanisms import s3 as s3m
from resource_explorer.registry import FileSystemEntity
from tests.test_s3_reach_routes import (  # noqa: F401 -- fixtures
    BUCKET, KEY_ID, SECRET, _client, _headers, _keyed_form, _row_text, _zone_access_open, aws, no_store, reg, store)

pytestmark = pytest.mark.usefixtures("signed_in_caller", "_zone_access_open")

NEW_ID, NEW_SECRET, NEW_TOKEN = "AKIATYPEDAGAIN00Z9YZ", "typed-again-never-shown-13579", "typed-token-never-shown-24680"
TYPED = {"access_key_id": NEW_ID, "secret_access_key": NEW_SECRET, "session_token": NEW_TOKEN}
REF = "dl_minio::S3 reader"
URL = "/api/filesystems/{}/stored-key"


@pytest.fixture
def lake(aws, reg, store, caplog):  # noqa: F811
    """A registered S3 file system with a stored key and another login beside it; no typed value may be logged."""
    caplog.set_level(logging.DEBUG, logger="resource_explorer")
    omsecrets_store.write_credential("other::PostgreSQL Secret", "other_user", "other-made-up")
    assert _client().post("/api/filesystems/", json=_keyed_form(slug="dl_minio", session_token="old-token"), headers=_headers()).status_code == 200
    yield reg
    for value in (NEW_ID, NEW_SECRET, NEW_TOKEN):
        assert value not in caplog.text


def _put(slug="dl_minio", **kw):
    r = _client().put(URL.format(slug), json={**TYPED, **kw}, headers=_headers())
    for value in (NEW_ID, NEW_SECRET, NEW_TOKEN):
        assert value not in r.text
    return r


def _held(path) -> dict:
    with open(path) as f:
        return yaml.safe_load(f)["secretsCollections"]


def _drop_key(path) -> None:
    held = _held(path)
    held.pop(REF)
    omsecrets_store._save(path, {"secretsCollections": held})


def _rows(reg) -> list[str]:  # noqa: F811
    with reg._conn() as conn:
        return [" ".join(str(v) for v in dict(r).values()) for r in conn.execute("SELECT * FROM activity_log ORDER BY ts").fetchall()]


def _state(reg, path) -> tuple:  # noqa: F811
    with open(path, "rb") as f:
        return f.read(), _row_text(reg, "dl_minio"), _rows(reg), len(reg.list_reachability_history("dl_minio"))


@pytest.fixture
def answers(monkeypatch):
    """What the store answers to the one list call, and the settings and key each client was built with."""
    built = []

    class Client:
        error = None

        def list_objects_v2(self, **kw):
            built[-1]["call"] = kw
            if self.error:
                raise self.error
            return {"Contents": []}

    def build(self):
        built.append({"settings": self.settings, "key": self._key})
        if self._key:
            self._secret = self._key[1]
        return Client()

    monkeypatch.setattr(s3m.S3Mechanism, "_build_client", build)
    return Client, built


def test_a_missing_key_is_put_back_and_the_file_system_can_be_reached(lake, store):  # noqa: F811
    _drop_key(store)
    gone = _client().post("/api/filesystems/dl_minio/reach", headers=_headers()).json()
    assert 'use "Type the key again"' in gone["sentence"]
    before = len(_rows(lake))
    r = _put()
    assert r.status_code == 200, r.text
    assert r.json()["words"] == "The key is stored and the bucket can be reached." and r.json()["not_updated"] == []
    assert r.json()["reach"]["sentence"].startswith("reachable by Resource Explorer over S3") and "…Z9YZ" in r.json()["reach"]["sentence"]
    assert _held(store)[REF]["secrets"] == {"userId": NEW_ID, "clearPassword": NEW_SECRET, "sessionToken": NEW_TOKEN}
    assert _held(store)["other::PostgreSQL Secret"]["secrets"] == {"userId": "other_user", "clearPassword": "other-made-up"}
    assert lake.get_filesystem("dl_minio").access_key_id == "…Z9YZ"
    assert "remote_reachable" == lake.get_latest_reachability("dl_minio")["outcome"]
    rows = _rows(lake)
    assert len(rows) == before + 1
    new = next(x for x in rows if "credential_change" in x)
    assert "s3-tester" in new and "…W7QX → …Z9YZ" in new
    for value in (NEW_ID, NEW_SECRET, NEW_TOKEN, KEY_ID, SECRET):
        assert value not in " ".join(rows) + _row_text(lake, "dl_minio")


def test_the_old_session_token_does_not_survive(lake, store):  # noqa: F811
    assert _held(store)[REF]["secrets"]["sessionToken"] == "old-token"
    assert _put(session_token="").status_code == 200
    assert _held(store)[REF]["secrets"] == {"userId": NEW_ID, "clearPassword": NEW_SECRET}


@pytest.mark.parametrize("error", ["code", "down", "quotes the key"])
def test_a_key_that_does_not_work_changes_nothing(lake, store, answers, error):  # noqa: F811
    from botocore.exceptions import ClientError, EndpointConnectionError

    client, _ = answers
    client.error = {"code": ClientError({"Error": {"Code": "SignatureDoesNotMatch"}}, "ListObjectsV2"),
                    "down": EndpointConnectionError(endpoint_url="https://s3.example.invalid"),
                    "quotes the key": RuntimeError(f"bad header {NEW_ID} {NEW_SECRET} {NEW_TOKEN}")}[error]
    before = _state(lake, store)
    r = _put()
    assert r.status_code == 400 and r.json()["detail"].startswith("The key was not stored: ")
    assert _state(lake, store) == before


def test_the_key_goes_only_where_the_file_system_already_points(lake, answers):
    _, built = answers
    r = _put(endpoint_url="https://elsewhere.example.invalid", bucket="elsewhere", root_prefix="x", credential_kind="none",
             credential_ref="other::PostgreSQL Secret")
    assert r.status_code == 200
    assert len(built) == 1 and built[0]["key"] == (NEW_ID, NEW_SECRET, NEW_TOKEN)
    assert (built[0]["settings"].endpoint_url, built[0]["settings"].bucket) == ("", BUCKET)
    assert built[0]["call"] == {"Bucket": BUCKET, "Prefix": "demo/", "MaxKeys": 1}


def test_without_the_right_no_client_is_built(lake, store, answers, monkeypatch):  # noqa: F811
    from resource_explorer.workflows import curate as wc

    asked = []

    def no(registry, kind, slug, write, **_):
        asked.append((kind, slug, write))
        return wc.AccessDecision(allowed=False, reason="you may not change this file system")

    monkeypatch.setattr(wc, "resource_access", no)
    before = _state(lake, store)
    r = _put()
    assert (r.status_code, r.json()["detail"]) == (403, "you may not change this file system")
    assert asked == [("filesystem", "dl_minio", "decision")] and answers[1] == [] and _state(lake, store) == before
    offer = _client().get(URL.format("dl_minio"), headers=_headers()).json()
    assert offer == {"can_press": False, "refusal": "you may not change this file system", "owner": None}


@pytest.mark.parametrize("kw, why", [
    ({"protocol": "local"}, "Only an S3 file system"),
    ({"protocol": "s3", "bucket": BUCKET, "credential_kind": "none"}, "read as a public bucket"),
    ({"protocol": "s3", "bucket": BUCKET, "credential_kind": "profile", "credential_ref": "lab"}, "read as a host profile lab"),
])
def test_a_file_system_with_no_stored_key_is_refused_with_its_reason(reg, store, answers, kw, why):  # noqa: F811
    reg.register_filesystem(FileSystemEntity(slug="x", display_name="X", local_mount_point="/x", **kw))
    r = _put("x")
    assert r.status_code == 400 and why in r.json()["detail"]
    assert answers[1] == []
    view = _client().get("/api/filesystems/x/folder-survey", headers=_headers()).json()
    assert "uses_stored_key" not in view


@pytest.mark.parametrize("kw, why", [
    ({"access_key_id": " "}, "Give both"), ({"secret_access_key": ""}, "Give both"),
    ({"secret_access_key": "two\nlines"}, "line breaks"), ({"session_token": "two\nlines"}, "line breaks"),
    ({"access_key_id": "with space"}, "spaces"),
])
def test_a_key_that_is_not_one_is_refused_before_any_client(lake, store, answers, kw, why):  # noqa: F811
    before = _state(lake, store)
    r = _put(**kw)
    assert r.status_code == 400 and why in r.json()["detail"]
    assert answers[1] == [] and _state(lake, store) == before


def test_with_no_secrets_store_it_is_refused_and_the_page_is_told(lake, answers, monkeypatch):
    monkeypatch.setattr(omsecrets_store, "local_path", lambda: "")
    r = _put()
    assert r.status_code == 400 and r.json()["detail"] == stored_key.NO_STORE and answers[1] == []
    assert _client().get(URL.format("dl_minio"), headers=_headers()).json()["refusal"] == stored_key.NO_STORE


def test_a_secrets_file_that_cannot_be_read_is_left_as_it_is(lake, store):  # noqa: F811
    with open(store, "wb") as f:
        f.write(b"secretsCollections:\n  a: {clearPassword: in-the-file\n  : :")
    before = _state(lake, store)
    r = _put()
    assert r.status_code == 400 and "exists and can't be read" in r.json()["detail"] and "in-the-file" not in r.text
    assert _state(lake, store) == before


def test_a_secrets_file_that_cannot_be_written_is_said(lake, store, monkeypatch):  # noqa: F811
    def no(*_):
        raise PermissionError("no")

    monkeypatch.setattr(omsecrets_store, "_save", no)
    before = _state(lake, store)
    r = _put()
    assert r.status_code == 500 and r.json()["detail"] == "The key was not stored: the secrets file can't be written (PermissionError)"
    assert _state(lake, store) == before


@pytest.mark.parametrize("name, what", [("set_filesystem_key_tail", "last four"), ("record_reachability_check", "Check again"),
                                        ("write_activity", "activity log")])
def test_a_step_that_fails_after_the_key_is_stored_is_said_and_the_others_run(lake, store, monkeypatch, name, what):  # noqa: F811
    def no(*_, **__):
        raise RuntimeError("the registry is busy")

    monkeypatch.setattr(type(lake), name, no)
    r = _put()
    assert r.status_code == 200 and r.json()["words"].startswith("The key is stored. Not updated: ")
    assert len(r.json()["not_updated"]) == 1 and what in r.json()["not_updated"][0]
    assert _held(store)[REF]["secrets"]["userId"] == NEW_ID
    if name != "set_filesystem_key_tail":
        assert lake.get_filesystem("dl_minio").access_key_id == "…Z9YZ"


@pytest.fixture
def part(lake):
    parent = lake.get_filesystem("dl_minio")
    lake.register_filesystem(FileSystemEntity(
        slug="dl_part", display_name="Part", local_mount_point="s3://datalake/demo/t", protocol="s3", bucket=BUCKET,
        region="us-east-1", root_prefix="demo/t/", path_style=True, credential_kind="secret_ref",
        credential_ref=parent.credential_ref, access_key_id=parent.access_key_id))
    lake.set_resource_parent("filesystem", "dl_part", parent_kind="filesystem", parent_slug="dl_minio", parent_locator="t")
    return lake


def test_a_folder_made_from_it_names_the_file_system_the_key_belongs_to_and_follows_it(part, store):  # noqa: F811
    before = _state(part, store)
    r = _put("dl_part")
    assert r.status_code == 400 and r.json()["detail"] == "This file system uses the key of DL MinIO. Type the key in there."
    assert _state(part, store) == before
    offer = _client().get(URL.format("dl_part"), headers=_headers()).json()
    assert offer["can_press"] is False and offer["owner"] == {"slug": "dl_minio", "name": "DL MinIO"}
    _drop_key(store)
    assert _put().status_code == 200
    fs = part.get_filesystem("dl_part")
    assert fs.access_key_id == "…Z9YZ" and s3m.S3Mechanism.for_filesystem(fs).check_reach()["reachable"] is True


def test_a_folder_whose_file_system_was_removed_says_so(part, store):  # noqa: F811
    part.remove_filesystem("dl_minio")
    r = _put("dl_part")
    assert r.status_code == 400 and r.json()["detail"] == stored_key.OWNER_REMOVED
    assert _client().get(URL.format("dl_part"), headers=_headers()).json()["owner"] is None
    # A local file system registered later under the old name is not the key's.
    part.register_filesystem(FileSystemEntity(slug="dl_minio", display_name="Local", local_mount_point="/x"))
    assert _put("dl_part").json()["detail"] == stored_key.OWNER_REMOVED


@pytest.mark.parametrize("kw", [{"endpoint_url": "https://s3.example.invalid"}, {"bucket": "another"}])
def test_the_key_belongs_to_the_file_system_at_the_same_address_and_bucket(part, kw):
    parent = part.get_filesystem("dl_minio")
    part.remove_filesystem("dl_minio")
    part.register_filesystem(FileSystemEntity(**{
        "slug": "dl_minio", "display_name": "Same name", "local_mount_point": "s3://x", "protocol": "s3", "bucket": BUCKET,
        "credential_kind": "secret_ref", "credential_ref": parent.credential_ref, **kw}))
    assert _client().get(URL.format("dl_part"), headers=_headers()).json() == {
        "can_press": False, "refusal": stored_key.OWNER_REMOVED, "owner": None}


def test_the_card_is_told_only_for_a_stored_key_and_an_unknown_name_is_404(lake):
    assert _client().get("/api/filesystems/dl_minio/folder-survey", headers=_headers()).json()["uses_stored_key"] is True
    assert _client().get(URL.format("dl_minio"), headers=_headers()).json() == {"can_press": True, "refusal": "", "owner": None}
    assert _put("nothing").status_code == 404
    assert _client().get(URL.format("nothing"), headers=_headers()).status_code == 404


def test_only_the_last_four_characters_can_be_set(lake):
    with pytest.raises(ValueError):
        lake.set_filesystem_key_tail(REF, NEW_ID)
