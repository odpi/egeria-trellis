"""A folder in S3 storage in Egeria: named as OpenLineage names it, made from Egeria's "Amazon S3 Folder" template, never
twice, and never taken for the same bucket on another server. Only the pyegeria client boundary is faked."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from resource_explorer.reach_mechanisms.s3 import S3Settings
from resource_explorer.surveyors.filesystem.egeria_filesystem_surveyor import EgeriaFileSystemSurveyor, EgeriaFileSystemSurveyorError
from tests.test_lookup_failure_never_creates import _FS, MISS, _fs_surveyor

pytestmark = pytest.mark.usefixtures("signed_in_caller")

NEW, OLD = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "12345678-aaaa-bbbb-cccc-1234567890ab"


def _fs(slug="lake", prefix="warehouse/sales/", endpoint="http://store-a:9000", bucket="acme", guid=""):
    s = S3Settings(bucket=bucket, root_prefix=prefix, endpoint_url=endpoint)
    return SimpleNamespace(**{**vars(_FS), "slug": slug, "display_name": slug.title(), "local_mount_point": s.location,
                              "canonical_mount_point": s.location, "description": "", "egeria_asset_guid": guid, "protocol": "s3", "bucket": bucket,
                              "root_prefix": s.root, "endpoint_url": endpoint, "region": ""})


class Registry:
    def __init__(self, *others):
        self.others, self.cached = list(others), {}

    def list_filesystems(self):
        return self.others

    def set_filesystem_egeria_guid(self, slug, guid):
        self.cached[slug] = guid

    def __getattr__(self, name):                 # nothing private, nothing in a private investigation
        return lambda *a, **k: []


def _surveyor(by_name=None, found=None, type_name="DataFolder"):
    """`by_name`: {qualifiedName: guid} Egeria holds. `found`: elements a typed search answers for a search string."""
    s = _fs_surveyor(lambda name=None, *a, **k: (by_name or {}).get(name, MISS))
    s._metadata_expert.find_metadata_elements_with_string.side_effect = (
        lambda *a, **k: (found or {}).get(k["search_string"], MISS))
    s._automated_curation.create_element_from_generic_template.return_value = NEW
    s._asset_maker.get_asset_by_guid.side_effect = lambda guid, **k: {
        "elementHeader": {"guid": guid, "type": {"typeName": type_name}}, "properties": {"qualifiedName": f"held::{guid}"}}
    return s


def _element(guid, type_name="DataFolder", **props):
    return {"elementGUID": guid, "type": {"typeName": type_name, "superTypeNames": ["FileFolder", "DataAsset"]},
            "elementProperties": {"propertiesAsStrings": props}}


@pytest.mark.parametrize("prefix, name, location", [
    ("warehouse/sales/", "warehouse/sales", "s3://acme/warehouse/sales"), ("/warehouse/sales", "warehouse/sales", "s3://acme/warehouse/sales"),
    ("", "/", "s3://acme"), ("/", "/", "s3://acme")])
def test_a_new_bucket_is_made_with_the_names_lineage_uses(prefix, name, location):
    s, reg = _surveyor(), Registry()
    out = s.attach_root_folder(_fs(prefix=prefix), registry=reg)
    assert (out["guid"], out["created"], out["matched"], out["type_name"]) == (NEW, True, True, "DataFolder")
    (technology, template, values), kw = s._automated_curation.create_element_from_generic_template.call_args
    assert (technology, template) == ("Amazon S3 Folder", "edfff2d9-3b4a-4908-8cd1-193dce4069b1")
    assert (values["namespacePath"], values["resourceName"], values["directoryPathName"]) == ("s3://acme", name, location)
    assert values["displayName"] == "Lake" and kw == {"is_own_anchor": True}
    s._automated_curation.create_folder_element_from_template.assert_not_called()
    assert reg.cached == {"lake": NEW}


def test_no_key_and_no_endpoint_is_sent():
    s = _surveyor()
    s.attach_root_folder(_fs(), registry=Registry())
    assert "store-a" not in str(s._automated_curation.create_element_from_generic_template.call_args)


@pytest.mark.parametrize("by_name, found", [
    ({"Amazon S3 Folder::s3://acme::warehouse/sales": OLD}, {}),
    ({"FileFolder::lake:s3://acme/warehouse/sales": OLD}, {}),                                    # attached before the template
    ({}, {"s3://acme/warehouse/sales": [_element(OLD, "FileFolder", pathName="s3://acme/warehouse/sales")]}),
    ({}, {"warehouse/sales": [_element(NEW, resourceName="warehouse/sales", namespacePath="s3://other"),
                              _element(OLD, resourceName="warehouse/sales", namespacePath="s3://acme")]})])   # from a lineage event
def test_an_entry_already_there_is_used_and_none_is_added(by_name, found):
    s = _surveyor(by_name, found)
    s._metadata_expert.get_metadata_element_by_unique_name.side_effect = (
        lambda name, **k: _element(by_name[name]) if name in by_name else MISS)
    out = s.attach_root_folder(_fs(), registry=Registry())
    assert (out["guid"], out["created"]) == (OLD, False)
    s._automated_curation.create_element_from_generic_template.assert_not_called()


LINEAGE_FILE = _element(OLD, "DataFile", resourceName="warehouse/sales", namespacePath="s3://acme",
                        qualifiedName="DataFile::s3://acme::warehouse/sales")
LINEAGE_FILE["type"]["superTypeNames"] = ["DataAsset", "Asset"]


def _with_lineage_file(entry=LINEAGE_FILE):
    """Egeria as its lineage cataloguer leaves it for a folder under a bucket: a DataFile, seen only by a look-up of any asset."""
    s = _surveyor()
    s._metadata_expert.find_metadata_elements_with_string.side_effect = lambda *a, **k: (
        [entry] if k["search_string"] == "warehouse/sales" and k["metadata_element_type"] == "Asset" else MISS)
    s._asset_maker.get_asset_by_guid.side_effect = lambda guid, **k: {
        "elementHeader": {"guid": guid, "type": {"typeName": entry["type"]["typeName"] if guid == OLD else "DataFolder"}},
        "properties": {"qualifiedName": f"held::{guid}"}}
    return s


@pytest.mark.parametrize("kind, what", [("DataFile", "as a file."), ("Topic", "as a Topic.")])
def test_a_folder_lineage_listed_as_a_file_gets_a_folder_entry_and_says_so_once(kind, what):
    s, reg = _with_lineage_file({**LINEAGE_FILE, "type": {**LINEAGE_FILE["type"], "typeName": kind}}), Registry()
    out = s.attach_root_folder(_fs(), registry=reg)
    assert (out["guid"], out["created"], out["type_name"]) == (NEW, True, "DataFolder")
    assert what in out["note"] and "A steward can decide" in out["note"]
    for client in (s._asset_maker, s._metadata_expert):                  # the other entry is read, and nothing else
        assert not [c for c in client.mock_calls if c[0].startswith(("update", "delete", "archive", "link", "create"))]
    assert s.attach_root_folder(_fs(guid=NEW), registry=reg)["note"] == ""


def test_a_folder_with_no_other_entry_says_nothing():
    assert _surveyor().attach_root_folder(_fs(), registry=Registry())["note"] == ""


def test_nothing_is_made_when_the_look_for_another_entry_fails():
    s = _surveyor()

    def search(*a, **k):
        if k["metadata_element_type"] == "Asset":
            raise RuntimeError("Egeria is down")
        return MISS
    s._metadata_expert.find_metadata_elements_with_string.side_effect = search
    with pytest.raises(EgeriaFileSystemSurveyorError):
        s.attach_root_folder(_fs(), registry=Registry())
    s._automated_curation.create_element_from_generic_template.assert_not_called()


def test_the_folder_made_first_is_found_whatever_lineage_adds_later():
    s = _with_lineage_file()
    mine = "Amazon S3 Folder::s3://acme::warehouse/sales"
    s._metadata_expert.get_metadata_element_by_unique_name.side_effect = lambda name, **k: _element(NEW) if name == mine else MISS
    out = s.attach_root_folder(_fs(), registry=Registry())
    assert (out["guid"], out["created"], out["note"]) == (NEW, False, "")


@pytest.mark.parametrize("qualified_name, name", [
    ("DataFolder::s3://acme::/", "lake"),                       # a whole bucket, as lineage makes it
    ("Amazon S3 Folder::s3://acme::/", "lake"), ("FileFolder::first-name:s3://acme", "first-name")])   # ours, and one attached before
def test_a_whole_buckets_data_files_have_a_file_system_name(qualified_name, name):
    from resource_explorer.surveyors.filesystem.file_profiles import pyegeria_port_class

    surveyor = SimpleNamespace(_read_back_by_guid=lambda guid, **k: {"matched": True, "qualified_name": qualified_name})
    port = SimpleNamespace(_enter=lambda: None, _surveyor_for=lambda fs: surveyor)
    assert pyegeria_port_class().egeria_file_system_name(port, _fs(prefix="", guid=OLD)) == name


def test_a_whole_bucket_lineage_made_is_used():
    entry = _element(OLD, resourceName="/", namespacePath="s3://acme", qualifiedName="DataFolder::s3://acme::/")
    out = _surveyor(found={"/": [entry]}).attach_root_folder(_fs(prefix=""), registry=Registry())
    assert (out["guid"], out["created"], out["note"]) == (OLD, False, "")


def test_a_bucket_attached_before_keeps_its_entry():
    s = _surveyor(type_name="FileFolder")
    out = s.attach_root_folder(_fs(guid=OLD), registry=Registry())
    assert (out["guid"], out["created"], out["matched"], out["type_name"]) == (OLD, False, True, "FileFolder")
    s._metadata_expert.get_metadata_element_by_unique_name.assert_not_called()


def test_the_same_bucket_and_folder_on_another_server_is_refused_before_any_look_up():
    s = _surveyor({"Amazon S3 Folder::s3://acme::warehouse/sales": OLD})
    other = _fs("first", endpoint="https://store-b:9000", guid=OLD)
    with pytest.raises(EgeriaFileSystemSurveyorError, match="'First', which is on a different server"):
        s.attach_root_folder(_fs(), registry=Registry(other))
    s._metadata_expert.get_metadata_element_by_unique_name.assert_not_called()
    s._metadata_expert.find_metadata_elements_with_string.assert_not_called()
    s._automated_curation.create_element_from_generic_template.assert_not_called()
    with pytest.raises(EgeriaFileSystemSurveyorError, match="different server"):
        s._find_root_folder(_fs(), Registry(other))           # and a survey report does not go to the other's entry either


@pytest.mark.parametrize("other", [
    _fs("first", prefix="warehouse/returns/", endpoint="https://store-b:9000", guid=OLD),     # another folder of it
    _fs("first", bucket="other", endpoint="https://store-b:9000", guid=OLD),
    _fs("first", endpoint="http://store-a:9000/", guid=OLD),                                   # the same server
    _fs("first", endpoint="https://store-b:9000"),                                             # not in Egeria
    SimpleNamespace(slug="disk", protocol="local", egeria_asset_guid=OLD, display_name="Disk")])
def test_nothing_else_is_refused(other):
    assert _surveyor().attach_root_folder(_fs(), registry=Registry(other))["created"] is True


def test_amazons_own_endpoints_are_one_store():
    stores = {S3Settings(bucket="b", endpoint_url=u).store for u in (
        "", "https://s3.amazonaws.com", "https://s3.eu-west-1.amazonaws.com/")}
    assert stores == {""} and S3Settings(bucket="b", endpoint_url="HTTP://Store-A:9000/").store == "store-a:9000"


def test_an_egeria_without_the_template_says_what_it_needs_and_makes_nothing():
    s = _surveyor()
    s._automated_curation.create_element_from_generic_template.side_effect = RuntimeError("needs Egeria 6.4+. Nothing was created.")
    reg = Registry()
    with pytest.raises(EgeriaFileSystemSurveyorError, match="needs Egeria 6.4"):
        s.attach_root_folder(_fs(), registry=reg)
    s._automated_curation.create_folder_element_from_template.assert_not_called()
    assert reg.cached == {}


def test_a_request_names_the_entry_egeria_holds():
    s = _surveyor()
    assert s._root_folder_name(_fs(), OLD) == f"held::{OLD}"
    s._asset_maker.get_asset_by_guid.side_effect = RuntimeError("Egeria is down")
    with pytest.raises(EgeriaFileSystemSurveyorError, match="could not be read"):
        s._root_folder_name(_fs(), OLD)                          # never a guessed name
    assert EgeriaFileSystemSurveyor.s3_folder_qualified_name(S3Settings(bucket="acme")) == "Amazon S3 Folder::s3://acme::/"
