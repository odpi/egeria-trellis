"""A login saved after a database is catalogued reaches Egeria's copy of it, and nothing set up in Egeria is changed.

The element shapes are the ones a live Egeria answered with. Every value is invented."""
from __future__ import annotations

import types

import pytest

from resource_explorer.config import get_config
from resource_explorer.registry import DatabaseEntity
from resource_explorer.surveyors.database import egeria_database_surveyor as eds

DATABASE, SERVER = "PostgreSQL Relational Database::db.example:5432::shop", "PostgreSQL Server::db.example:5432"
MINE = "shop::PostgreSQL Secret"
NO_NAME, NO_PATH = "~{secretsCollectionName}~", "~{secretsStorePathName}~"


def _entity(guid="db-guid"):
    return DatabaseEntity(slug="shop", display_name="Shop", db_type="postgresql", host="db.example", port=5432, database_name="shop",
                          db_user="reader", db_password="not-a-real-one", egeria_asset_guid=guid)


class Egeria:
    """The two secrets connections and their endpoints, by qualified name; an update changes what a later read answers."""

    def __init__(self, database=NO_NAME, server=NO_NAME, path=NO_PATH, extra=None):
        self.held = {}
        for of, name in ((DATABASE, database), (SERVER, server)):
            self.held[f"{of}::SecretsStoreConnection"] = {"secretsCollectionName": name, **(extra or {})}
            self.held[f"{of}::SecretStoreEndpoint"] = path
        self.updates = []

    def get_metadata_element_by_guid(self, guid, output_format="JSON"):
        held = self.held[guid]
        value = {"class": "MapTypePropertyValue", "mapValues": {"propertiesAsStrings": dict(held)}} if isinstance(held, dict) else \
            {"class": "PrimitiveTypePropertyValue", "primitiveValue": held}
        return {"elementProperties": {"propertyValueMap": {
            "configurationProperties" if isinstance(held, dict) else "networkAddress": value}}}

    def update_connection(self, guid, body):
        self.updates.append(guid)
        assert body["mergeUpdate"] is True and set(body["properties"]) == {"class", "configurationProperties"}
        self.held[guid] = body["properties"]["configurationProperties"]

    def update_endpoint(self, guid, body):
        self.updates.append(guid)
        assert body["mergeUpdate"] is True and set(body["properties"]) == {"class", "networkAddress"}
        self.held[guid] = body["properties"]["networkAddress"]


@pytest.fixture
def egeria(monkeypatch):
    def _use(**kw):
        fake = Egeria(**kw)
        S = eds.EgeriaDatabaseSurveyor
        monkeypatch.setattr(S, "connect", lambda self: None)
        monkeypatch.setattr(S, "_metadata_expert_client", lambda self: fake)
        monkeypatch.setattr(S, "_clients", lambda self: types.SimpleNamespace(of=lambda cls: fake))
        monkeypatch.setattr(S, "_find_by_qualified_name", lambda self, qn: qn if qn in fake.held else "")
        return fake
    return _use


def test_the_unfilled_places_are_filled_once(egeria):
    fake = egeria(extra={"kept": "as it was"})
    assert "Now it does" in eds.point_egeria_at_the_login(_entity())
    path = get_config().egeria.secrets_store_path_name
    for of in (DATABASE, SERVER):
        assert fake.held[f"{of}::SecretsStoreConnection"] == {"secretsCollectionName": MINE, "kept": "as it was"}
        assert fake.held[f"{of}::SecretStoreEndpoint"] == path
    assert len(fake.updates) == 4
    assert eds.point_egeria_at_the_login(_entity()) == "" and len(fake.updates) == 4
    assert "not-a-real-one" not in repr(fake.held)


def test_a_connection_set_up_in_egeria_is_left_alone(egeria):
    fake = egeria(database="chosen by a steward", server="chosen by a steward")
    before = dict(fake.held)
    said = eds.point_egeria_at_the_login(_entity())
    assert "left as it is" in said and "does not use this login" in said
    assert fake.updates == [] and fake.held == before          # its endpoint is not touched either, filled or not


