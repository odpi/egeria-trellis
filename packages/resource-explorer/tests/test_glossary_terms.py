"""Q-0087, the glossary terms suggested for columns: the step, a person's review, and what Publish sends for a database and for
a file system. The real senders run over stand-ins for the Egeria clients; nothing contacts Egeria."""
from __future__ import annotations

import copy
import json
from types import SimpleNamespace

import pytest

from resource_explorer import glossary_terms as gt
from resource_explorer import semantic_assignment as sa
from resource_explorer.surveyors.database.egeria_database_surveyor import EgeriaDatabaseSurveyor
from tests import test_dva_db_data_value_assignment as dva
from tests.fs_egeria_fake import FakeEgeria, install
from tests.test_dva_db_data_value_assignment import registry  # noqa: F401

SLUG, ME = dva.SLUG, "pat.example"
EMAIL, PHONE = "sales.customers.email › Term::Email", "sales.customers.phone › Term::Telephone"
COLUMN_QN = "PostgreSQL Relational Database Schema::dbhost:5432::shop.sales::customers::email"


# ── reading the glossary ────────────────────────────────────────────────────────────────────────────────────────

def _far(type_name, guid, relationship=None, **props):
    return {"relatedElement": {"elementHeader": {"guid": guid, "type": {"typeName": type_name}}, "properties": props},
            "relationshipProperties": relationship or {}}


def element(name, *, glossary="Sales words", qn="", **more):
    links = {k: more.pop(k) for k in ("semanticallyAssociatedDefinitions", "meaningForDataElements") if k in more}
    return {"elementHeader": {"guid": f"g-{name.lower()}"},
            "properties": {"displayName": name, "qualifiedName": qn or f"Term::{name}", **more},
            "memberOfCollections": [_far("Glossary", "gl", displayName=glossary), _far("Folder", "f", displayName="a folder")], **links}


class Manager:
    def __init__(self, *pages):
        self.pages, self.asked = list(pages), []

    def find_glossary_terms(self, **kw):
        self.asked.append(kw)
        page = self.pages.pop(0) if self.pages else "No elements found"
        if isinstance(page, Exception):
            raise page
        return page


def test_every_page_is_read_and_a_term_keeps_what_the_comparison_needs():
    m = Manager([element("Email", aliases=["e-mail"], abbreviation="EM",
                         semanticallyAssociatedDefinitions=[_far("DataClass", "dc-1"), _far("DataField", "x")],
                         meaningForDataElements=[_far("DataClass", "dc-2", {"termAssignmentStatus": "VALIDATED"}),
                                                 _far("DataClass", "dc-3", {"termAssignmentStatus": "DEPRECATED"}),
                                                 _far("RelationalColumn", "c", qualifiedName=COLUMN_QN)])], [element("Phone")])
    got = gt.read_terms(m)
    assert (got["available"], got["partial"], got["reason"]) == (True, False, "")
    assert [k["start_from"] for k in m.asked] == [0, 100, 200] and m.asked[0]["search_string"] == "*"
    email, phone = got["terms"]
    assert (email["aliases"], email["abbreviation"], email["glossaries"]) == (["e-mail"], "EM", ["Sales words"])
    assert email["class_guids"] == ["dc-1", "dc-2"] and email["columns"] == [COLUMN_QN] and phone["class_guids"] == []


def test_resource_explorers_own_words_drafts_and_deprecated_terms_are_left_out():
    got = gt.read_terms(Manager([element("Q1", glossary="User Questions"), element("Scouting", glossary="Funnel Stages"),
                                 element("Draft", contentStatus="DRAFT"), element("Old", contentStatus="DEPRECATED"),
                                 element("Live", contentStatus="ACTIVE"), element("Plain")]))
    assert [t["name"] for t in got["terms"]] == ["Live", "Plain"]


@pytest.mark.parametrize("pages, available, partial, terms", [
    ([RuntimeError("down")], False, False, 0), ([[element("Email")], RuntimeError("down")], True, True, 1), ([], True, False, 0),
    ([{"odd": 1}], False, False, 0)])
def test_a_read_that_stops_is_never_an_empty_glossary(pages, available, partial, terms):
    got = gt.read_terms(Manager(*pages))
    assert (got["available"], got["partial"], len(got["terms"])) == (available, partial, terms)
    assert bool(got["reason"]) is (partial or not available)


