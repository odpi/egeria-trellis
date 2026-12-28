"""Offering to add a missing license type when open data is published. The Egeria port is a FAKE that records every call:
nothing is written to Egeria."""
from __future__ import annotations

import pytest

from resource_explorer.open_data import licence_types as lt
from resource_explorer.open_data import publish
from resource_explorer.open_data.absence import NOT_REPORTED
from resource_explorer.open_data.dcat_ap import DcatApAdapter
from resource_explorer.open_data.licences import LICENCE_ADDRESS_KEY
from tests.test_open_data import reg, store  # noqa: F401 - fixtures
from tests.test_open_data_publish_refresh import FakeEgeria, one  # noqa: F401 - fixture

BY4 = "https://creativecommons.org/licenses/by/4.0/"
EUROSTAT = "http://publications.europa.eu/resource/authority/licence/CC_BY_4_0"
JACQUARD = {"guid": "jac-guid", "display_name": "Creative Commons Attribution 4.0 International License (CC BY 4.0)",
            "qualified_name": "LicenseType::Jacquard::LICENSE-TYPE-CC-BY-40::Creative Commons Attribution 4.0", "url": ""}

#: LicenseTypeProperties and its superclasses' setters at Egeria 605a45297d: strict validation refuses any other key.
LICENSE_TYPE_KEYS = frozenset({
    "entitlements", "restrictions", "obligations", "implementationDescription", "summary", "scope", "usage",
    "domainIdentifier", "importance", "implications", "outcomes", "results", "authors", "contentStatus",
    "userDefinedContentStatus", "qualifiedName", "identifier", "displayName", "description", "versionIdentifier",
    "category", "url", "additionalProperties", "fingerprint", "fingerprintAlgorithm", "hash", "hashAlgorithm", "typeName",
    "legal", "extendedProperties"})


class Egeria(FakeEgeria):
    def __init__(self, held_types=(), refuse=None, list_fails=False, **kw):
        super().__init__(licence_types=(), **kw)
        self.types, self.refuse, self.list_fails, self.created, self.links = list(held_types), refuse, list_fails, [], []

    def find_guid(self, qualified_name, type_name):
        if type_name != "LicenseType":
            return super().find_guid(qualified_name, type_name) or next(
                (g for g, b in self.assets.items() if b["properties"]["qualifiedName"] == qualified_name), "")
        return next((t["guid"] for t in self.types if t["qualified_name"] == qualified_name), "")

    def license_types(self):
        if self.list_fails:
            raise RuntimeError("Egeria is slow")
        return list(self.types)

    def create_license_type(self, body):
        if self.refuse:
            raise self.refuse
        p = body["properties"]
        self.created.append(body)
        self.types.append({"guid": f"lt-{len(self.created)}", "qualified_name": p["qualifiedName"],
                           "display_name": p["displayName"], "url": p.get("url", "")})
        return self.types[-1]["guid"]

    def link_license(self, license_type_guid, guid, body):
        self.links.append((license_type_guid, guid, body["properties"]))
        return "rel-guid"


def _ds(licence_id="cc-by-4.0", slug="d1", identifier="id-1", **record):
    return {"slug": slug, "identifier": identifier, "title": "T", "publisher": "P", "portals": ["eurostat"],
            "licence_id": licence_id, "record": record}


def _published(egeria, ds):
    egeria.create_asset(publish.asset_body(ds))
    return ds


# ── the address ─────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("ds, want", [
    (_ds(license_url=BY4), (BY4, "stated")),
    (_ds(**{LICENCE_ADDRESS_KEY: EUROSTAT}), (EUROSTAT, "stated")),
    (_ds("https://example.test/terms"), ("https://example.test/terms", "stated")),
    (_ds(**{"dct:license": {"@id": BY4}}), (BY4, "stated")),
    (_ds("cc-by-4.0"), ("https://spdx.org/licenses/CC-BY-4.0.html", "spdx")),
    (_ds("cc-zero"), ("https://spdx.org/licenses/CC0-1.0.html", "spdx")),      # CC0 has one version
    (_ds("CC0"), ("https://spdx.org/licenses/CC0-1.0.html", "spdx")),
    (_ds("cc-by"), ("", "")),                                   # no version: which one was meant is not ours to say
    (_ds("cc-by-4.0", license_url="javascript:alert(1)"), ("https://spdx.org/licenses/CC-BY-4.0.html", "spdx")),
])
def test_the_address_is_the_stated_one_then_spdx_then_none(ds, want):
    assert lt.address_for(ds) == want