def test_a_server_shared_with_another_database_keeps_its_own_and_is_not_reported(egeria):
    fake = egeria(database=MINE, server="other_db::PostgreSQL Secret", path="/somewhere/else")
    assert eds.point_egeria_at_the_login(_entity()) == "" and fake.updates == []


def test_a_half_filled_copy_is_finished(egeria):
    fake = egeria(database=MINE, server=MINE)
    assert "Now it does" in eds.point_egeria_at_the_login(_entity())
    assert sorted(fake.updates) == sorted(f"{of}::SecretStoreEndpoint" for of in (DATABASE, SERVER))


@pytest.mark.parametrize("linked, hidden, told", [([], False, True), ([{"any": "connection"}], False, False), ([], True, False)])
def test_a_copy_with_no_connection_of_any_name_is_said_with_what_to_do_and_what_is_lost(egeria, monkeypatch, linked, hidden, told):
    fake, asked = egeria(), []
    fake.held.clear()
    fake.held[DATABASE] = "an element"

    def links(expert, kind, guid, end, *, on_filtered):
        asked.append((kind, guid, end))
        if hidden:
            on_filtered()
        return linked

    monkeypatch.setattr("resource_explorer.egeria_link_once.related_entries", links)
    said = eds.point_egeria_at_the_login(_entity())
    assert said == (eds.NO_CONNECTION if told else "") and asked == [("ResourceConnection", DATABASE, 1)] and fake.updates == []
    monkeypatch.setattr(eds.EgeriaDatabaseSurveyor, "_warn_if_database_has_no_connection", lambda *a, **k: None)
    fake.held[SERVER] = "an element"
    made = eds.EgeriaDatabaseSurveyor(platform_url="http://x")._catalog_and_survey(_entity(), registry=None, survey_after_catalog=False)
    assert made["login_place_note"] == said
    assert "publish the database again" in eds.NO_CONNECTION and "survey reports included" in eds.NO_CONNECTION


def test_a_database_that_is_not_in_egeria(egeria, monkeypatch):
    fake = egeria()
    fake.held.clear()                                  # RE holds a guid, and Egeria has nothing under the database's name
    assert eds.point_egeria_at_the_login(_entity()) == ""
    monkeypatch.setattr(eds.EgeriaDatabaseSurveyor, "connect", lambda self: pytest.fail("Egeria was asked"))
    assert eds.point_egeria_at_the_login(_entity(guid="")) == ""


def test_when_egeria_cannot_be_asked_the_login_is_still_stored_and_the_person_is_told(egeria, monkeypatch):
    egeria()

    def down(self):
        raise RuntimeError("no answer")

    monkeypatch.setattr(eds.EgeriaDatabaseSurveyor, "connect", down)
    said = eds.point_egeria_at_the_login(_entity())
    assert said.startswith("The login is stored, but") and "(no answer)" in said and "Publishing the database again" in said


@pytest.mark.parametrize("fails", [False, True])
def test_publishing_again_fills_the_places_too_and_never_fails_for_it(egeria, monkeypatch, fails):
    fake = egeria()
    S = eds.EgeriaDatabaseSurveyor
    for qn in (DATABASE, SERVER):
        fake.held[qn] = "an element"
    monkeypatch.setattr(S, "_warn_if_database_has_no_connection", lambda *a, **k: None)
    if fails:
        monkeypatch.setattr(S, "fill_login_place", lambda *a: (_ for _ in ()).throw(RuntimeError("no answer")))
    made = S(platform_url="http://x")._catalog_and_survey(_entity(), registry=None, survey_after_catalog=False)
    assert made["database_guid"] == DATABASE and len(fake.updates) == (0 if fails else 4)
    assert ("(no answer)" in made["login_place_note"]) is fails