def test_a_page_egeria_emptied_by_filtering_is_not_the_end():
    got = gt.read_terms(Manager([], [], [element("Email")]))
    assert [t["name"] for t in got["terms"]] == ["Email"] and not got["partial"]


def test_too_many_emptied_pages_in_a_row_are_a_part_read_or_no_read(monkeypatch):
    monkeypatch.setattr(gt, "MAX_FILTERED_RUN", 2)
    got = gt.read_terms(Manager([element("Email")], [], [], [], [element("Phone")]))
    assert (got["available"], got["partial"], len(got["terms"])) == (True, True, 1) and "3 pages in a row" in got["reason"]
    assert gt.read_terms(Manager([], [], []))["available"] is False


def test_pyegerias_own_client_tells_an_emptied_page_from_the_end(monkeypatch):
    """The real client over stubbed HTTP answers: its record tells the two apart, whatever the call returns."""
    import httpx
    from pyegeria import GlossaryManager

    pages = [{"elements": []}, {"elements": [element("Email")]}, {}]

    async def answer(self, method, url, *a, **k):
        said = pages.pop(0) if "glossar" in url else {}                     # the constructor asks the platform who it is
        return httpx.Response(200, json=said, request=httpx.Request(method, url, json={}))
    monkeypatch.setattr(GlossaryManager, "_async_make_request", answer)
    got = gt.read_terms(GlossaryManager("view", "https://egeria.invalid", user_id="pat", user_pwd="x"))
    assert [t["name"] for t in got["terms"]] == ["Email"] and not got["partial"] and pages == []


def test_a_glossary_longer_than_the_limit_is_checked_in_part(monkeypatch):
    monkeypatch.setattr(gt, "MAX_PAGES", 1)
    got = gt.read_terms(Manager([element("Email")], [element("Phone")]))
    assert got["partial"] and got["reason"] == "only the first 1 terms were read"


# ── the step ────────────────────────────────────────────────────────────────────────────────────────────────────

def term(name, **more):
    return {"guid": f"g-{name.lower()}", "qualified_name": f"Term::{name}", "name": name, "aliases": [], "abbreviation": "", "status": "",
            "glossaries": ["Sales words"], "class_guids": [], "columns": [], **more}


def answer(*terms, **more):
    return {"available": True, "partial": False, "reason": "", "terms": list(terms), **more}


TERMS = (term("Email"), term("Telephone", class_guids=["dc-phone"]), term("Unrelated"))


@pytest.fixture
def db(registry):  # noqa: F811
    registry.write_detail_rows("database_tables", SLUG, dva.BATCH, rows=[
        {"schema_name": "sales", "table_name": "customers", "table_type": "BASE TABLE", "row_count": 5, "size_bytes": 1, "state": "measured"}])
    registry.write_detail_rows("database_columns", SLUG, dva.BATCH, rows=[
        {"schema_name": "sales", "table_name": "customers", "column_name": c, "ordinal_position": i, "data_type": "text", "base_type": "text",
         "is_nullable": 1, "is_primary_key": 0, "foreign_key_json": None, "description": "", "state": "measured"}
        for i, c in enumerate(("id", "email", "phone", "partial"), 1)])
    return registry


def suggest(reg, *terms, kind="database", slug=SLUG, **more):
    entity = reg.get_database(slug) if kind == "database" else reg.get_filesystem(slug)
    return gt.run(kind, entity, reg, reader=lambda: answer(*terms, **more))


def test_names_and_full_data_class_matches_give_suggestions_with_their_reasons(db):
    out = suggest(db, *TERMS, term("Partly", class_guids=["dc-p"]))
    assert {s["key"]: s["reasons"] for s in out["suggestions"]} == {
        EMAIL: ["same name as the term"], PHONE: ["matches the data class Phone Number, which Egeria links to this term"]}, \
        "a partial class match is no reason"
    assert out["words"] == "2 terms suggested"
    assert out["suggestions"][0]["column_qn"].endswith("::customers::email")


