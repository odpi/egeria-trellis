"""The login that goes with an owner in Egeria: which owners written earlier get one, on what evidence
(`owner_logins.missing_login`), what Publish does when it meets one (`egeria_identity`, the catalogue gateway)."""
from __future__ import annotations

import pytest

import resource_explorer.catalogue_gateway as gw
import resource_explorer.egeria_identity as ident
from resource_explorer import owner_logins as ol
from resource_explorer.egeria_actors import OwnershipShape
from resource_explorer.registry import Project, ProjectRegistry

DANA = {"owner": "Person::dana", "ownerTypeName": "Person", "ownerPropertyName": "qualifiedName"}
TEAM = {"owner": "Data Team", "ownerTypeName": "UserIdentity", "ownerPropertyName": "userId"}
DANA_ID = {**TEAM, "owner": "dana"}


def element(ownership=None, *, asked_by="", guid="g1", name="thing"):
    pvm = {"displayName": {"primitiveValue": name}}
    if asked_by:
        pvm["additionalProperties"] = {"mapValues": {"propertyValueMap": {"requestedBy": {"primitiveValue": asked_by}}}}
    el = {"elementGUID": guid, "elementProperties": {"propertyValueMap": pvm}, "classifications": []}
    if ownership is not None:
        el["classifications"] = [{"classificationName": "Ownership", "classificationProperties": {"propertyValueMap": {
            k: ({"arrayCount": len(v), "arrayValues": {"propertiesAsStrings": {str(i): x for i, x in enumerate(v)}}}
                if isinstance(v, list) else {"primitiveValue": v}) for k, v in ownership.items()}}}]
    return el


class Egeria:
    """Both clients in one, over elements it really changes."""

    def __init__(self, *elements):
        self.elements = {e["elementGUID"]: e for e in elements}
        self.written: list[tuple[str, dict]] = []
        self.refuse = False

    def get_metadata_element_by_guid(self, guid, *a, **k):
        return self.elements[guid]

    def add_ownership_to_element(self, guid, body):
        if self.refuse:
            raise RuntimeError("403 not authorized")
        props = {k: v for k, v in body["properties"].items() if k != "class"}
        self.written.append((guid, props))
        self.elements[guid]["classifications"] = element(props)["classifications"]


@pytest.fixture(autouse=True)
def people(monkeypatch):
    """dana has a profile, erin only a user identity, frank only an account; nobody else has a login."""
    shapes = {"dana": OwnershipShape(*DANA.values(), "profile", known=True),
              "erin": OwnershipShape("erin", "UserIdentity", "userId", "userId", known=True),
              "gone": OwnershipShape("gone", "UserIdentity", "userId", "userId", "profile lookup failed: 500")}
    monkeypatch.setattr("resource_explorer.egeria_actors.ownership_for_person", lambda user_id, client=None:
                        shapes.get(user_id) or OwnershipShape(user_id, "UserIdentity", "userId", "userId"))
    monkeypatch.setattr("resource_explorer.zone_access.EgeriaAccessReader.account",
                        lambda self, user_id: {"userId": "frank"} if user_id == "frank" else None)


@pytest.fixture
def egeria(monkeypatch):
    def make(*elements):
        e = Egeria(*elements)
        monkeypatch.setattr(ident, "_metadata_client", lambda identity=None: e)
        monkeypatch.setattr(ident, "classification_client", lambda identity=None: e)
        return e
    return make


# ── which login goes with an owner ───────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("typed,publisher,login", [
    ("erin", "dana", "erin"), ("dana", "erin", "dana"), ("frank", "dana", "frank"),      # a login, however known
    ("Data Team", "dana", "dana"), ("Dana Smith", "erin", "erin"),                       # not one: the publisher's
    ("erin", "", "erin"), ("kim", "kim", "kim")])                                        # the publisher signed in with it
def test_the_login_of_a_typed_owner(typed, publisher, login):
    assert ol.login_for(typed, publisher) == login


def test_with_no_login_at_all_there_is_no_owner_to_write():
    with pytest.raises(ol.NoLoginKnown):
        ol.login_for("Data Team", "")


