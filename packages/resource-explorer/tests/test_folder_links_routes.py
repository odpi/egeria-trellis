"""The folder-link routes: the card's read writes nothing, the list comes before the press, the press needs the right on
both file systems, and a folder the person can't see is never named. Egeria is the in-memory fake of test_folder_links;
any real Egeria client is a tripwire. Names are SYNTHETIC."""
from __future__ import annotations

import pytest

from resource_explorer import folder_links as fl
from resource_explorer.registry import FileSystemEntity, ProjectRegistry
from tests.test_folder_links import Egeria

WHO = "link-tester"
INNER, OUTER = "/api/filesystems/case_a", "/api/filesystems/big_store"


class Fake(Egeria):
    """With layouts and survey results: `layouts` folder guids, `found` what each folder or report answers."""

    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        self.layouts, self.found = set(), {}

    def visible(self, guid):
        self._turn("visible")
        return guid not in self.hidden

    def has_layout(self, guid):
        return guid in self.layouts

    def layout_results(self, *, folder="", report=""):
        self._turn("layout_results")
        return set(self.found.get(folder or report, ()))


@pytest.fixture
def registry(tmp_path):
    r = ProjectRegistry(db_path=str(tmp_path / "links.db"))
    for slug, path, guid in (("big_store", "/s", "outer"), ("case_a", "/s/runs/a", "inner")):
        r.register_filesystem(FileSystemEntity(slug=slug, display_name=slug, local_mount_point=str(tmp_path / slug),
                                               canonical_mount_point=path, egeria_asset_guid=guid))
    return r


@pytest.fixture
def egeria(monkeypatch):
    import pyegeria

    def boom(*a, **k):
        raise AssertionError("a real Egeria client was built")

    monkeypatch.setattr("resource_explorer.egeria_clients.egeria_client", boom)
    monkeypatch.setattr(pyegeria, "MetadataExpert", boom, raising=False)
    eg = Fake({"outer": "/s", "inner": "/s/runs/a"})
    monkeypatch.setattr(fl, "egeria_gateway", lambda: eg)
    monkeypatch.setattr(fl, "same_store", lambda outer, inner, mounts=None: (True, ""))
    monkeypatch.setattr("resource_explorer.web.routes.filesystems._layout_folder_zones", lambda guid, reader=None: ["z"])
    monkeypatch.setattr("resource_explorer.web.routes.filesystems._layout_publish_blocked", lambda registry, fs: "")
    return eg


@pytest.fixture
def api(registry, monkeypatch):
    from fastapi.testclient import TestClient

    from resource_explorer.auth import create_access_token
    from resource_explorer.web.app import app
    from tests.zone_fakes import open_access

    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **k: setattr(self, "__dict__", registry.__dict__) or None)
    open_access(monkeypatch, caller_if_none=WHO)
    return TestClient(app), {"Authorization": "Bearer " + create_access_token(user_id=WHO, egeria_token="tok")}


def _press(client, headers, steps=None):
    if steps is None:
        steps = client.get(f"{INNER}/folder-links/plan", headers=headers).json()["steps"]
    return client.post(f"{INNER}/folder-links", headers=headers, json={"steps": steps})


pytestmark = pytest.mark.usefixtures("signed_in_caller")


def test_both_cards_say_how_the_folders_stand_and_write_nothing(api, egeria):
    client, _ = api
    inner, outer = (client.get(f"{u}/folder-links").json() for u in (INNER, OUTER))
    assert inner["inside"]["state"] == fl.NOT_LINKED and inner["inside"]["slug"] == "big_store" and inner["nested"] == []
    (row,) = outer["nested"]
    assert outer["inside"] is None and row["slug"] == row["link_slug"] == "case_a"
    assert outer["survey"]["at"] == "" and egeria.writes == []


def test_the_list_then_the_press_then_again(api, registry, egeria):
    client, headers = api
    shown = client.get(f"{INNER}/folder-links/plan", headers=headers).json()
    assert [(s["kind"], s["path"]) for s in shown["steps"]] == [("entry", "/s/runs"), ("link", "/s/runs"), ("link", "/s/runs/a")]
    assert shown["zones"] == ["z"] and "can't see" in shown["note"] and egeria.writes == []
    r = _press(client, headers, shown["steps"])
    assert r.status_code == 200 and r.json()["state"] == fl.DONE, r.text
    assert egeria.zones["new-runs"] == ["z"] and len(egeria.writes) == 3
    events = [e for e in registry.list_resource_scope_events("filesystem", "case_a") if e["kind"] == fl.RECORD_KIND]
    assert [(e["choice"], e["locator"], e["author"]) for e in events] == [
        ("entry", "/s/runs", WHO), ("link", "/s/runs", WHO), ("link", "/s/runs/a", WHO)]
    assert [f.slug for f in registry.list_filesystems()] == ["big_store", "case_a"], "the folder in between is not registered"
    assert _press(client, headers, shown["steps"]).json()["added"] == [] and len(egeria.writes) == 3
    assert client.get(f"{INNER}/folder-links").json()["inside"]["state"] == fl.LINKED