@pytest.mark.parametrize("terms, more, words", [
    ((), {}, "Egeria has no glossary terms to compare with"),
    ((term("Unrelated"),), {}, "No term matches these columns"),
    ((), {"available": False, "reason": "RuntimeError: down"}, "Couldn't check: RuntimeError: down"),
    ((term("Unrelated"),), {"partial": True, "reason": "RuntimeError: down"}, "Checked against part of the glossary: RuntimeError: down"),
    ((), {"partial": True, "reason": "RuntimeError: down"}, "Checked against part of the glossary: RuntimeError: down"),
    ((term("Email"),), {"partial": True, "reason": "x"}, "Checked against part of the glossary: x · 1 term suggested")])
def test_the_run_never_says_no_match_for_what_it_could_not_check(db, terms, more, words):
    assert suggest(db, *terms, **more)["words"] == words == gt.build_review(db, "database", SLUG)["words"]


def test_never_run_and_no_columns_have_their_own_words(registry):  # noqa: F811
    assert gt.build_review(registry, "database", SLUG)["words"] == "Not run yet"
    assert gt.results(registry, "database", SLUG) == {} and gt.headline(registry, "database", SLUG) is None
    out = gt.run("database", registry.get_database(SLUG), registry, reader=lambda: pytest.fail("nothing to compare: Egeria is not asked"))
    assert out["words"].startswith("No columns to compare yet")


def test_terms_that_were_not_read_are_not_measured(db):
    suggest(db, available=False, reason="down")
    got = gt.results(db, "database", SLUG)
    assert got["suggested"] is None and got["_not_measured"] == {"suggested": "Couldn't check: down"}
    suggest(db, *TERMS)
    got = gt.results(db, "database", SLUG)
    assert got["suggested"] == 2 and got["suggestions"][0] == {"column": "sales.customers.email", "term": "Email", "why": "same name as the term"}


def test_the_step_needs_no_database_login_and_an_unread_glossary_does_not_fail_the_survey(db, monkeypatch):
    from resource_explorer.surveyors.database.database_surveyor import (
        database_analysis_has_runner,
        database_analysis_needs_credentials,
    )
    from resource_explorer.workflows import analysis

    monkeypatch.setattr(gt, "read_terms", lambda: answer(available=False, reason="down"))
    assert database_analysis_has_runner("semantic_suggestions") and not database_analysis_needs_credentials("semantic_suggestions")
    assert not db.get_database(SLUG).db_password
    got = analysis.run_database_analysis(SLUG, "semantic_suggestions", registry=db)
    assert got.status == "ok", got.error
    assert gt.build_review(db, "database", SLUG)["words"] == "Couldn't check: down"


# ── the review ──────────────────────────────────────────────────────────────────────────────────────────────────

def say(reg, key, verdict, kind="database", slug=SLUG):
    return gt.save_verdict(reg, kind, slug, key=key, verdict=verdict, author=ME)


def row(reg, key, kind="database", slug=SLUG):
    r = gt.build_review(reg, kind, slug)
    return next(i for i in r["items"] + r["gone"] if i["key"] == key)


def test_a_verdict_is_signed_counted_and_kept_when_the_term_is_no_longer_suggested(db):
    suggest(db, *TERMS)
    out = say(db, EMAIL, "confirm")
    assert out["item"]["verdict"]["by"] == ME and (out["confirmed"], out["to_review"]) == (1, 1)
    assert out["item"]["egeria"] == "Goes with the next Publish" and gt.waiting(db, "database", SLUG) == 1
    say(db, PHONE, "reject")
    suggest(db, term("Unrelated"))
    r = gt.build_review(db, "database", SLUG)
    assert r["items"] == [] and {g["words"] for g in r["gone"]} == {"no longer suggested"} and len(r["gone"]) == 2
    assert not gt.has_work(db, "database", SLUG), "a term that is no longer suggested is not sent"
    with pytest.raises(gt.ReviewRefused, match="not suggested now"):
        say(db, EMAIL, "confirm")


@pytest.mark.parametrize("later, words", [({"available": False, "reason": "down"}, "Couldn't check: down"),
                                          ({"partial": True, "reason": "down"}, "Checked against part of the glossary: down")])
