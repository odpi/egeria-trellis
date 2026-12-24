"""Egeria is given only the database's stored login, and the person is told when there is none. Every value is invented."""
from __future__ import annotations

import types

import pytest

from resource_explorer.registry import DatabaseEntity
from tests.test_catalogue_commit import _zones, _curation_access_reads, choose, fake, press, registry, step, world  # noqa: F401 - fixtures by name


@pytest.mark.parametrize("scan_fails", [False, True])
def test_a_run_uses_its_own_login_and_egeria_is_given_the_stored_one(monkeypatch, scan_fails):
    from resource_explorer.surveyors.database import hybrid_database_surveyor as h

    db = DatabaseEntity(slug="shop", display_name="Shop", db_type="postgresql", host="db.example", port=5432, database_name="shop",
                        db_user="shared_reader", db_password="stored-pass-5520")
    sent = []
    egeria = types.SimpleNamespace(
        publish_local_survey=lambda **k: sent.append(k) or {"report_guid": "g"},
        catalog_and_survey=lambda **k: sent.append(k) or {})
    surveyor = h.HybridDatabaseSurveyor.__new__(h.HybridDatabaseSurveyor)
    surveyor.registry = None
    scanned = []
    monkeypatch.setattr(surveyor, "_get_egeria_surveyor", lambda: egeria, raising=False)
    monkeypatch.setattr(surveyor, "_run_custom_survey",
                        lambda _db, creds: scanned.append(creds) or ({"errors": ["x"]} if scan_fails else {"schema_info": {}}),
                        raising=False)
    result = surveyor._run_egeria_survey(db, None, {"user": "payroll_reader", "password": "Quartz-Lantern#7291"})
    assert scanned == [{"user": "payroll_reader", "password": "Quartz-Lantern#7291"}]
    [handed] = sent
    assert handed["db_entity"] is db and "Quartz-Lantern#7291" not in repr(handed)
    assert "egeria_login_note" not in result


def test_what_egeria_is_given_is_read_from_the_database_itself():
    """Nothing that catalogues a database takes a login, so none can be handed one."""
    import inspect

    from resource_explorer.catalogue_gateway import CatalogueGateway
    from resource_explorer.surveyors.database.egeria_database_surveyor import EgeriaDatabaseSurveyor as Surveyor

    for f in (Surveyor.catalog_and_survey, Surveyor._catalog_and_survey, Surveyor.publish_local_survey, Surveyor._save_database_secret,
              CatalogueGateway.publish_database, CatalogueGateway.publish_local_report):
        assert not {"db_user", "db_pwd", "credentials"} & set(inspect.signature(f).parameters), f.__qualname__


def test_with_no_stored_login_no_login_is_written_for_egeria(monkeypatch):
    from resource_explorer.surveyors.database.egeria_database_surveyor import EgeriaDatabaseSurveyor

    db = DatabaseEntity(slug="shop", display_name="Shop", db_type="postgresql", host="db.example", port=5432, database_name="shop")
    s = EgeriaDatabaseSurveyor(platform_url="http://x")
    made, saved = [], []
    for name, stand_in in {"connect": lambda: None, "_find_by_qualified_name": lambda qn: "",
                           "_refuse_unconfirmed_reinclude": lambda *a: None, "_warn_if_database_has_no_connection": lambda *a, **k: None,
                           "_save_database_secret": lambda *a: saved.append(a) or ("coll", "/path"),
                           "_create_postgres_element_from_template": lambda tech, ph: made.append(ph) or f"guid-{tech}"}.items():
        monkeypatch.setattr(s, name, stand_in)
    made_without = s._catalog_and_survey(db, registry=None, survey_after_catalog=False)
    assert saved == [] and len(made) == 2
    # Both point at where this database's login will be, by name and path only, so one saved later is found there.
    from resource_explorer.config import get_config
    from resource_explorer.omsecrets_store import secrets_collection_name
    assert {(ph["secretsCollectionName"], ph["secretsStorePathName"]) for ph in made} == {
        (secrets_collection_name("shop"), get_config().egeria.secrets_store_path_name)}
    assert made_without["created_without_login"] is True


@pytest.mark.parametrize("scan_fails", [False, True])
def test_the_person_is_told_that_egeria_was_given_no_login(monkeypatch, scan_fails):
    from resource_explorer.surveyors.database import hybrid_database_surveyor as h

    egeria = types.SimpleNamespace(publish_local_survey=lambda **k: {"report_guid": "g", "created_without_login": True},
                                   catalog_and_survey=lambda **k: {"created_without_login": True})
    surveyor = h.HybridDatabaseSurveyor.__new__(h.HybridDatabaseSurveyor)
    surveyor.registry = None
    monkeypatch.setattr(surveyor, "_get_egeria_surveyor", lambda: egeria)
    monkeypatch.setattr(surveyor, "_run_custom_survey", lambda db, creds: {"errors": ["x"]} if scan_fails else {"schema_info": {}})
    db = DatabaseEntity(slug="shop", display_name="Shop", db_type="postgresql", host="db.example", port=5432, database_name="shop")
    for credentials in ({"user": "u", "password": "p"}, None):
        result = surveyor._run_egeria_survey(db, None, credentials)
        assert result["egeria_login_note"] == h.NO_STORED_LOGIN and h.NO_STORED_LOGIN in result["message"]


@pytest.mark.usefixtures("signed_in_caller")
@pytest.mark.parametrize("without", [True, False])
def test_curate_says_that_egeria_was_given_no_login(world, fake, monkeypatch, without):
    import dataclasses

    from resource_explorer.surveyors.database.hybrid_database_surveyor import NO_STORED_LOGIN

    publish = fake.publish_database
    monkeypatch.setattr(fake, "publish_database", lambda *a, **k: dataclasses.replace(publish(*a, **k), created_without_login=without,
                                                                                               login_place_error="" if without else "not checked (x)"))
    choose(world, "sales", "catalogue")
    _, rec = press(world, fake)
    done = step(rec, "publish_elements")
    assert done["state"] == "done" and (NO_STORED_LOGIN in done["detail"]) is without
    assert ("not checked (x)" in done["detail"]) is not without


@pytest.mark.parametrize("without", [True, False])
def test_the_gateway_hands_on_that_there_was_no_login(without):
    from unittest.mock import MagicMock

    from resource_explorer.catalogue_gateway import PyegeriaCatalogueGateway

    g = PyegeriaCatalogueGateway.__new__(PyegeriaCatalogueGateway)
    g._surveyor = lambda: MagicMock(catalog_and_survey=lambda *a, **k: {"database_guid": "d", "created_without_login": without})
    g.find_server = lambda name: "s"
    db = DatabaseEntity(slug="shop", display_name="Shop", db_type="postgresql", host="db.example", port=5432, database_name="shop")
    assert g.publish_database(db).created_without_login is without