def test_a_press_that_stops_part_way_keeps_its_record_and_the_next_finishes(api, registry, egeria):
    client, headers = api
    steps = client.get(f"{INNER}/folder-links/plan", headers=headers).json()["steps"]
    egeria.fail = {"link": 1}
    r = _press(client, headers, steps).json()
    assert r["state"] == fl.STOPPED and "an entry for /s/runs" in r["words"]
    assert registry.locators_recorded(fl.RECORD_KIND, "entry") == ["/s/runs"]
    egeria.fail = {}
    assert _press(client, headers).json()["state"] == fl.DONE and len(egeria.writes) == 3


def test_an_entry_made_here_that_the_person_cannot_see_is_not_made_again(api, registry, egeria):
    client, headers = api
    registry.append_resource_scope_events("filesystem", "big_store", author="someone-else", events=[
        {"locator": "/s/runs", "kind": fl.RECORD_KIND, "choice": "entry"}])
    r = client.get(f"{INNER}/folder-links/plan", headers=headers)
    assert r.status_code == 409 and "can't see" in r.json()["detail"]
    assert _press(client, headers, []).status_code == 409 and egeria.writes == []


@pytest.mark.parametrize("denied", ["case_a", "big_store"])
def test_the_press_needs_the_right_on_both_file_systems(api, egeria, monkeypatch, denied):
    from fastapi import HTTPException

    client, headers = api

    def require(registry, kind, slug, write):
        assert write == "decision"
        if slug == denied:
            raise HTTPException(status_code=403, detail="no")

    monkeypatch.setattr("resource_explorer.web.routes.curate.require_resource_write", require)
    assert client.get(f"{INNER}/folder-links/plan", headers=headers).status_code == 403
    assert _press(client, headers, []).status_code == 403 and egeria.writes == []
    assert client.post(f"{INNER}/folder-links", json={"steps": []}).status_code == 401


@pytest.mark.parametrize("hidden, url, name", [("outer", INNER, "big_store"), ("inner", OUTER, "case_a")])
def test_a_folder_the_person_cannot_see_is_never_named(api, egeria, hidden, url, name):
    client, headers = api
    egeria.hidden.add(hidden)
    r = client.get(f"{url}/folder-links")
    assert fl.HIDDEN in r.text and name not in r.text.lower().replace(url, "")
    if hidden == "outer":
        for r in (client.get(f"{INNER}/folder-links/plan", headers=headers), _press(client, headers, [])):
            assert r.status_code == 409 and name not in r.text.lower()
    assert egeria.writes == []


def test_a_failed_read_is_never_not_linked(api, egeria):
    client, headers = api
    for call in ("visible", "parents"):
        egeria.fail, egeria.calls = {call: 1}, {}
        assert client.get(f"{INNER}/folder-links").json()["inside"]["state"] == fl.UNREADABLE
    egeria.calls.clear()
    assert _press(client, headers, []).status_code == 409 and egeria.writes == []


def test_different_machines_are_never_linked(api, egeria, monkeypatch):
    client, headers = api
    monkeypatch.setattr(fl, "same_store", lambda *a, **k: (False, "they are recorded on different machines"))
    row = client.get(f"{INNER}/folder-links").json()["inside"]
    assert row["state"] == fl.NOT_KNOWN and row["link_slug"] == ""
    assert _press(client, headers, []).status_code == 409 and egeria.writes == []


def test_the_nearest_folder_is_the_nearest_on_the_same_machine(api, registry, egeria):
    client, _ = api
    for slug, path, guid, host in (("there", "/s/runs", "t", "two"), ("here", "/s/runs/a/deep", "h", "one")):
        registry.register_filesystem(FileSystemEntity(slug=slug, display_name=slug, local_mount_point="/x/" + slug,
                                                      canonical_mount_point=path, egeria_asset_guid=guid, reach_host=host))
    with registry._conn() as conn:
        conn.execute("UPDATE file_systems SET reach_host = ? WHERE slug IN (?, ?)", ("one", "big_store", "case_a"))
    egeria.entries.update(t="/s/runs", h="/s/runs/a/deep")
    body = client.get(f"{INNER}/folder-links").json()
    assert body["inside"]["slug"] == "big_store" and [r["slug"] for r in body["nested"]] == ["here"]
    assert client.get("/api/filesystems/there/folder-links").json()["nested"] == []