def test_a_later_run_that_could_not_check_everything_takes_nothing_away(db, monkeypatch, later, words):
    suggest(db, *TERMS)
    say(db, EMAIL, "confirm")
    with monkeypatch.context() as m:
        m.setattr(gt, "_now", lambda: "2099-01-01T00:00:00")
        suggest(db, **later)
    r = gt.build_review(db, "database", SLUG)
    assert r["words"].startswith(f"{words} · showing the terms suggested on ") and r["words"].endswith("2 terms suggested")
    assert len(r["items"]) == 2 and r["gone"] == [] and gt.waiting(db, "database", SLUG) == 1
    assert Egeria(db, monkeypatch).press() == ("done", "1 glossary term in Egeria")


def test_a_run_with_no_columns_read_no_glossary_and_takes_nothing_away(db, monkeypatch):
    suggest(db, *TERMS)
    say(db, EMAIL, "confirm")
    monkeypatch.setattr(gt, "_now", lambda: "2099-01-01T00:00:00")
    monkeypatch.setattr(gt, "_database_columns", lambda *a: [])
    suggest(db, *TERMS)
    r = gt.build_review(db, "database", SLUG)
    assert len(r["items"]) == 2 and r["words"].startswith("No columns to compare yet") and gt.waiting(db, "database", SLUG) == 1


def test_with_no_whole_read_yet_the_part_that_was_read_is_reviewed_and_said(db, monkeypatch):
    suggest(db, term("Email"), partial=True, reason="down")
    monkeypatch.setattr(gt, "_now", lambda: "2099-01-01T00:00:00")
    suggest(db, available=False, reason="off")
    r = gt.build_review(db, "database", SLUG)
    assert len(r["items"]) == 1 and r["words"].startswith("Couldn't check: off · showing") and "part of the glossary" in r["words"]


def test_a_column_egeria_already_links_to_the_term_has_nothing_to_decide(db):
    qn = suggest(db, term("Email"))["suggestions"][0]["column_qn"]
    suggest(db, term("Email", columns=[qn]))
    r = gt.build_review(db, "database", SLUG)
    assert r["items"][0]["egeria"] == "Already linked in Egeria" and (r["already"], r["to_review"]) == (1, 0)
    with pytest.raises(gt.ReviewRefused, match="already links"):
        say(db, EMAIL, "confirm")


# ── publish: a database's column ────────────────────────────────────────────────────────────────────────────────

class Expert(dva.FakeExpert):
    def __init__(self):
        super().__init__({f"g-{n}": {"type": "GlossaryTerm", "contentStatus": ""} for n in ("email", "telephone")})

    def _props_answer(self, props):
        out = super()._props_answer(props)
        if sa.STATUS in props:
            out["propertyValueMap"][sa.STATUS] = {"class": "EnumTypePropertyValue", "typeName": sa.STATUS_ENUM_TYPE, "symbolicName": props[sa.STATUS]}
        return out

    def get_relationship_by_guid(self, guid):
        got = super().get_relationship_by_guid(guid)
        return {**got, "type": {"typeName": sa.RELATIONSHIP_TYPE}} if isinstance(got, dict) else got

    def update_related_elements_properties(self, guid, body):
        self.calls.append(("update", guid, copy.deepcopy(body)))
        for k, v in body["properties"]["propertyValueMap"].items():
            self.rels[guid]["props"][k] = v.get("symbolicName") or v.get("primitiveValue")


class Classifier:
    def __init__(self, expert):
        self.expert, self.links, self.refuse, self.drop, self.lost = expert, [], None, "", False

    def setup_semantic_assignment(self, term_guid, element_guid, body):
        self.links.append((element_guid, term_guid, copy.deepcopy(body)))
        if self.refuse:
            raise self.refuse
        if not self.lost:                                # as pyegeria's does, it answers nothing
            self.expert.add(element_guid, term_guid, {k: v for k, v in body["properties"].items() if k not in ("class", "typeName", self.drop)})


class Egeria:
    def __init__(self, reg, monkeypatch, columns=None):
        self.reg, self.expert = reg, Expert()
        self.classifier, self.columns = Classifier(self.expert), dict(dva.COLUMN_GUIDS if columns is None else columns)
        self.surveyor = EgeriaDatabaseSurveyor(platform_url="https://egeria.invalid", view_server="view")
        monkeypatch.setattr(self.surveyor, "_metadata_expert_client", lambda: self.expert)
        monkeypatch.setattr(self.surveyor, "_clients", lambda: SimpleNamespace(of=lambda cls: self.classifier))
        monkeypatch.setattr(self.surveyor, "_find_element_guid", self.find)

    def find(self, qn):
        if isinstance(self.columns, Exception):
            raise self.columns
        return self.columns.get(qn.rsplit("::", 1)[-1], "")

    def press(self):
        return gt.publish_outcome(gt.publish_database(self.surveyor, self.reg.get_database(SLUG), self.reg))