def test_a_failed_lookup_is_not_a_no():
    with pytest.raises(ol.LoginUnreadable):
        ol.login_for("gone", "dana")


# ── the evidence that RE wrote an owner ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("el,kw,login,why", [
    (element(DANA, asked_by="dana"), {}, "dana", ol.BY_REQUESTED_BY),
    (element(DANA_ID, asked_by="dana"), {}, "dana", ol.BY_REQUESTED_BY),               # from before the profile
    (element(DANA), {"written": DANA, "written_by": "dana"}, "dana", ol.BY_RECORD),
    (element(TEAM), {"written": TEAM, "written_by": "dana"}, "dana", ol.BY_RECORD),
    (element({**TEAM, "owner": "erin"}), {"written": {**TEAM, "owner": "erin"}, "written_by": "dana"}, "erin", ol.BY_RECORD),
    (element(DANA), {"published_by": ["erin", "dana"]}, "dana", ol.BY_PUBLISHER),
    # not changed
    (element(), {}, "", ol.NO_OWNER),
    (element(DANA), {}, "", ol.NO_EVIDENCE),
    (element(TEAM, asked_by="dana"), {}, "", ol.NO_EVIDENCE),                          # another owner than who asked
    (element(DANA, asked_by="erin"), {"published_by": ["erin"]}, "", ol.NO_EVIDENCE),
    (element({**DANA, "ownerTypeName": "Team"}, asked_by="dana"), {}, "", ol.NO_EVIDENCE),
    (element({**DANA, "userIds": ["erin"]}, asked_by="dana"), {}, "", ol.HAS_LOGINS),
    (element({**DANA, "userIds": []}, asked_by="dana"), {}, "", ol.EMPTY_LIST),
    (element(DANA, asked_by="dana"), {"written": TEAM, "written_by": "dana"}, "", ol.CHANGED_SINCE),
    (element(DANA), {"written": {**DANA, "userIds": ["dana"]}, "written_by": "dana"}, "", ol.CHANGED_SINCE),
    (element(TEAM), {"written": TEAM, "written_by": ""}, "", ol.NO_LOGIN_FOR_RECORD)])
def test_only_an_owner_re_can_show_it_wrote_gets_a_login(el, kw, login, why):
    found = ol.missing_login(el, **kw)
    assert (found.login, found.evidence or found.reason) == (login, why)


def test_a_profile_that_cannot_be_read_is_not_evidence_either_way():
    with pytest.raises(ol.LoginUnreadable):
        ol.missing_login(element(DANA, asked_by="gone"))


def test_two_owners_are_left_alone():
    el = element(DANA, asked_by="dana")
    el["classifications"] *= 2
    with pytest.raises(gw.GatewayError, match="more than one owner"):
        ol.missing_login(el)


# ── Publish ──────────────────────────────────────────────────────────────────────────────────────────────

def test_a_new_owner_is_written_with_their_login(egeria):
    e = egeria(element())
    out = ident.stamp_published("g1", "dana", zones=[])
    assert out["ownership_outcome"] == "set" and e.written == [("g1", {**DANA, "userIds": ["dana"]})]


def test_with_nobody_to_name_no_owner_is_written_and_it_says_so(egeria):
    e = egeria(element())
    out = ident.stamp_published("g1", "", zones=[])
    assert e.written == [] and out["ownership"] is False
    assert ident.ownership_words(out) == "no login is known, so no owner was recorded"
    assert ident.stamp_on_behalf("g1", ident.OnBehalf("", "")) == ol.NO_LOGIN_KNOWN
    from resource_explorer.surveyors.egeria_publisher import governance_summary
    assert "⚠ no login is known, so no owner was recorded on 1 of 1 element(s)" in governance_summary({"g1": out})


