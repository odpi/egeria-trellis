"""Publish keeps the owner already recorded in Egeria, writes one only where there is none, and writes none when the
owner cannot be read. The two writers: `egeria_identity._set_ownership` and `catalogue_gateway.set_owner`."""
from __future__ import annotations

import pytest

import resource_explorer.catalogue_gateway as gw
import resource_explorer.egeria_identity as ident
from resource_explorer.surveyors.egeria_publisher import EgeriaPublisher, governance_summary


def _element(ownership=None, *, in_header=False):
    el = {"class": "OpenMetadataElement", "elementGUID": "g1", "type": {"typeName": "SourceControlLibrary"}}
    if ownership is not None and in_header:
        el["elementHeader"] = {"guid": "g1", "ownership": ownership}
    elif ownership is not None:
        el["classifications"] = [ownership]
    return el


def _owned(name="Jules"):
    return {"classificationName": "Ownership", "classificationProperties": {"propertyValueMap": {
        "owner": {"class": "PrimitiveTypePropertyValue", "primitiveValue": name}}}}


#: every way Egeria may already record an owner, one that names nobody included
RECORDED = {
    "in the list": _element(_owned()),
    "in the 6.2 header field": _element({"type": {"typeName": "Ownership"}, "classificationName": "Ownership",
                                         "classificationProperties": {"owner": "Jules"}}, in_header=True),
    "no name on it": _element({"classificationName": "Ownership", "classificationProperties": {
        "propertyValueMap": {"ownerTypeName": {"primitiveValue": "Team"}}}}),
    "no properties": _element({"classificationName": "Ownership"}),
}
#: every answer that does not tell whether there is one
UNREADABLE = {
    "the read fails": RuntimeError("500"),
    "no element": None,
    "a sentence": "No elements found",
    "not an element": {"class": "GUIDResponse"},
    "an unreadable header field": {"elementGUID": "g1", "elementHeader": {"ownership": "Jules"}},
}


class _Egeria:
    """Both clients in one: answers the read, records the writes."""

    def __init__(self, answer):
        self.answer, self.written = answer, []

    def get_metadata_element_by_guid(self, guid, *a, **k):
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def add_ownership_to_element(self, guid, body):
        self.written.append((guid, body["properties"]["owner"]))


@pytest.fixture
def egeria(monkeypatch):
    from resource_explorer.egeria_actors import OwnershipShape

    def make(answer):
        e = _Egeria(answer)
        monkeypatch.setattr(ident, "_metadata_client", lambda identity=None: e)
        monkeypatch.setattr(ident, "classification_client", lambda identity=None: e)
        monkeypatch.setattr("resource_explorer.egeria_actors.ownership_for_person",
                            lambda user_id, client=None: OwnershipShape(user_id, "UserIdentity", "userId", "userId"))
        return e
    return make


def _repo_publish_stamp():
    """What `publish()` does to the repository element itself (`produced=False`)."""
    pub = EgeriaPublisher(platform_url="https://egeria.invalid", identity=ident.EgeriaIdentity(
        user_id="dana", token="t", kind="caller"))
    pub._stamp_governance("g1", produced=False)
    return pub.last_governance


def _gateway(e):
    g = gw.PyegeriaCatalogueGateway(view_server="v", platform_url="https://localhost:9443")
    g._clients = {"MetadataExpert": e, "ClassificationExplorer": e}
    return g


@pytest.mark.parametrize("answer", RECORDED.values(), ids=RECORDED)
def test_a_repository_keeps_its_recorded_owner_and_the_summary_says_so(egeria, answer):
    e = egeria(answer)
    outcome = _repo_publish_stamp()
    assert e.written == []
    text = governance_summary(outcome)
    assert "the owner already recorded in Egeria was kept on 1 element(s)" in text
    assert "Ownership set" not in text and "⚠" not in text


@pytest.mark.parametrize("answer", UNREADABLE.values(), ids=UNREADABLE)
def test_a_repository_whose_owner_cannot_be_read_gets_none_and_the_summary_says_so(egeria, answer):
    e = egeria(answer)
    outcome = _repo_publish_stamp()
    assert e.written == [] and outcome["g1"]["ownership"] is False
    text = governance_summary(outcome)
    assert "⚠ the owner in Egeria could not be read on 1 of 1 element(s), so none was written" in text
    assert "unowned" not in text and "Ownership set" not in text


def test_a_repository_with_no_owner_gets_the_publisher_as_before(egeria):
    e = egeria(_element())
    outcome = _repo_publish_stamp()
    assert e.written == [("g1", "dana")]
    assert "Ownership set on 1 element(s)" in governance_summary(outcome)