@pytest.fixture
def egeria(db, monkeypatch):
    suggest(db, *TERMS)
    say(db, EMAIL, "confirm")
    return Egeria(db, monkeypatch)


def test_a_confirmed_term_is_linked_once_with_who_why_and_which_run(db, egeria):
    assert egeria.press() == ("done", "1 glossary term in Egeria")
    ((column, term_guid, body),) = egeria.classifier.links
    p = body["properties"]
    assert (column, term_guid, p["termAssignmentStatus"], p["steward"]) == ("col-email", "g-email", "VALIDATED", ME)
    assert p["notes"] == "same name as the term" and p["source"].startswith(sa.SOURCE) and "confidence" not in p
    assert row(db, EMAIL)["egeria"] == "Linked to the column in Egeria" and gt.waiting(db, "database", SLUG) == 0
    assert egeria.press()[0] == "done" and len(egeria.classifier.links) == 1 and egeria.expert.writes() == []


def test_a_later_reject_withdraws_the_link_and_a_new_confirm_restores_it(db, egeria):
    egeria.press()
    say(db, EMAIL, "reject")
    assert row(db, EMAIL)["egeria"] == "The link is withdrawn on the next Publish" and gt.waiting(db, "database", SLUG) == 1
    assert egeria.press() == ("done", "1 glossary term withdrawn")
    (rel,) = egeria.expert.rels.values()
    assert rel["props"][sa.STATUS] == "DEPRECATED" and rel["props"]["steward"] == ME
    assert row(db, EMAIL)["egeria"] == "Link withdrawn" and not gt.has_work(db, "database", SLUG)
    assert set(egeria.expert.writes()[-1][2]["properties"]["propertyValueMap"]) == {sa.STATUS}, "a withdrawal changes the status only"
    gt.save_verdict(db, "database", SLUG, key=EMAIL, verdict="confirm", author="sam.example")
    assert egeria.press()[0] == "done" and rel["props"][sa.STATUS] == "VALIDATED" and len(egeria.classifier.links) == 1
    assert rel["props"]["steward"] == "sam.example", "the person who confirmed it this time"


def test_a_link_that_is_gone_is_nothing_to_withdraw(db, egeria):
    egeria.press()
    egeria.expert.rels.clear()
    say(db, EMAIL, "reject")
    assert egeria.press() == ("done", "1 glossary term withdrawn") and egeria.expert.writes() == []


def test_a_link_a_person_made_obsolete_after_our_withdrawal_stays_so(db, egeria):
    egeria.press()
    say(db, EMAIL, "reject")
    egeria.press()
    rel = next(iter(egeria.expert.rels.values()))
    rel["props"][sa.STATUS] = "OBSOLETE"
    say(db, EMAIL, "confirm")
    egeria.press()
    assert rel["props"][sa.STATUS] == "OBSOLETE" and "someone deprecated this link" in row(db, EMAIL)["egeria"]


def test_a_column_whose_entry_is_gone_has_nothing_to_withdraw(db, egeria):
    egeria.press()
    say(db, EMAIL, "reject")
    egeria.expert.list_fails = True                      # and the column itself is not found
    egeria.expert.classes["col-email"] = None
    assert egeria.press()[0] == "done" and not gt.has_work(db, "database", SLUG) and egeria.expert.writes() == []


@pytest.mark.parametrize("status", ["DEPRECATED", "OBSOLETE"])
def test_rejecting_a_link_a_person_already_deprecated_does_not_make_it_ours_to_restore(db, egeria, status):
    egeria.press()
    rel = next(iter(egeria.expert.rels.values()))
    rel["props"][sa.STATUS] = status
    say(db, EMAIL, "reject")
    egeria.press()
    row = next(i for i in gt.build_review(db, "database", SLUG)["items"] if i["key"] == EMAIL)
    assert row["egeria"] == "The link was already deprecated in Egeria" and not gt.has_work(db, "database", SLUG)
    say(db, EMAIL, "confirm")
    egeria.press()
    assert rel["props"][sa.STATUS] == status and egeria.expert.writes() == []