@pytest.mark.parametrize("bad", ["ftp://a.test/x", "javascript:alert(1)", "https://", "https://u:p@a.test/", "a b", None, 7,
                                 'https://a.test/"onclick', "https://[bad"])
def test_only_http_and_https_addresses_are_taken(bad):
    assert lt.web_address(bad) == ""


def test_a_feed_that_gives_the_address_as_the_license_keeps_it_as_stated():
    row = DcatApAdapter("https://x.test", None).normalise({"@id": "https://x.test/d", "dct:title": "T", "dct:license": {"@id": EUROSTAT}})
    assert row["licence_id"] == "cc-by-4.0" and row["record"][LICENCE_ADDRESS_KEY] == EUROSTAT
    ds = _ds(row["licence_id"], **row["record"])
    assert publish.asset_body(ds)["properties"]["additionalProperties"]["licenceTermsUrl"] == EUROSTAT
    assert publish.licence_body(ds)["properties"]["conditions"] == EUROSTAT


def test_a_spdx_page_is_never_recorded_as_stated():
    ds = _ds("cc-by-4.0")
    assert publish.licence_body(ds)["properties"]["conditions"] == ""
    assert lt.offer(ds, Egeria())["address_words"] == "from SPDX, not stated by the publisher"
    props = lt.body(ds, "CC BY 4.0", lt.address_for(ds)[0])["properties"]
    assert props["additionalProperties"]["urlFrom"] == "from SPDX, not stated by the publisher" and "iri" not in props["additionalProperties"]


# ── the offer ───────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_name_is_the_one_egerias_dcat_import_gives():
    assert lt.qualified_names(_ds(**{LICENCE_ADDRESS_KEY: BY4})) == [f"LicenseType::{BY4}", "LicenseType::cc-by-4.0"]
    assert lt.qualified_names(_ds("my-license")) == ["LicenseType::my-license"]


@pytest.mark.parametrize("ds", [
    _ds(NOT_REPORTED), _ds(NOT_REPORTED, _licence_text="Free to use, see our site"), _ds("notspecified"), _ds("other-open"), _ds("")])
def test_no_identified_license_means_no_question(ds):
    assert lt.offer(ds, Egeria(held_types=[JACQUARD])) is None


def test_an_address_only_license_asks_for_a_readable_name():
    o = lt.offer(_ds(**{LICENCE_ADDRESS_KEY: EUROSTAT}), Egeria())
    assert o["needs_name"] and o["name"] == "" and o["address"] == EUROSTAT and o["address_words"] == "stated by the publisher"
    assert lt.offer(_ds("cc-by", license_title="Creative Commons Attribution", license_url=BY4), Egeria())["name"] == "Creative Commons Attribution"


def test_no_address_is_said():
    o = lt.offer(_ds("my-license"), Egeria())
    assert o["address"] == "" and "no address" in o["address_words"]


@pytest.mark.parametrize("theirs", [BY4.replace("https", "http"), BY4.rstrip("/"), BY4.replace("https://", "https://www."), BY4 + "legalcode"])
def test_the_same_address_written_differently_is_a_near_match(theirs):
    held = {"guid": "g", "qualified_name": f"LicenseType::{theirs}", "display_name": "x", "url": theirs}
    near = lt.offer(_ds(**{LICENCE_ADDRESS_KEY: BY4}), Egeria(held_types=[held]))["near"]
    assert [(n["guid"], n["why"]) for n in near] == [("g", "the same address, written differently")]


def test_a_license_type_held_under_another_name_is_a_near_match_and_a_variant_is_not():
    variants = [{"guid": f"v{i}", "qualified_name": f"q{i}", "display_name": n, "url": ""} for i, n in enumerate(
        ["CC BY-SA 4.0", "CC BY-NC 4.0", "CC BY 3.0", "Data for Internal Use"])]
    near = lt.offer(_ds(**{LICENCE_ADDRESS_KEY: EUROSTAT}), Egeria(held_types=[JACQUARD, *variants]))["near"]
    assert [n["guid"] for n in near] == ["jac-guid"] and near[0]["why"] == "a similar name"
    assert lt._names_it("CC BY-SA", "cc-by") is False and lt._names_it("CC BY 4.0", "cc-by") is True


