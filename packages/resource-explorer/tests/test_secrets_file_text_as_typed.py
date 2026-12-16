"""Every value under a collection's `secrets` is text, exactly as it was typed, when read and after a write; everything
else in the file keeps its value and type. Every value here is made up; nothing contacts a server."""
from __future__ import annotations

import random

import pytest
import yaml

from resource_explorer import omsecrets_reproject, omsecrets_store
from resource_explorer.registry import DatabaseEntity, ProjectRegistry

TYPED = ["0123", "0o17", "0x1F", "1.10", "1_000", "12:30", "1:02:03.50", "2026-01-02", "2026-01-02 03:04:05", "2026-13-45", "yes",
         "No", "on", "true", "False", "=", "<<", "+5", "-0", "1e3", "1.5e+3", ".inf", ".NaN", "007", "plain", "é"]
FILE = """\
secretsCollections:
  by hand:
    displayName: By hand
    refreshTimeInterval: 60
    active: true
    since: 2026-01-02
    unknown: [1, two, 3.5]
    secrets:
{secrets}
  another:
    note: kept
other: 7
"""


def _file(tmp_path, secrets: str):
    path = tmp_path / "re.omsecrets"
    path.write_text(FILE.format(secrets="\n".join("      " + line for line in secrets.splitlines())))
    return str(path)


def _by_store(path, reg):
    omsecrets_store.write_credential("new::S3 reader", "u", "made-up", path=path)


def _by_rebuild(path, reg):
    assert omsecrets_reproject.reproject(reg, ["mydb"], path=path)[0].status == omsecrets_reproject.WRITTEN


@pytest.fixture
def reg(tmp_path):
    r = ProjectRegistry(db_path=str(tmp_path / "t.db"))
    r.register_database(DatabaseEntity(slug="mydb", display_name="My DB", db_type="postgresql", host="db.example.invalid",
                                       port=5999, database_name="appdb", db_user="u", db_password="0123"))
    return r


def _secrets(path, name="by hand"):
    return omsecrets_store.read(path)["secretsCollections"][name]["secrets"]


@pytest.mark.parametrize("write", [_by_store, _by_rebuild])
@pytest.mark.parametrize("quote", ["", "'", '"'])
def test_what_was_typed_is_read_and_written_back(tmp_path, reg, write, quote):
    path = _file(tmp_path, "\n".join(f"n{i}: {quote}{v}{quote}" for i, v in enumerate(TYPED)))
    want = {f"n{i}": v for i, v in enumerate(TYPED)}
    assert _secrets(path) == want
    write(path, reg)
    assert _secrets(path) == want
    with open(path) as f:                       # any reader that follows YAML's own rules gets the same text
        data = yaml.safe_load(f)
    assert data["secretsCollections"]["by hand"].pop("secrets") == want
    before = yaml.safe_load(FILE.format(secrets="      a: b"))
    before["secretsCollections"]["by hand"].pop("secrets")
    assert data["secretsCollections"]["by hand"] == before["secretsCollections"]["by hand"]
    assert type(data["secretsCollections"]["by hand"]["refreshTimeInterval"]) is int
    assert data["secretsCollections"]["another"] == {"note": "kept"} and data["other"] == 7


@pytest.mark.parametrize("write", [_by_store, _by_rebuild])
@pytest.mark.parametrize("typed, want", [("null", None), ("Null", None), ("NULL", None), ("~", None), ("", None), ("''", ""),
                                         ("'null'", "null"), ('"Null"', "Null"), ("'NULL'", "NULL"), ("'~'", "~"), ('"~"', "~")])
def test_no_value_stays_no_value_and_the_quoted_word_stays_the_word(tmp_path, reg, write, typed, want):
    path = _file(tmp_path, f"userId: {typed}\nclearPassword: 0123")
    assert _secrets(path) == {"userId": want, "clearPassword": "0123"}
    write(path, reg)
    assert _secrets(path) == {"userId": want, "clearPassword": "0123"}
    with open(path) as f:
        assert yaml.safe_load(f)["secretsCollections"]["by hand"]["secrets"]["userId"] == want


@pytest.mark.parametrize("write", [_by_store, _by_rebuild])
@pytest.mark.parametrize("typed", ["", " null", " ~"])
def test_a_collection_with_no_secrets_still_has_none(tmp_path, reg, write, typed, monkeypatch):
    """Also when it is the very entry a reader or the rebuild looks at: it has no login, and nothing fails."""
    from resource_explorer.open_data import service
    from resource_explorer.reach_mechanisms import ReachError, s3

    path = str(tmp_path / "f")
    with open(path, "w") as f:
        f.write(f"secretsCollections:\n  e:\n    tokenAPI: {{httpRequestType: GET}}\n    secrets:{typed}\n"
                f"  mydb::PostgreSQL Secret:\n    secrets:{typed}\n")
    monkeypatch.setattr(omsecrets_store, "local_path", lambda: path)
    want = {"tokenAPI": {"httpRequestType": "GET"}, "secrets": None}
    assert omsecrets_store.read(path)["secretsCollections"]["e"] == want
    write(path, reg)
    with open(path) as f:
        assert yaml.safe_load(f)["secretsCollections"]["e"] == want
    with pytest.raises(ReachError, match="holds no S3 key"):
        s3._read_key("e")
    assert service.read_api_key("e") == ""