def test_a_zone_that_would_hide_the_new_entry_is_refused_first(api, egeria, monkeypatch):
    client, headers = api
    monkeypatch.setattr("resource_explorer.zone_access.EgeriaAccessReader.control", lambda self, z: None)
    assert _press(client, headers, []).status_code == 403 and egeria.writes == []


def test_an_entry_that_goes_away_after_the_zone_check_is_not_made_unchecked(api, egeria, monkeypatch):
    client, headers = api
    steps = client.get(f"{INNER}/folder-links/plan", headers=headers).json()["steps"]
    egeria.entries["mid"] = "/s/runs"
    real = fl.link

    def gone(*args, **kw):
        del egeria.entries["mid"]
        return real(*args, **kw)

    monkeypatch.setattr(fl, "link", gone)
    assert _press(client, headers, steps).json()["state"] == fl.STOPPED and egeria.writes == []


def test_after_a_survey_each_folder_with_a_layout_is_checked_or_not(api, registry, egeria, monkeypatch):
    client, _ = api
    for slug, path, guid in (("case_b", "/s/b", "b"), ("plain", "/s/c", "c"), ("secret", "/s/d", "d")):
        registry.register_filesystem(FileSystemEntity(slug=slug, display_name=slug, local_mount_point="/x/" + slug,
                                                      canonical_mount_point=path, egeria_asset_guid=guid))
    egeria.entries.update(b="/s/b", c="/s/c", d="/s/d")
    egeria.layouts, egeria.hidden = {"inner", "b", "d"}, {"d"}
    egeria.found = {"inner": {"r1", "r2"}, "b": {"old"}, "rep": {"r2", "r9"}}
    monkeypatch.setattr("resource_explorer.folder_survey_view.newest_egeria_report",
                        lambda registry, slug: {"at": "2026-12-16T10:00:00", "report_guid": "rep", "published": True})
    r = client.get(f"{OUTER}/folder-links")
    assert [(f["slug"], f["checked"]) for f in r.json()["survey"]["folders"]] == [("case_b", False), ("case_a", True)]
    assert r.json()["survey"]["hidden"] == 1 and "secret" not in r.text
    egeria.fail, egeria.calls = {"layout_results": 1}, {}
    sv = client.get(f"{OUTER}/folder-links").json()["survey"]
    assert sv["folders"] == [] and "couldn't be read" in sv["error"]


def test_other_kinds_of_store_and_a_folder_on_its_own_read_nothing(api, registry, egeria, monkeypatch):
    client, headers = api
    monkeypatch.setattr(fl, "egeria_gateway", lambda: pytest.fail("Egeria was read"))
    for slug, protocol in (("bucket", "s3"), ("alone", "local")):
        registry.register_filesystem(FileSystemEntity(slug=slug, display_name=slug, local_mount_point="/y/" + slug,
                                                      canonical_mount_point="/y/" + slug, egeria_asset_guid=slug, protocol=protocol))
        body = client.get(f"/api/filesystems/{slug}/folder-links").json()
        assert body["checked_kind"] is (protocol == "local") and body["inside"] is None
    assert client.post("/api/filesystems/alone/folder-links", headers=headers, json={"steps": []}).status_code == 409


# ── the gateway over pyegeria ────────────────────────────────────────────────────────────────────────────────────

class Clients:
    def __init__(self, **by_name):
        self.by_name = by_name

    def of(self, cls):
        return self.by_name.setdefault(cls.__name__, object())


def test_the_gateway_calls_pyegeria_as_it_is(monkeypatch):
    from unittest.mock import create_autospec

    from pyegeria import AssetMaker, AutomatedCuration, MetadataExpert
    from pyegeria.omvs.data_discovery import DataDiscovery

    expert, assets, curation, found = (create_autospec(c, instance=True) for c in (
        MetadataExpert, AssetMaker, AutomatedCuration, DataDiscovery))
    gw = fl.PyegeriaFolderGateway(Clients(MetadataExpert=expert, AssetMaker=assets, AutomatedCuration=curation, DataDiscovery=found))

    far = {"element": {"elementGUID": "p", "elementProperties": {"propertiesAsStrings": {"pathName": "/s", "displayName": "S"}}}}
    expert.get_related_metadata_elements.side_effect = [[far], "No elements found"]
    assert gw.parents("c") == [fl.Folder("p", "/s", "S")]
    assert expert.get_related_metadata_elements.call_args.kwargs["starting_at_end"] == 2
    expert.get_related_metadata_elements.side_effect = ConnectionError("down")
    with pytest.raises(fl.FolderGatewayError):
        gw.parents("c")

    expert.get_related_metadata_elements.side_effect = ["No elements found"]
    assets.link_folder_hierarchy.return_value = "11111111-1111-1111-1111-111111111111"
    gw.link("p", "c")
    assert assets.link_folder_hierarchy.call_args.args == ("p", "c")

    curation.create_folder_element_from_template.return_value = "22222222-2222-2222-2222-222222222222"
    gw.create_folder("/s/runs", name="runs", file_system="store", zones=["z"])
    call = curation.create_folder_element_from_template.call_args
    assert call.args == ("/s/runs", "runs", "store")
    assert call.kwargs["initial_classifications"]["ZoneMembership"]["zoneMembership"] == ["z"]
    curation.create_folder_element_from_template.return_value = "no guid"
    with pytest.raises(fl.FolderGatewayError):
        gw.create_folder("/s/runs", name="runs", file_system="store", zones=[])

    found.get_layout_conformance.side_effect = [[{"guid": "a"}], [], [{"guid": "b"}], [], []]       # short and empty pages go on
    assert gw.layout_results(report="rep") == {"a", "b"}
    assert found.get_layout_conformance.call_args.kwargs == {"start_from": 400, "page_size": 100, "survey_report_guid": "rep"}