def test_a_list_that_cannot_be_read_is_said_and_does_not_stop_the_offer():
    o = lt.offer(_ds(), Egeria(list_fails=True))
    assert o["near"] == [] and "could not check" in o["near_words"]


# ── yes ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_yes_adds_it_with_its_address_links_the_dataset_and_the_next_dataset_links_without_asking():
    egeria = Egeria()
    ds = _published(egeria, _ds(**{LICENCE_ADDRESS_KEY: EUROSTAT}))
    step = lt.add(ds, egeria, name=" CC  BY 4.0 ", address=EUROSTAT)
    props = egeria.created[0]["properties"]
    assert step["outcome"] == "linked" and egeria.links[0][:2] == ("lt-1", "guid-1")
    assert (props["qualifiedName"], props["displayName"], props["url"]) == (f"LicenseType::{EUROSTAT}", "CC BY 4.0", EUROSTAT)
    second = _ds(slug="d2", identifier="id-2", **{LICENCE_ADDRESS_KEY: EUROSTAT})
    assert lt.offer(second, egeria) is None and lt.find(egeria, second) == "lt-1"


def test_only_stated_facts_are_sent_with_keys_egeria_takes():
    props = lt.body(_ds(license_url=BY4), "CC BY 4.0", "https://mine.test/text")["properties"]
    assert not set(props) - {"class"} - LICENSE_TYPE_KEYS
    assert not {"entitlements", "restrictions", "obligations"} & set(props)
    assert props["additionalProperties"] == {"iri": BY4, "licenseIdAtSource": "cc-by-4.0", "urlFrom": "entered by the person who added this license type"}
    bare = lt.body(_ds("my-license"), "Mine", "")["properties"]
    assert "url" not in bare and "description" not in bare


def test_one_added_since_the_question_is_linked_not_doubled():
    egeria = Egeria()
    ds = _published(egeria, _ds(license_url=BY4))
    assert lt.offer(ds, egeria)
    egeria.types.append({"guid": "theirs", "qualified_name": f"LicenseType::{BY4}", "display_name": "CC BY", "url": BY4})
    assert lt.add(ds, egeria, name="Mine")["outcome"] == "linked"
    assert egeria.created == [] and egeria.links[0][0] == "theirs"


def test_a_near_match_that_appeared_since_the_question_is_shown_first():
    egeria = Egeria(held_types=[JACQUARD])
    ds = _published(egeria, _ds())
    with pytest.raises(lt.LicenceTypeRefused) as exc:
        lt.add(ds, egeria, name="CC BY 4.0", seen=[])
    assert exc.value.offer["near"][0]["guid"] == "jac-guid" and egeria.created == []
    assert lt.add(ds, egeria, name="CC BY 4.0", seen=["jac-guid"])["outcome"] == "linked" and len(egeria.created) == 1


def test_use_this_one_links_the_picked_type_and_only_a_real_match():
    egeria = Egeria(held_types=[JACQUARD, {"guid": "other", "qualified_name": "LicenseType::x", "display_name": "X", "url": ""}])
    ds = _published(egeria, _ds())
    assert lt.use_existing(ds, egeria, "jac-guid")["outcome"] == "linked"
    with pytest.raises(lt.LicenceTypeRefused):
        lt.use_existing(ds, egeria, "other")
    assert [x[0] for x in egeria.links] == ["jac-guid"] and egeria.created == []