@pytest.mark.parametrize("status, words", [("VALIDATED", "Already linked in Egeria by someone else"), ("PROPOSED", "Already linked in Egeria by someone else"),
                                           ("DEPRECATED", "Not published: someone deprecated this link in Egeria")])
def test_a_link_someone_else_made_is_never_changed(db, egeria, status, words):
    egeria.expert.add("col-email", "g-email", {sa.STATUS: status, "source": "a steward"})
    egeria.press()
    assert row(db, EMAIL)["egeria"] == words
    say(db, EMAIL, "reject")
    assert not gt.has_work(db, "database", SLUG)
    egeria.press()
    assert egeria.classifier.links == [] and egeria.expert.writes() == []


def test_a_steward_who_deprecated_resource_explorers_link_is_not_overruled(db, egeria):
    egeria.press()
    (rel,) = egeria.expert.rels.values()
    rel["props"][sa.STATUS] = "DEPRECATED"
    assert egeria.press()[0] == "partly sent" and rel["props"][sa.STATUS] == "DEPRECATED"
    assert "someone deprecated this link" in row(db, EMAIL)["egeria"]


@pytest.mark.parametrize("restore_fails_first", [False, True])
def test_a_withdrawal_that_was_not_read_back_is_restored_by_a_new_confirm(db, egeria, restore_fails_first):
    egeria.press()
    (rel,) = egeria.expert.rels.values()
    say(db, EMAIL, "reject")
    read, asked = egeria.expert.get_relationship_by_guid, []

    def second_read_fails(guid):
        asked.append(guid)
        if len(asked) == 2:
            raise RuntimeError("read timed out")
        return read(guid)
    egeria.expert.get_relationship_by_guid = second_read_fails
    assert egeria.press()[0] == "partly sent" and rel["props"][sa.STATUS] == "DEPRECATED"
    say(db, EMAIL, "confirm")
    if restore_fails_first:
        def down(guid):
            raise RuntimeError("down")
        egeria.expert.get_relationship_by_guid = down
        assert egeria.press()[0] == "partly sent"
    egeria.expert.get_relationship_by_guid = read
    egeria.press()
    assert rel["props"][sa.STATUS] == "VALIDATED" and row(db, EMAIL)["egeria"] == "Linked to the column in Egeria"


def test_a_link_that_was_never_made_is_not_called_withdrawn(db, egeria):
    egeria.classifier.refuse = RuntimeError("no room")
    assert egeria.press()[0] == "partly sent"
    say(db, EMAIL, "reject")
    assert egeria.press()[0] == "skipped" and row(db, EMAIL)["egeria"] == ""
    assert not gt.has_work(db, "database", SLUG)


def test_a_column_egeria_does_not_list_waits_and_goes_when_it_does(db, egeria):
    egeria.columns.clear()
    assert egeria.press() == ("skipped", "1 glossary term waiting until Egeria lists the column")
    assert row(db, EMAIL)["egeria"] == "Waits until Egeria lists the column" and gt.waiting(db, "database", SLUG) == 1
    egeria.columns["email"] = "col-email"
    assert egeria.press()[0] == "done" and len(egeria.classifier.links) == 1


@pytest.mark.parametrize("state, words", [
    (None, "the term is no longer in Egeria"), ({"type": "GlossaryTerm", "contentStatus": "DRAFT"}, "the term is a draft in Egeria"),
    ({"type": "GlossaryTerm", "contentStatus": "DEPRECATED"}, "the term is deprecated in Egeria"),
    ({"type": "DataClass", "contentStatus": ""}, "not a glossary term")])
def test_the_term_is_read_again_before_it_is_sent(db, egeria, state, words):
    egeria.expert.classes["g-email"] = state
    outcome, said = egeria.press()
    assert outcome == "partly sent" and words in said and words in row(db, EMAIL)["egeria"] and egeria.classifier.links == []


@pytest.mark.parametrize("trouble, words", [
    ("columns", "couldn't check whether Egeria lists the column"), ("links", "couldn't check"), ("refused", "Egeria refused the link"),
    ("dropped", "the read-back does not match"), ("lost", "Egeria does not show it")])