@pytest.mark.parametrize("publisher", ["dana", "erin"])
def test_publishing_again_adds_the_login_of_the_owner_whoever_publishes(egeria, publisher):
    e = egeria(element(DANA, asked_by="dana"))
    out = ident.stamp_published("g1", publisher, zones=[])
    assert out["ownership_outcome"] == "login_added" and e.written == [("g1", {**DANA, "userIds": ["dana"]})]
    assert ident.stamp_published("g1", publisher, zones=[])["ownership_outcome"] == "kept" and len(e.written) == 1


def test_somebody_elses_owner_is_kept_as_it_is(egeria):
    e = egeria(element(DANA))
    assert ident.stamp_published("g1", "dana", zones=[])["ownership_outcome"] == "kept" and e.written == []


def test_a_login_that_egeria_refuses_leaves_the_owner_kept(egeria):
    e = egeria(element(DANA, asked_by="dana"))
    e.refuse = True
    out = ident._set_ownership("g1", "dana")
    assert out[0] == "kept" and "its login could not be added (RuntimeError: 403" in out[1]
    assert ident.add_owner_login("g1") == ""


def test_an_element_that_is_already_there_gets_a_login_but_never_an_owner(egeria):
    """What a component, blueprint or port that was published before gets (`add_owner_login`)."""
    e = egeria(element(DANA, asked_by="dana"), element(guid="g2"))
    assert ident.add_owner_login("g1") == ol.LOGIN_ADDED
    assert ident.add_owner_login("g2") == "" and [g for g, _ in e.written] == ["g1"]


def test_a_publish_with_nobody_signed_in_is_not_failed_by_the_login(egeria):
    from resource_explorer.egeria_clients import NoCallerIdentity

    def nobody():
        raise NoCallerIdentity()
    e = egeria(element(DANA, asked_by="dana"))
    assert ident.add_owner_login("g1", identity_from=nobody) == "" and e.written == []


def test_a_repository_rests_on_res_own_record_of_who_published_it(egeria, tmp_path):
    from resource_explorer.surveyors.egeria_publisher import EgeriaPublisher

    registry = ProjectRegistry(db_path=str(tmp_path / "r.db"))
    registry.add(Project(slug="p", display_name="P", github_url="https://github.com/x/p", description=""))
    e = egeria(element(DANA), element(DANA, guid="report"))
    pub = EgeriaPublisher(platform_url="https://egeria.invalid", registry=registry,
                          identity=ident.EgeriaIdentity(user_id="erin", token="t", kind="caller"))
    pub._publishing_slug = "p"
    pub._stamp_governance("g1", produced=False)
    assert e.written == []                                               # no record yet
    registry.append_catalogue_commit_proof("p", proof="report_published", node_kind="repo_report", element_guid="r",
                                           target_guid="g1", recorded_by="dana")
    pub._stamp_governance("g1", produced=False)
    pub._stamp_governance("report")                                      # the row names another report
    assert e.written == [("g1", {**DANA, "userIds": ["dana"]})]
    registry.append_catalogue_commit_proof("p", proof="report_published", node_kind="repo_report",
                                           element_guid="report", target_guid="g1", recorded_by="dana")
    pub._stamp_governance("report")
    assert [g for g, _ in e.written] == ["g1", "report"]


def test_a_kept_owner_on_a_database_gets_its_login_and_keeps_its_name(egeria):
    e = egeria(element(DANA, asked_by="dana"))
    g = gw.PyegeriaCatalogueGateway(view_server="v", platform_url="https://localhost:9443")
    g._clients = {"MetadataExpert": e, "ClassificationExplorer": e}
    assert g.set_owner("g1", "Data Team", publisher="erin") == (
        "kept", "the owner already recorded in Egeria was kept · the owner's login was added · not changed to Data Team")
    assert e.written == [("g1", {**DANA, "userIds": ["dana"]})]
    assert g.add_owner_login("g1") == ""


def test_a_typed_owner_with_no_login_known_writes_none(egeria):
    e = egeria(element())
    g = gw.PyegeriaCatalogueGateway(view_server="v", platform_url="https://localhost:9443")
    g._clients = {"MetadataExpert": e, "ClassificationExplorer": e}
    assert g.set_owner("g1", "Data Team") == ("no_login", ol.NO_LOGIN_KNOWN) and e.written == []
