"""An owner named on Context replaces, on a database, only the owner Resource Explorer itself recorded writing there and
Egeria still shows unchanged. Every other recorded owner is kept. The whole commit runs here, with the real gateway's
owner code (`set_owner`, `mark_on_behalf`) on an in-memory element."""
# ruff: noqa: F811 (the fixtures imported below are named again as arguments)
from __future__ import annotations

from types import SimpleNamespace

import pytest

import resource_explorer.catalogue_commit as cc
import resource_explorer.catalogue_gateway as gw
from tests.fake_egeria_catalogue import FakeEgeria
from tests.test_catalogue_commit import (  # noqa: F401 - fixtures
    ME,
    SOURCE,
    _curation_access_reads,
    _zones,
    choose,
    press,
    registry,
    step,
    world,
)

pytestmark = pytest.mark.usefixtures("signed_in_caller")

PROFILE = {"owner": "Person::dana", "ownerTypeName": "Person", "ownerPropertyName": "qualifiedName"}
KEPT = "the owner already recorded in Egeria was kept · not changed to "


class Egeria(FakeEgeria):
    """The fake catalogue, with Ownership held as Egeria holds it and written by the real gateway code."""

    def __init__(self):
        super().__init__(SOURCE)
        self.ownership: dict[str, dict] = {}
        self.unreadable = False
        client = SimpleNamespace(
            get_metadata_element_by_guid=self._read, update_metadata_element_properties=lambda *a, **k: None,
            add_ownership_to_element=lambda guid, body: self.ownership.update(
                {guid: {k: v for k, v in body["properties"].items() if k != "class"}}))
        self.real = gw.PyegeriaCatalogueGateway(view_server="v", platform_url="https://localhost:9443")
        self.real._clients = {"MetadataExpert": client, "ClassificationExplorer": client}

    def _read(self, guid, *a, **k):
        if self.unreadable:
            raise RuntimeError("500")
        el = {"elementGUID": guid, "elementProperties": {"propertyValueMap": {}}}
        if guid in self.ownership:
            el["classifications"] = [{"classificationName": "Ownership", "classificationProperties": {
                "propertyValueMap": {k: ({"arrayCount": len(v), "arrayValues": {"propertiesAsStrings": dict(
                    enumerate(v))}} if isinstance(v, list) else {"primitiveValue": v})
                    for k, v in self.ownership[guid].items()}}}]
        return el

    def set_owner(self, guid, owner, **kw):
        return self.real.set_owner(guid, owner, **kw)

    def mark_on_behalf(self, guid, requester, owner, wrote=None):
        return self.real.mark_on_behalf(guid, requester, owner, wrote=wrote)

    @property
    def owner(self):
        return self.ownership.get(self.db_guid)


@pytest.fixture
def egeria(monkeypatch):
    from resource_explorer.egeria_actors import OwnershipShape

    monkeypatch.setattr("resource_explorer.egeria_actors.ownership_for_person",
                        lambda user_id, client=None: OwnershipShape(*PROFILE.values(), "profile"))
    return Egeria()


def _name_on_context(world, owner):
    world["registry"].save_context("database", "db", {"enrichment": {"owner": {"value": owner, "author": ME}}})


def _publish(world, egeria):
    _, rec = press(world, egeria, refresh=False)
    return step(rec, "owner")


@pytest.fixture
def first_published(world, egeria):
    """Published once with nobody named on Context: the person who published is the owner."""
    choose(world, "sales", "catalogue")
    assert _publish(world, egeria)["state"] == "skipped"
    assert egeria.owner == PROFILE
    return egeria


def _plain(owner):
    return {"owner": owner, "ownerTypeName": "UserIdentity", "ownerPropertyName": "userId"}


