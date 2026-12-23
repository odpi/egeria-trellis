"""Q-0064: the engine, its version and the installed extensions, on the page and on the server's entry in Egeria. Only the
database connection and the pyegeria client are faked."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from resource_explorer import database_server_version as dsv
from resource_explorer.surveyors.database.connection import EngineCapabilities, PostgreSQLConnection
from resource_explorer.surveyors.database.database_surveyor import DatabaseSurveyor
from resource_explorer.surveyors.database.survey_definition_adapter import _db_server_profile_headline, _db_server_profile_results
from tests.test_postgres_operations_step import FULL_OPS_CAPS, _FakeOpsConnection, _patched_connection, db_entity, registry  # noqa: F401

DEBIAN = ("PostgreSQL 16.4 (Debian 16.4-1.pgdg120+1) on aarch64-unknown-linux-gnu, compiled by gcc (Debian 12.2.0-14) 12.2.0, "
          "64-bit")
SERVER = "d87059ce-0000-4000-8000-000000000001"


@pytest.mark.parametrize("text, engine, version, major", [
    (DEBIAN, "PostgreSQL", "16.4", 16), ("PostgreSQL 18beta1 on x86_64-pc-linux-musl", "PostgreSQL", "18beta1", 18),
    ("EnterpriseDB Advanced Server 15.2.0 on x86_64", "EnterpriseDB Advanced Server", "15.2.0", 15)])
def test_the_servers_own_sentence_is_read(text, engine, version, major):
    assert dsv.parse_version(text) == {"engine": engine, "version": version, "major_version": major}


@pytest.mark.parametrize("text", ["", "connected", "16.4", None])
def test_a_sentence_in_another_form_gives_no_version(text):
    assert dsv.parse_version(text) == {}


@pytest.mark.parametrize("rows, wants", [([{"version": DEBIAN}], "16.4"), ([], None), (RuntimeError("closed"), None)])
def test_a_version_that_was_not_read_says_so(rows, wants):
    conn = SimpleNamespace(execute_query=MagicMock(side_effect=rows if isinstance(rows, Exception) else [rows]))
    got = PostgreSQLConnection.get_server_version(conn)
    assert got.get("version") == wants and bool(got.get("_errors")) is (wants is None)


CAPS = EngineCapabilities(**{**FULL_OPS_CAPS.as_dict(), "server_version": True})


def _survey(registry, entity, caps=CAPS, version=None, extensions=(), **deps):
    conn = _FakeOpsConnection(caps, server_version=version, external_dependencies={
        "extensions": list(extensions), "foreign_servers": [], "foreign_tables": [], "publications": [], "subscriptions": [], **deps})
    with _patched_connection(conn):
        return DatabaseSurveyor(entity, {"user": "admin", "password": "secret"}, registry).survey(steps=["schema", "operations"])


def test_the_page_answers_with_the_version_and_the_extensions(registry, db_entity):  # noqa: F811
    out = _survey(registry, db_entity, version=dsv.parse_version(DEBIAN),
                  extensions=[{"extname": "plpgsql", "extversion": "1.0"}, {"extname": "vector", "extversion": "0.7.4"}])
    assert [a.summary for a in out["annotations"]].count("PostgreSQL 16.4") == 1
    assert _db_server_profile_headline(registry, "mydb")["label"] == (
        "PostgreSQL 16.4. 2 extensions installed: plpgsql 1.0, vector 0.7.4. Whether this version is still supported is not checked.")
    assert dsv.latest_version(registry, "mydb") == "16.4"


def test_no_extensions_and_extensions_not_read_are_told_apart(registry, db_entity):  # noqa: F811
    version = dsv.parse_version(DEBIAN)
    _survey(registry, db_entity, version=version)
    assert "No extensions installed." in _db_server_profile_headline(registry, "mydb")["label"]
    _survey(registry, db_entity, version=version, _errors={"extensions": "permission denied"})
    assert "could not be read" in _db_server_profile_headline(registry, "mydb")["label"]


def test_an_engine_that_cannot_say_and_a_database_not_surveyed(registry, db_entity):  # noqa: F811
    assert _db_server_profile_results(registry, "mydb") == {} and _db_server_profile_headline(registry, "mydb") is None
    assert dsv.latest_version(registry, "mydb") == ""
    out = _survey(registry, db_entity, caps=FULL_OPS_CAPS)
    assert not _db_server_profile_results(registry, "mydb").get("version")
    assert not [a for a in out["annotations"] if a.summary.startswith("PostgreSQL ")]


class _Maker:
    def __init__(self, held, *, refuse=False, ignore=False):
        self.held, self.refuse, self.ignore, self.updates = held, refuse, ignore, []

    def get_asset_by_guid(self, guid, **_):
        return {"elementHeader": {"guid": guid}, "properties": {"versionIdentifier": self.held}}

    def update_asset(self, guid, body):
        self.updates.append((guid, body))
        if self.refuse:
            raise RuntimeError("refused")
        if not self.ignore:
            self.held = body["properties"]["versionIdentifier"]


@pytest.mark.parametrize("held", ["not recorded", "", None, "15.8", "18beta1", "v15.8", "V1.0"])
def test_the_version_goes_on_the_servers_entry(held):
    maker = _Maker(held)
    assert dsv.record_on_server(maker, SERVER, "16.4") == "server version 16.4 recorded"
    ((guid, body),) = maker.updates
    assert guid == SERVER and body["mergeUpdate"] is True
    assert body["properties"] == {"class": "SoftwareServerProperties", "versionIdentifier": "16.4"}


@pytest.mark.parametrize("held, version, words", [
    ("16.4", "16.4", "already recorded"), ("our golden image", "16.4", "left as it is"), ("not recorded", "", "not measured yet")])
def test_nothing_is_written_when_it_should_not_be(held, version, words):
    maker = _Maker(held)
    assert words in dsv.record_on_server(maker, SERVER, version) and maker.updates == [] and maker.held == held


def test_a_refused_or_ignored_write_is_said_and_never_raised():
    assert "not recorded (RuntimeError)" in dsv.record_on_server(_Maker("", refuse=True), SERVER, "16.4")
    assert "not read back" in dsv.record_on_server(_Maker("", ignore=True), SERVER, "16.4")
    assert "not recorded" in dsv.record_on_server(MagicMock(), SERVER, "16.4")
