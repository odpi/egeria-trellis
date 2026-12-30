"""RE's access check follows Egeria 6.4's access rules (egeria 6d86090ac4, OpenMetadataAccessSecurityConnector.java and
OpenMetadataAPIGenericHandler.java). The real check runs over a fake of the two pyegeria clients (`zone_fakes`).

For every kind of resource that uses the check: who owns an element, which one permission a change needs, that READ is
needed as well, what a link asks of each end, and which zones and owners govern an anchored element.
"""
from __future__ import annotations

import pytest

from resource_explorer import zone_access as za
from resource_explorer.registry import Project, ProjectRegistry
from tests.zone_fakes import element, install

ME = "test-caller"
OTHER = "someone-else"
ZONE = "lake"
#: Everyone reads; only the owner (or the lake's own team) changes. Neither ATTACH_TO nor any other list.
LAKE = {"READ": ["allUsers"], "DEFAULT": ["lakeTeam", "instanceOwner"]}


@pytest.fixture
def registry(tmp_path):
    r = ProjectRegistry(db_path=str(tmp_path / "r64.db"))
    assert str(tmp_path) in r.database_url                                    # never the shared registry
    r.add(Project(slug="p", display_name="P", github_url="https://github.com/x/p", description=""))
    return r


@pytest.fixture
def access(monkeypatch, signed_in_caller):
    monkeypatch.delenv("RE_ZONE_RULE", raising=False)
    fake = install(monkeypatch)
    fake.controls[ZONE] = {"associatedSecurityList": LAKE}
    return fake


def _with_ownership(el: dict, **props) -> dict:
    """`el` with an Ownership carrying only these text properties (no userIds)."""
    el["classifications"].append({"classificationName": "Ownership", "classificationProperties": {
        "propertyValueMap": {k: {"primitiveValue": v} for k, v in props.items()}}})
    return el


def _record_on_anchors(el: dict, *, zones=None, users=None, owner="") -> dict:
    """What Egeria records about the anchor in `el`'s Anchors classification."""
    pvm = next(c for c in el["classifications"] if c["classificationName"] == "Anchors")[
        "classificationProperties"]["propertyValueMap"]
    for name, values in (("zoneMembership", zones), ("userIds", users)):
        if values is not None:
            pvm[name] = {"arrayCount": len(values), **({"arrayValues": {"propertiesAsStrings": {
                str(i): v for i, v in enumerate(values)}}} if values else {})}
    if owner:
        pvm["owner"] = {"primitiveValue": owner}
    return el


def _may(registry, operation, guid="g", kind="repo", **kw):
    from resource_explorer.workflows.curate import curation_access

    return curation_access(registry, kind, "p", "", element_guid=guid, operations=(operation,), **kw)


# ── who owns an element ──────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("kind", ["repo", "database", "filesystem"])
def test_an_element_with_no_ownership_has_no_owner(registry, access, kind):
    access.elements["g"] = element("g", [ZONE])
    d = _may(registry, "UPDATE_PROPERTIES", kind=kind)
    assert not d.allowed and d.reason == f"zone {ZONE} does not grant {ME} update in Egeria"
    assert _may(registry, "READ", kind=kind).allowed


@pytest.mark.parametrize("kind", ["repo", "database", "filesystem"])
def test_an_ownership_that_names_no_logins_makes_everyone_an_owner(registry, access, kind):
    access.elements["g"] = _with_ownership(element("g", [ZONE]), owner="Team A")
    assert _may(registry, "UPDATE_PROPERTIES", kind=kind).allowed


@pytest.mark.parametrize("owners,allowed", [([ME], True), ([OTHER], False), ([OTHER, ME], True)])
def test_an_ownership_that_names_logins_makes_them_the_owners(registry, access, owners, allowed):
    access.elements["g"] = element("g", [ZONE], owners=owners)
    assert _may(registry, "UPDATE_PROPERTIES").allowed is allowed


def test_a_new_element_has_no_owner_yet(registry, access):
    d = _may(registry, "CREATE", guid="", creation_zones=[ZONE])
    assert not d.allowed and "create" in d.reason


# ── one permission for each change, and READ ─────────────────────────────────────────────────────────────

ONE_EACH = ["UPDATE_PROPERTIES", "UPDATE_STATUS", "CLASSIFY", "DECLASSIFY", "PUBLISH", "ATTACH", "ATTACH_TO", "DETACH",
            "DELETE", "ADD_FEEDBACK", "DELETE_FEEDBACK"]


@pytest.mark.parametrize("operation", ONE_EACH)
def test_each_change_needs_its_own_permission_and_read(registry, access, operation):
    access.elements["g"] = element("g", [ZONE], owners=[OTHER])
    control = lambda **lists: access.controls.__setitem__(ZONE, {"associatedSecurityList": lists})  # noqa: E731
    control(READ=[ME], **{operation: [ME]}, DEFAULT=["lakeTeam"])
    assert _may(registry, operation).allowed
    control(READ=["lakeTeam"], **{operation: [ME]}, DEFAULT=["lakeTeam"])
    d = _may(registry, operation)
    assert not d.allowed and d.reason == f"zone {ZONE} does not grant {ME} read in Egeria"
    control(READ=[ME], **{operation: ["lakeTeam"]}, DEFAULT=[ME])
    assert not _may(registry, operation).allowed


# ── linking ──────────────────────────────────────────────────────────────────────────────────────────────