def test_an_owner_named_after_the_first_publish_reaches_egeria_and_so_does_the_next(world, first_published):
    _name_on_context(world, "Data Team")
    out = _publish(world, first_published)
    assert first_published.owner == _plain("Data Team") and out["state"] == "done"
    assert out["detail"] == ("Ownership set to Data Team, in place of Person::dana, "
                             "which Resource Explorer had written")
    _name_on_context(world, "Harbour Team")
    _publish(world, first_published)
    assert first_published.owner == _plain("Harbour Team")
    assert _publish(world, first_published)["detail"] == "Ownership already names Harbour Team"


def test_publishing_again_with_nobody_named_leaves_the_owner(world, first_published):
    _publish(world, first_published)
    assert first_published.owner == PROFILE


@pytest.mark.parametrize("theirs", [
    {**PROFILE, "owner": "Person::erin"}, {**PROFILE, "ownerTypeName": "UserIdentity"},
    {**PROFILE, "ownerPropertyName": "userId"}, {**PROFILE, "userIds": ["dana"]}, {**PROFILE, "userIds": []},
    {"ownerTypeName": "Person"}],
    ids=["another owner", "another type", "another property", "with user ids", "with an empty list", "no name"])
def test_an_owner_changed_in_egeria_is_kept(world, first_published, theirs):
    first_published.ownership[first_published.db_guid] = dict(theirs)
    _name_on_context(world, "Data Team")
    assert _publish(world, first_published)["detail"] == KEPT + "Data Team"
    assert first_published.owner == theirs


def test_with_no_record_of_writing_it_the_owner_is_kept(world, first_published, monkeypatch):
    monkeypatch.setattr(cc, "owner_written", lambda *a: None)
    _name_on_context(world, "Data Team")
    assert _publish(world, first_published)["detail"] == KEPT + "Data Team"
    assert first_published.owner == PROFILE


def test_an_already_or_kept_result_is_not_a_record_of_writing(world, first_published):
    """`owner_result` rows carry the name from Context whatever happened: only a write is a record."""
    first_published.ownership[first_published.db_guid] = _plain("Data Team")
    _name_on_context(world, "Data Team")
    assert _publish(world, first_published)["detail"] == "Ownership already names Data Team"
    _name_on_context(world, "Harbour Team")
    assert _publish(world, first_published)["detail"] == KEPT + "Harbour Team"
    assert first_published.owner == _plain("Data Team")


def test_a_record_for_another_element_does_not_count(world, first_published):
    assert cc.owner_written(world["registry"], "db", first_published.db_guid) == PROFILE
    assert cc.owner_written(world["registry"], "db", "another-guid") is None


def test_an_owner_that_cannot_be_read_is_left(world, first_published):
    first_published.unreadable = True
    _name_on_context(world, "Data Team")
    out = _publish(world, first_published)
    assert out["state"] == "failed" and "could not be read, so none was written" in out["detail"]
    assert first_published.owner == PROFILE


def test_a_record_that_cannot_be_kept_fails_nothing_and_the_owner_is_kept_next_time(world, egeria, monkeypatch):
    real = cc._proof

    def no_owner_row(registry, slug, proof, **kw):
        if proof == cc.P_OWNER_WRITTEN:
            raise RuntimeError("disk full")
        return real(registry, slug, proof, **kw)
    monkeypatch.setattr(cc, "_proof", no_owner_row)
    choose(world, "sales", "catalogue")
    _publish(world, egeria)
    assert egeria.owner == PROFILE
    _name_on_context(world, "Data Team")
    assert _publish(world, egeria)["detail"] == KEPT + "Data Team"


def test_the_plan_says_an_owner_set_in_egeria_is_kept(world, egeria):
    choose(world, "sales", "catalogue")
    _name_on_context(world, "Data Team")
    out = cc.start_commit(world["registry"], "db", ME, refresh_now=False, gateway=egeria)
    assert any("Owner from Context: Data Team. An owner set in Egeria is kept." in ln["text"]
               for ln in out["preview"]["manifest"]["lines"])