def test_what_could_not_be_done_is_said_and_tried_again(db, egeria, trouble, words):
    say(db, PHONE, "confirm")
    good = egeria.columns
    if trouble == "columns":
        egeria.columns = RuntimeError("down")
    egeria.expert.list_fails = trouble == "links"
    egeria.classifier.refuse = RuntimeError("500 down") if trouble == "refused" else None
    egeria.classifier.drop = "notes" if trouble == "dropped" else ""
    egeria.classifier.lost = trouble == "lost"
    outcome, said = egeria.press()
    assert outcome == "partly sent" and said.startswith("2 glossary terms not published") and words in said
    assert gt.waiting(db, "database", SLUG) == 2
    egeria.columns, egeria.expert.list_fails, egeria.classifier.refuse, egeria.classifier.drop = good, False, None, ""
    egeria.classifier.lost = False
    egeria.expert.rels.clear()
    assert egeria.press() == ("done", "2 glossary terms in Egeria")


def test_a_link_made_and_not_read_back_is_kept_so_a_reject_withdraws_it(db, egeria, monkeypatch):
    real = egeria.expert.get_related_metadata_elements

    def fails_once_the_link_is_made(*a, **k):
        if egeria.classifier.links:
            raise RuntimeError("down")
        return real(*a, **k)
    monkeypatch.setattr(egeria.expert, "get_related_metadata_elements", fails_once_the_link_is_made)
    outcome, said = egeria.press()
    assert outcome == "partly sent" and "the link was sent, but could not be read back" in said and len(egeria.expert.rels) == 1
    monkeypatch.setattr(egeria.expert, "get_related_metadata_elements", real)
    say(db, EMAIL, "reject")
    assert egeria.press() == ("done", "1 glossary term withdrawn")
    assert [r["props"][sa.STATUS] for r in egeria.expert.rels.values()] == ["DEPRECATED"]


def test_a_publish_that_could_not_check_keeps_what_is_needed_to_withdraw(db, egeria):
    egeria.press()
    egeria.columns = RuntimeError("down")
    egeria.press()
    say(db, EMAIL, "reject")
    assert egeria.press() == ("done", "1 glossary term withdrawn")


def test_a_withdrawal_that_failed_is_said_and_tried_again(db, egeria):
    egeria.press()
    say(db, EMAIL, "reject")
    egeria.expert.list_fails = True
    egeria.expert.classes["col-email"] = {"type": "RelationalColumn", "contentStatus": ""}
    assert egeria.press()[0] == "partly sent" and "could not be withdrawn" in row(db, EMAIL)["egeria"]
    egeria.expert.list_fails = False
    assert egeria.press() == ("done", "1 glossary term withdrawn")


# ── publish: a file's column ────────────────────────────────────────────────────────────────────────────────────

FILE_EMAIL = "data/people.csv › e_mail › Term::Email"


@pytest.fixture
def files(tmp_path, monkeypatch):
    from resource_explorer.registry import FileSystemEntity, ProjectRegistry
    from resource_explorer.surveyors.filesystem import egeria_filesystem_surveyor as mod

    reg = ProjectRegistry(db_path=str(tmp_path / "files.db"))
    reg.register_filesystem(FileSystemEntity(slug="walkme", display_name="Walk me", local_mount_point="/x/walkme",
                                             canonical_mount_point="/x/walkme", egeria_asset_guid="fs-guid"))
    reg.add_filesystem_file_columns("walkme", "2026-12-20T10:00:00", [
        {"file_path": "data/people.csv", "column_name": "e_mail", "ordinal": 1, "state": "measured"}])
    fake = install(monkeypatch, FakeEgeria())
    held, find = {}, mod.EgeriaFileSystemSurveyor._find_element_guid
    monkeypatch.setattr(mod.EgeriaFileSystemSurveyor, "_find_element_guid", lambda self, name, *a, **k: held.get(name) or find(self, name, *a, **k))
    monkeypatch.setattr(mod.EgeriaFileSystemSurveyor, "_metadata_expert_client", lambda self: Expert(), raising=False)
    links = []
    monkeypatch.setattr(mod.EgeriaFileSystemSurveyor, "_link_to_data_files", lambda self, pairs, **k: links.extend(pairs) or {})
    suggest(reg, term("Email"), kind="filesystem", slug="walkme")
    say(reg, FILE_EMAIL, "confirm", "filesystem", "walkme")

    def press():
        return gt.publish_outcome(gt.publish_files(mod.EgeriaFileSystemSurveyor(), reg.get_filesystem("walkme"), reg))
    return SimpleNamespace(reg=reg, fake=fake, held=held, links=links, press=press,
                           words=lambda: row(reg, FILE_EMAIL, "filesystem", "walkme")["egeria"])