def test_a_new_report_and_a_kept_repository_are_counted_apart():
    text = governance_summary({"report": {"ownership": True, "ownership_outcome": "set"},
                               "repo": {"ownership": True, "ownership_outcome": "kept"}})
    assert "Ownership set on 1 element(s); the owner already recorded in Egeria was kept on 1 element(s)" in text


@pytest.mark.parametrize("person", [False, True])
@pytest.mark.parametrize("answer", RECORDED.values(), ids=RECORDED)
def test_a_database_keeps_its_recorded_owner(egeria, answer, person):
    e = egeria(answer)
    assert _gateway(e).set_owner("g1", "Dana", person=person) == (
        "kept", "the owner already recorded in Egeria was kept · not changed to Dana")
    assert e.written == []


@pytest.mark.parametrize("answer", UNREADABLE.values(), ids=UNREADABLE)
def test_a_database_whose_owner_cannot_be_read_gets_none(egeria, answer):
    e = egeria(answer)
    with pytest.raises(gw.GatewayError, match="the owner in Egeria could not be read, so none was written"):
        _gateway(e).set_owner("g1", "Dana")
    assert e.written == []


def test_a_database_with_no_owner_gets_the_entered_one_as_before(egeria):
    e = egeria(_element())
    assert _gateway(e).set_owner("g1", "Dana", publisher="dana") == ("set", "Ownership set to Dana")
    assert e.written == [("g1", "Dana")]


@pytest.mark.parametrize("answer,ok,written", [
    (_element(), True, 1), (RECORDED["in the list"], True, 0), (UNREADABLE["the read fails"], False, 0)])
def test_the_other_callers_follow_the_same_rule(egeria, answer, ok, written):
    """`set_ownership_reason` is what blueprints and ports use (through `stamp_on_behalf`)."""
    e = egeria(answer)
    landed, reason = ident.set_ownership_reason("g1", "dana")
    assert (landed, len(e.written)) == (ok, written)
    assert ok or "could not be read, so none was written" in reason


@pytest.mark.parametrize("governance,words", [
    ({"ownership": True, "ownership_outcome": "set"}, ""),
    ({"ownership": True, "ownership_outcome": "kept"}, "the owner already recorded in Egeria was kept"),
    ({"ownership": False, "ownership_outcome": "not_read"},
     "the owner in Egeria could not be read, so none was written"),
    ({"ownership": True, "ownership_outcome": "login_added"}, "the owner's login was added"),
    ({"ownership": False, "ownership_outcome": "no_login"}, "no login is known, so no owner was recorded"),
    ({"ownership": False, "ownership_outcome": "failed"}, "Ownership was not recorded"),
    ({"ownership": False}, "Ownership was not recorded"), ({}, "Ownership was not recorded")])
def test_the_words_a_survey_report_uses(governance, words):
    assert ident.ownership_words(governance) == words


@pytest.mark.parametrize("stamped,words", [
    ({"ownership": True, "ownership_outcome": "set"}, ""),
    ({"ownership": True, "ownership_outcome": "kept"}, " · the owner already recorded in Egeria was kept"),
    ({"ownership": False, "ownership_outcome": "not_read"},
     " · the owner in Egeria could not be read, so none was written")])
def test_a_repositorys_publish_step_says_what_happened_to_the_owner(tmp_path, monkeypatch, stamped, words):
    from types import SimpleNamespace

    from resource_explorer import repo_publish
    from resource_explorer.curate_plan import Curations
    from resource_explorer.registry import Project, ProjectRegistry
    from resource_explorer.surveyors import survey_snapshot
    from resource_explorer.workflows.curate_commit import STEPS, execute_curation

    registry = ProjectRegistry(db_path=str(tmp_path / "t.db"))
    registry.add(Project(slug="p", display_name="P", github_url="https://github.com/x/p", description=""))
    publisher = SimpleNamespace(last_governance={"asset": stamped, "report": {"ownership": True}})
    monkeypatch.setattr(repo_publish, "resolve_project_context", lambda *a: object())
    monkeypatch.setattr(survey_snapshot, "latest", lambda *a: object())
    monkeypatch.setattr(repo_publish, "publish_snapshot", lambda *a, **k: {
        "ok": True, "read_back": True, "reused": False, "surveyed_at": "2026-12-28T00:00:00", "asset_guid": "asset",
        "report_guid": "report", "annotation_count": 3, "owner_words": repo_publish._owner_words(publisher, "asset")})
    cid = Curations(registry).create("repo", "p", author="dana", selection={}, manifest={}, steps=list(STEPS))["id"]
    execute_curation(registry, cid)
    step = next(s for s in Curations(registry).get(cid)["steps"] if s["name"] == "publish_asset")
    assert step["state"] == "done" and step["detail"].endswith(f"3 annotations linked{words}")