def test_a_login_with_no_value_is_not_used(tmp_path, monkeypatch):
    from resource_explorer.open_data import service
    from resource_explorer.reach_mechanisms import ReachError, s3

    path = _file(tmp_path, "userId: a-key\nclearPassword: ~")
    monkeypatch.setattr(omsecrets_store, "local_path", lambda: path)
    with pytest.raises(ReachError, match="holds no S3 key"):
        s3._read_key("by hand")
    assert service.read_api_key("by hand") == ""


def test_names_are_text_too(tmp_path, reg):
    path = tmp_path / "f"
    path.write_text("secretsCollections:\n  0123:\n    secrets: {yes: a, null: b, 1.10: {deeper: 0123, list: [no, 1_0]}}\n")
    want = {"0123": {"secrets": {"yes": "a", "null": "b", "1.10": {"deeper": "0123", "list": ["no", "1_0"]}}}}
    assert omsecrets_store.read(str(path))["secretsCollections"] == want
    _by_store(str(path), reg)
    after = omsecrets_store.read(str(path))["secretsCollections"]
    after.pop("new::S3 reader")
    assert after == want and omsecrets_store.has_collection("0123", path=str(path))


def test_saving_twice_gives_the_same_file_as_saving_once(tmp_path, reg):
    path = _file(tmp_path, "\n".join(f"n{i}: {v}" for i, v in enumerate(TYPED)))
    _by_store(path, reg)
    with open(path, "rb") as f:
        once = f.read()
    _by_store(path, reg)
    with open(path, "rb") as f:
        assert f.read() == once


def test_a_shared_value_is_text_only_where_it_is_a_secret(tmp_path, reg):
    path = tmp_path / "f"
    path.write_text("""\
base: &base
  refreshTimeInterval: &n 060
  secrets: &s {clearPassword: 0123}
secretsCollections:
  a: {<<: *base, displayName: A}
  b: {refreshTimeInterval: *n, secrets: {<<: *s, userId: *n}}
""")
    for _ in range(2):
        got = omsecrets_store.read(str(path))
        got["secretsCollections"].pop("new::S3 reader", None)
        assert got["secretsCollections"] == {
            "a": {"refreshTimeInterval": 48, "secrets": {"clearPassword": "0123"}, "displayName": "A"},
            "b": {"refreshTimeInterval": 48, "secrets": {"clearPassword": "0123", "userId": "060"}}}
        _by_store(str(path), reg)


def test_a_file_that_refers_to_itself_or_repeats_itself_is_read_or_refused(tmp_path):
    path = tmp_path / "f"
    path.write_text("secretsCollections:\n  a:\n    secrets: &x {userId: 0123, again: *x}\n")
    got = omsecrets_store.read(str(path))["secretsCollections"]["a"]["secrets"]
    assert got["userId"] == "0123" and got["again"] is got
    lines = ["l0: &l0 [0123, 0123]"] + [f"l{i}: &l{i} [{', '.join([f'*l{i - 1}'] * 9)}]" for i in range(1, 30)]
    path.write_text("secretsCollections:\n  a:\n    secrets:\n" + "".join(f"      {line}\n" for line in lines))
    assert omsecrets_store.read(str(path))["secretsCollections"]["a"]["secrets"]["l0"] == ["0123", "0123"]
    deep = b"secretsCollections: {a: {secrets: {x: " + b"[" * 5000 + b"]" * 5000 + b"}}}"
    path.write_bytes(deep)
    with pytest.raises(omsecrets_store.SecretsFileUnreadable):
        omsecrets_store.write_credential("x", "u", "p", path=str(path))
    assert path.read_bytes() == deep


def test_a_login_typed_without_quotes_matches_the_registry(tmp_path, reg):
    path = tmp_path / "f"
    path.write_text("secretsCollections:\n  mydb::PostgreSQL Secret:\n    secrets: {userId: u, clearPassword: 0123}\n")
    before = path.read_bytes()
    assert omsecrets_reproject.reproject(reg, ["mydb"], path=str(path))[0].status == omsecrets_reproject.UNCHANGED
    assert path.read_bytes() == before


def test_an_s3_key_and_a_portal_key_are_used_as_typed(tmp_path, monkeypatch):
    from resource_explorer.open_data import service
    from resource_explorer.reach_mechanisms import s3

    path = _file(tmp_path, "userId: 0123\nclearPassword: 1_000\nsessionToken: 12:30")
    monkeypatch.setattr(omsecrets_store, "local_path", lambda: path)
    assert s3._read_key("by hand") == ("0123", "1_000", "12:30")
    assert service.read_api_key("by hand") == "1_000"


def test_random_text_survives_a_write(tmp_path, reg):
    """Whatever RE itself writes is read back exactly, and stays so when another login is written."""
    rng, path = random.Random(7), str(tmp_path / "f")
    letters = "0123456789abcxyzEON _-+.:,~=<>#&*!|%@`'\"\\{}[]?/\té"
    want = {f"c{i}": "".join(rng.choice(letters) for _ in range(rng.randint(1, 12))) for i in range(300)}
    for name, value in want.items():
        omsecrets_store.write_credential(name, value, value, path=path)
    got = omsecrets_store.read(path)["secretsCollections"]
    assert {n: (e["secrets"]["userId"], e["secrets"]["clearPassword"]) for n, e in got.items()} == {n: (v, v) for n, v in want.items()}