def test_a_parent_egeria_filters_out_is_hidden_not_absent():
    from unittest.mock import create_autospec

    from pyegeria import MetadataExpert

    expert = create_autospec(MetadataExpert, instance=True)
    gw = fl.PyegeriaFolderGateway(Clients(MetadataExpert=expert))
    expert.get_related_metadata_elements.side_effect = lambda guid, *a, start_from, **k: (
        "No elements returned" if start_from == 0 else "No elements found")
    with pytest.raises(fl.HiddenParent):
        gw.parents("inner")
    assert fl.chain_state("inner", "outer", ["/s", "/s/a"], gw, outer_name="Store").state == fl.HIDDEN
    got = fl.plan("inner", "outer", ["/s", "/s/a"], gw)
    assert got.steps == [] and "can't see" in got.refused
    expert.get_related_metadata_elements.side_effect = lambda *a, **k: "No elements found"
    assert gw.parents("inner") == [] and [s.kind for s in fl.plan("inner", "outer", ["/s", "/s/a"], gw).steps] == ["link"]


def test_whether_a_folder_is_visible():
    from unittest.mock import create_autospec

    from pyegeria import MetadataExpert
    from pyegeria.core._exceptions import PyegeriaUnauthorizedException

    expert = create_autospec(MetadataExpert, instance=True)
    gw = fl.PyegeriaFolderGateway(Clients(MetadataExpert=expert))
    expert.get_metadata_element_by_guid.return_value = {"elementGUID": "g"}
    assert gw.visible("g")
    expert.get_metadata_element_by_guid.side_effect = PyegeriaUnauthorizedException.__new__(PyegeriaUnauthorizedException)
    assert not gw.visible("g")
    expert.get_metadata_element_by_guid.side_effect = ConnectionError("down")
    with pytest.raises(fl.FolderGatewayError):
        gw.visible("g")


def test_a_folder_bound_to_a_specification_has_a_layout_on_0583(monkeypatch):
    """pyegeria's get_folder_layout reads only the DirectorySchemaType model; a folder whose rule is bound to a folder
    layout specification (DataFolderLayoutDefinition) has a layout too."""
    from pyegeria.core import directory_layout as dl
    from pyegeria.core import egeria_layout_gate as gate

    class Schema:
        def get_folder_layout(self, guid):
            return None

    def element(guid, type_name, qn):
        return {"elementHeader": {"guid": guid, "type": {"typeName": type_name}}, "properties": {"qualifiedName": qn}}

    related = {("folder-1", "GovernedBy", 0): [element("rule-1", "LayoutStandardRule", "R1"),
                                               element("x", "GovernanceRule", "other")],
               ("rule-1", "DataFolderLayoutDefinition", 1): [
                   element("spec-1", "DataFolderLayoutSpecification", "DataFolderLayoutSpecification::cae-sweep::0.3.0")]}

    async def fake_related(client, guid, relationship, start_at_end=1):
        return related.get((guid, relationship, start_at_end), [])

    has = {"answer": True}

    async def fake_status(client):
        return has["answer"]

    monkeypatch.setattr(dl, "async_related", fake_related)
    monkeypatch.setattr(gate, "async_specification_types_status", fake_status)
    from pyegeria.omvs.schema_maker import SchemaMaker

    gw = fl.PyegeriaFolderGateway(Clients(SchemaMaker=Schema()))
    assert gw.specifications_of("folder-1") == [
        {"rule": "R1", "specification": "DataFolderLayoutSpecification::cae-sweep::0.3.0"}]
    assert gw.has_layout("folder-1") is True and gw.has_layout("folder-2") is False
    has["answer"] = False                    # an Egeria without 0583: only the old model is read
    assert gw.has_layout("folder-1") is False