def test_a_match_found_from_the_typed_name_can_be_used(store, one, client):
    c, egeria = client
    ds = _ds("https://a.test/terms")                                    # address only: the source gives no name
    theirs = {"guid": "g", "qualified_name": "q", "display_name": "City Data License", "url": ""}
    egeria.types.append(theirs)
    _published(egeria, ds)
    assert lt.offer(ds, egeria)["near"] == []
    with pytest.raises(lt.LicenceTypeRefused) as exc:
        lt.add(ds, egeria, name="City Data License")
    again = exc.value.offer
    assert [n["guid"] for n in again["near"]] == ["g"] and again["compared_name"] == "City Data License"
    assert lt.use_existing(ds, egeria, "g", again["compared_name"])["outcome"] == "linked"
    # and over the route, which carries it
    url = f"/api/open-data/datasets/{one[1]['slug']}"
    c.post(f"{url}/publish")
    assert c.post(f"{url}/license-type", json={"use": "g"}).status_code == 409
    assert c.post(f"{url}/license-type", json={"use": "g", "compared_name": "City Data License"}).json()["linked"] is True


ATTRIBUTION = "Creative Commons Attribution"


@pytest.mark.parametrize("name, wanted, same", [
    (f"{ATTRIBUTION} 4.0 International", ATTRIBUTION, True),
    (f"{ATTRIBUTION} Share-Alike 4.0", ATTRIBUTION, False), (f"{ATTRIBUTION}-ShareAlike 4.0", ATTRIBUTION, False),
    (f"{ATTRIBUTION} NonCommercial", ATTRIBUTION, False), (f"{ATTRIBUTION} Non-Commercial 4.0", ATTRIBUTION, False),
    (f"{ATTRIBUTION}-NoDerivatives 4.0", ATTRIBUTION, False), (f"{ATTRIBUTION} No Derivs", ATTRIBUTION, False),
    (f"{ATTRIBUTION}-NonCommercial-ShareAlike 4.0", f"{ATTRIBUTION}-NonCommercial", False),
    (f"{ATTRIBUTION}-ShareAlike 4.0 (CC BY-SA 4.0)", "cc-by-sa-4.0", True), ("CC BY-NC 4.0", "cc-by-4.0", False),
    ("Άδεια Ανοικτών Δεδομένων", "Лицензия открытых данных", False), ("Лицензия открытых данных", "лицензия ОТКРЫТЫХ данных", True),
    ("政府標準利用規約", "オープンライセンス", False), ("政府標準利用規約", "政府標準利用規約", True),
    ("हिंदी", "हदा", False), ("Licence Ouverte / Étalab", "licence ouverte étalab", True),
    ("***", "---", False), ("", "", False), ("Submit", "MIT", False)])
def test_a_similar_name_is_the_same_license_in_any_script_and_never_a_variant(name, wanted, same):
    assert lt._names_it(name, wanted) is same


@pytest.mark.parametrize("kw, words", [({"name": " "}, "readable name"), ({"name": BY4}, "readable name"), ({"name": "x" * 201}, "longer"),
                                       ({"name": "ok", "address": "javascript:alert(1)"}, "http")])
def test_a_bad_form_writes_nothing(kw, words):
    egeria = Egeria()
    ds = _published(egeria, _ds())
    with pytest.raises(lt.LicenceTypeRefused, match=words):
        lt.add(ds, egeria, **kw)
    assert egeria.created == [] and egeria.links == []


def _refusal():
    from pyegeria.core._exceptions import PyegeriaUnauthorizedException

    exc = PyegeriaUnauthorizedException.__new__(PyegeriaUnauthorizedException)
    Exception.__init__(exc, "OPEN-METADATA-SECURITY-403-001 not permitted")
    exc.related_http_code = 403
    exc.additional_info = {"relatedHTTPCode": 403}
    return exc


def test_a_refusal_by_egeria_is_said_and_the_license_stays_text():
    egeria = Egeria(refuse=_refusal())
    ds = _published(egeria, _ds())
    step = lt.add(ds, egeria, name="CC BY 4.0")
    assert step["outcome"] == "kept_as_property" and "did not let you" in step["words"] and "stays published" in step["words"]
    egeria.refuse = RuntimeError("timed out")
    assert lt.add(ds, egeria, name="CC BY 4.0")["outcome"] == "failed" and egeria.links == []


def test_a_dataset_not_in_egeria_adds_nothing():
    egeria = Egeria()
    with pytest.raises(lt.LicenceTypeRefused, match="publish it first"):
        lt.add(_ds(), egeria, name="CC BY 4.0")
    assert egeria.created == []


# ── the real port ───────────────────────────────────────────────────────────────────────────────────────────────