def test_a_file_columns_term_is_an_annotation_on_the_files_entry(files):
    files.held["/x/walkme/data/people.csv"] = "df-people"
    assert files.press() == ("done", "1 glossary term in Egeria")
    (ann,) = files.fake.annotations.values()
    p = ann["body"]["properties"]
    assert p["class"] == "SemanticAnnotationProperties" and p["candidateGlossaryTermGUIDs"] == ["g-email"]
    said = json.dumps(ann["body"])
    assert "people.csv" not in said and "/x/walkme" not in said and ME not in said and "Confirmed on" in p["explanation"] and "confidence" not in p
    assert files.links == [(ann["guid"], "df-people")]
    assert files.words() == "Noted on the file"
    assert gt.waiting(files.reg, "filesystem", "walkme") == 0
    assert files.press() == ("skipped", "nothing new") and len(files.fake.annotation_creates) == 1


def test_without_an_entry_for_the_file_the_report_names_it_by_its_relative_path(files):
    files.press()
    (ann,) = files.fake.annotations.values()
    assert json.loads(ann["body"]["properties"]["jsonProperties"])["file"] == "data/people.csv" and "/x/walkme" not in json.dumps(ann["body"])
    assert files.words() == "Noted in the report, with the file's path" and files.links == []
    assert "::glossary_terms::" in files.fake.report_creates[0]


def test_a_slug_given_with_hyphens_is_the_same_resource(files):
    from resource_explorer.registry import FileSystemEntity

    files.reg.register_filesystem(FileSystemEntity(slug="my-files", display_name="F", local_mount_point="/y", canonical_mount_point="/y"))
    files.reg.add_filesystem_file_columns("my-files", "2026-12-20T10:00:00", [{"file_path": "a.csv", "column_name": "email", "ordinal": 1}])
    suggest(files.reg, term("Email"), kind="filesystem", slug="my-files")
    for slug in ("my-files", "my_files"):
        assert len(gt.build_review(files.reg, "filesystem", slug)["items"]) == 1
    assert say(files.reg, "a.csv › email › Term::Email", "confirm", "filesystem", "my-files")["confirmed"] == 1


def test_a_later_reject_says_the_note_stays(files):
    files.press()
    say(files.reg, FILE_EMAIL, "reject", "filesystem", "walkme")
    assert files.words() == "The earlier note stays in Egeria" and not gt.has_work(files.reg, "filesystem", "walkme")


def test_a_new_run_does_not_publish_the_same_term_twice(files):
    files.press()
    suggest(files.reg, term("Email"), kind="filesystem", slug="walkme")
    files.press()
    assert len(files.fake.annotation_creates) == 1


def test_an_annotation_egeria_did_not_take_is_said_and_tried_again(files):
    files.fake.fail_after = 0
    outcome, _ = files.press()
    assert outcome == "partly sent" and "Not published" in files.words() and gt.waiting(files.reg, "filesystem", "walkme") == 1
    files.fake.fail_after = None
    assert files.press()[0] == "done" and len(files.fake.annotation_creates) == 1


def test_a_partial_class_match_is_no_reason_for_a_files_column(files, monkeypatch):
    from resource_explorer import fs_review

    def matches(verdict):
        return "run", [{"file": "data/people.csv", "column": "e_mail", "match_verdict": verdict, "data_class_guid": "dc", "data_class": "Contact"}], {}
    contact = term("Contact point", class_guids=["dc"])
    monkeypatch.setattr(fs_review, "class_proposals", lambda reg, slug: matches("partial_match"))
    assert suggest(files.reg, contact, kind="filesystem", slug="walkme")["suggestions"] == []
    monkeypatch.setattr(fs_review, "class_proposals", lambda reg, slug: matches("matched"))
    assert len(suggest(files.reg, contact, kind="filesystem", slug="walkme")["suggestions"]) == 1