def test_who_may_read_may_link_to_it_unless_the_zone_says_otherwise(registry, access):
    access.elements["g"] = element("g", [ZONE], owners=[OTHER])
    assert _may(registry, "ATTACH_TO").allowed                      # no ATTACH_TO list: READ's
    assert not _may(registry, "ATTACH").allowed                     # changing it is another matter
    access.controls[ZONE] = {"associatedSecurityList": {**LAKE, "ATTACH_TO": ["lakeTeam"]}}
    d = _may(registry, "ATTACH_TO")
    assert not d.allowed and d.reason == f"zone {ZONE} does not grant {ME} link to in Egeria"
    access.controls[ZONE] = {"associatedSecurityList": {"DEFAULT": [ME]}}
    assert _may(registry, "ATTACH_TO").allowed                      # neither: DEFAULT


def test_a_reader_may_put_a_resource_in_their_own_collection_but_not_in_someone_elses(registry, access):
    from resource_explorer.workflows import egeria_work_access as ewa

    access.elements["member"] = element("member", [ZONE], owners=[OTHER])
    access.elements["mine"] = element("mine")                       # in no zone
    access.elements["theirs"] = element("theirs", [ZONE], owners=[OTHER])
    link = lambda c: ewa.writes_access(registry, [ewa.collection_write(c), ewa.member_write("member")])  # noqa: E731
    unlink = lambda c: ewa.writes_access(registry, [ewa.collection_detach_write(c),  # noqa: E731
                                                    ewa.member_detach_write("member")])
    assert link("mine").allowed and unlink("mine").allowed
    assert not link("theirs").allowed and not unlink("theirs").allowed


# ── anchored elements ────────────────────────────────────────────────────────────────────────────────────

def test_adding_and_removing_a_member_ask_the_anchor(registry, access):
    access.elements["db"] = element("db", [ZONE], owners=[OTHER])
    access.elements["schema"] = element("schema", anchor="db")
    allow = lambda **lists: access.controls.__setitem__(  # noqa: E731
        ZONE, {"associatedSecurityList": {"READ": ["allUsers"], "DEFAULT": ["lakeTeam"], **lists}})
    allow(CREATE=[ME], DELETE=[ME], DELETE_MEMBER=[ME], ADD_MEMBER=[ME])          # the old names grant nothing
    assert not _may(registry, "CREATE", guid="", anchor_guid="db").allowed
    assert not _may(registry, "DELETE", guid="schema").allowed
    allow(ADD_TO_ANCHOR=[ME], DELETE_FROM_ANCHOR=[ME])
    assert _may(registry, "CREATE", guid="", anchor_guid="db").allowed
    assert _may(registry, "DELETE", guid="schema").allowed


def test_a_member_is_governed_by_its_own_zones_when_it_has_any(registry, access):
    access.controls["open"] = {"associatedSecurityList": {"DEFAULT": ["allUsers"]}}
    access.elements["db"] = element("db", [ZONE], owners=[OTHER])
    access.elements["report"] = element("report", ["open"], anchor="db")
    d = _may(registry, "UPDATE_PROPERTIES", guid="report")
    assert d.allowed and d.zones == ("open",)
    access.elements["db"], access.elements["report"] = element("db", ["open"]), element("report", [ZONE], anchor="db")
    assert not _may(registry, "UPDATE_PROPERTIES", guid="report").allowed


def test_zones_and_owners_are_inherited_separately(registry, access):
    access.elements["db"] = element("db", owners=[ME])                             # an owner, no zone
    access.elements["report"] = element("report", [ZONE], anchor="db")             # a zone, no owner
    assert _may(registry, "CLASSIFY", guid="report").allowed
    access.elements["report"] = element("report", [ZONE], owners=[OTHER], anchor="db")
    assert not _may(registry, "CLASSIFY", guid="report").allowed


@pytest.mark.parametrize("users,owner,allowed", [([ME], "", True), ([OTHER], "", False), ([], "", True),
                                                 (None, "Team A", True), (None, "", False)])
def test_an_anchor_that_is_itself_anchored_passes_on_what_it_inherits(registry, access, users, owner, allowed):
    """server > database > schema: the server's zones and owners, as Egeria records them on the database's Anchors."""
    access.elements["db"] = _record_on_anchors(element("db", anchor="server"), zones=[ZONE], users=users, owner=owner)
    access.elements["schema"] = element("schema", anchor="db")
    d = _may(registry, "CLASSIFY", guid="schema")
    assert d.zones == (ZONE,) and d.allowed is allowed
    assert _may(registry, "CLASSIFY", guid="", anchor_guid="db").allowed is allowed


def test_an_own_anchor_that_records_its_zones_and_owner_is_still_readable():
    """Egeria 6.4 records an anchor's own zones and ownership in its Anchors too, with no anchorGUID."""
    el = {"elementGUID": "g", "elementHeader": {"anchor": {"classificationName": "Anchors", "classificationProperties": {
        "class": "AnchorsProperties", "typeName": "Anchors", "anchorTypeName": "Database", "zoneMembership": [ZONE],
        "owner": "Team A", "ownerTypeName": "UserIdentity", "ownerPropertyName": "userId", "userIds": [ME]}}}}
    assert za.element_facts(el, "g").anchor == ""


def test_with_nobody_to_judge_the_zones_in_use_are_the_ones_that_govern(registry, access):
    from resource_explorer.workflows.curate import zones_in_use

    access.elements["db"] = _record_on_anchors(element("db", anchor="server"), zones=[ZONE])
    access.elements["schema"] = element("schema", anchor="db")
    assert zones_in_use(registry, "database", "p", element_guid="schema") == [ZONE]