def _port(**parts):
    port = publish.PyegeriaPort.__new__(publish.PyegeriaPort)
    for k, v in parts.items():
        setattr(port, k, v)
    return port


def test_publishing_again_does_not_link_the_same_license_twice():
    class Expert:
        links: list = []

        def get_related_metadata_elements(self, guid, rel, body, *, starting_at_end, start_from, page_size):
            assert (guid, rel, starting_at_end) == ("asset", "License", 1)
            return {"elementList": self.links} if self.links and not start_from else "No elements found"

    class Classify:
        made = 0

        def add_license_to_element(self, type_guid, guid, body):
            self.made += 1
            Expert.links = [{"relationshipGUID": "r1", "element": {"elementGUID": type_guid}}]
            return "r1"

    port = _port(_expert=Expert(), _classify=Classify())
    assert [port.link_license("lt", "asset", {}) for _ in range(2)] == ["r1", "r1"] and port._classify.made == 1


def test_license_types_are_listed_and_an_unreadable_answer_is_not_none():
    class Officer:
        answer: object = [{"elementHeader": {"guid": "g"}, "properties": {"qualifiedName": "q", "displayName": "d", "url": "u"}}]

        def find_governance_definitions(self, **kw):
            assert kw["metadata_element_type"] == "LicenseType"
            return self.answer

    port = _port(_officer=Officer())
    assert port.license_types() == [{"guid": "g", "qualified_name": "q", "display_name": "d", "url": "u"}]
    Officer.answer = "No elements found"
    assert port.license_types() == []
    Officer.answer = "something else"
    with pytest.raises(RuntimeError):
        port.license_types()


# ── the routes ──────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def client(store, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from resource_explorer.web.routes import open_data as routes

    egeria = Egeria()
    monkeypatch.setattr(routes, "_store", lambda: store)
    monkeypatch.setattr(routes, "_signed_in_user", lambda request: "tester")
    monkeypatch.setattr(routes, "_egeria_port", lambda: egeria)
    app = FastAPI()
    app.include_router(routes.router, prefix="/api/open-data")
    return TestClient(app), egeria


def test_publish_asks_no_changes_nothing_and_yes_updates_the_kept_proof(store, one, client):
    c, egeria = client
    url = f"/api/open-data/datasets/{one[1]['slug']}"
    got = c.post(f"{url}/publish").json()
    assert got["license_offer"]["question_name"] and got["complete"] is True and egeria.created == []
    assert "license_offer" not in c.get(f"{url}/publish").json()["proof"]          # asked after a publish, not kept
    assert c.post(f"{url}/publish").json()["license_offer"]                        # "no": publishing again asks again
    assert c.post(f"{url}/license-type", json={"name": ""}).status_code == 422
    done = c.post(f"{url}/license-type", json={"name": "CC BY", "address": BY4}).json()
    assert done["linked"] is True and done["proof"]["complete"] is True
    kept = c.get(f"{url}/publish").json()["proof"]
    assert next(s for s in kept["steps"] if s["step"] == "licence")["outcome"] == "linked"
    assert c.post(f"{url}/publish").json()["license_offer"] is None                # held now: linked without asking
    assert c.post("/api/open-data/datasets/nope/license-type", json={"name": "x"}).status_code == 404


def test_an_offer_that_cannot_be_made_does_not_fail_the_publish(store, one, client, monkeypatch):
    c, _ = client
    monkeypatch.setattr(lt, "offer", lambda *a: (_ for _ in ()).throw(RuntimeError("down")))
    got = c.post(f"/api/open-data/datasets/{one[1]['slug']}/publish")
    assert got.status_code == 200 and got.json()["license_offer"] is None


def test_a_dataset_that_became_private_adds_nothing(store, one, client, monkeypatch):
    from resource_explorer import private_publish

    c, egeria = client
    url = f"/api/open-data/datasets/{one[1]['slug']}"
    c.post(f"{url}/publish")

    def refuse(registry, entity_type, slug, **kw):
        raise private_publish.PrivateKindNotSupported(entity_type, slug, "someone")

    monkeypatch.setattr(private_publish, "refuse_unsupported_private", refuse)
    assert c.post(f"{url}/license-type", json={"name": "CC BY"}).status_code == 409
    assert egeria.created == [] and egeria.links == []
