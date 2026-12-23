"""A need against what a record states: places compared as places, a period that fits in part, DCAT's own `temporal` and
`spatial`, and whether the catalog already holds the dataset. The feeds are the recorded ones in fixtures/open_data and the
tutorial's Eurostat feed; anything made up here says so."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pandas as pd
import pytest

from resource_explorer.open_data import (
    cadence,
    fit,
    places,
    publish,
    scope,
    scope_facts,
    stated_coverage,
)
from resource_explorer.open_data import match as match_mod
from resource_explorer.open_data import profile as prof_mod
from resource_explorer.open_data.absence import NOT_REPORTED
from resource_explorer.open_data.dcat_ap import DcatApAdapter, _Doc

HERE = Path(__file__).parent
FIX = HERE / "fixtures" / "open_data"
EUROSTAT = HERE.parent / "docs" / "tutorial" / "feeds" / "eurostat-leukaemia" / "data.json"


def _rows(path: Path) -> list[dict]:
    doc = _Doc(json.loads(path.read_text(encoding="utf-8")))
    return [{**DcatApAdapter("https://x.example", None).normalise(e, doc), "slug": "ds"} for e in doc.datasets]


def _ds(**record):
    return {"slug": "ds", "title": "T", "identifier": "i", "licence_id": NOT_REPORTED, "record": record}


def _place(stated, *need):
    return fit.fit_row(_ds(extras=[{"key": "spatial_coverage", "value": stated}]), fit.DataRequest(places=list(need)))


def _period(stated, need):
    return fit.fit_row(_ds(extras=[{"key": "temporal_coverage", "value": stated}]), fit.DataRequest(period=need))


# ── O1: places ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("need,stated,status", [
    ("UK", "United Kingdom", fit.FITS), ("uk", "GB", fit.FITS), ("United Kingdom", "UK", fit.FITS),
    ("US", "United States of America", fit.FITS), ("Netherlands", "Romania, The Netherlands and Spain", fit.FITS),
    ("Bosnia and Herzegovina", "Serbia, Bosnia and Herzegovina", fit.FITS), ("South Korea", "Korea, Republic of", fit.FITS),
    ("Scotland", "United Kingdom", fit.FITS), ("UK", "England, Scotland, Wales and Northern Ireland", fit.FITS),
    ("Texas", "Texas", fit.FITS), ("Texas", "Oklahoma; texas", fit.FITS), ("Kenya", "Worldwide", fit.FITS),
    ("US", "Belarus", fit.DOES_NOT_FIT), ("Ireland", "Northern Ireland", fit.DOES_NOT_FIT), ("Oman", "Romania", fit.COULD_NOT_CHECK),
    ("France", "Germany", fit.DOES_NOT_FIT), ("Scotland", "Wales", fit.DOES_NOT_FIT),
    ("Texas", "Oklahoma", fit.COULD_NOT_CHECK), ("UK", "Europe", fit.COULD_NOT_CHECK), ("France", "Region", fit.COULD_NOT_CHECK),
    ("France", "Germany, Bavaria", fit.COULD_NOT_CHECK), ("Scotland", "UK, excluding Scotland", fit.COULD_NOT_CHECK),
    ("Kenya", "Worldwide except Kenya", fit.COULD_NOT_CHECK),
])
def test_places_are_compared_as_whole_names_and_an_unknown_pair_is_never_a_mismatch(need, stated, status):
    row = _place(stated, need)
    assert row["cells"]["place"]["status"] == status, row["cells"]["place"]
    assert (row["verdict"] == fit.DROPPED) == (status == fit.DOES_NOT_FIT)


@pytest.mark.parametrize("need,stated,status", [
    ("England", "Scotland, UK", fit.DOES_NOT_FIT), ("Scotland", "Scotland, UK", fit.FITS), ("UK", "Scotland, UK", "fits_in_part"),
    ("France", "Scotland, UK", fit.DOES_NOT_FIT), ("England", "Scotland, UK; England", fit.FITS),
    ("Scotland", "London, United Kingdom", fit.COULD_NOT_CHECK), ("UK", "London, United Kingdom", fit.COULD_NOT_CHECK),
    ("London", "London, United Kingdom", fit.FITS), ("Scotland", "United Kingdom, London", fit.COULD_NOT_CHECK),
    ("England", "UK, Scotland", fit.COULD_NOT_CHECK), ("Wales", "Leeds, England, UK", fit.COULD_NOT_CHECK),
    ("Canada", "San Francisco, CA", fit.COULD_NOT_CHECK), ("Germany", "Wilmington, DE", fit.COULD_NOT_CHECK),
    ("India", "Peru, IN", fit.COULD_NOT_CHECK), ("Wales", "England, Scotland, UK", fit.COULD_NOT_CHECK),
    ("Germany", "FR, DE", fit.FITS), ("UK", "Netherlands, Romania, United Kingdom", fit.FITS),
    ("UK", "France, United Kingdom", fit.FITS), ("UK", "London; United Kingdom", fit.FITS),
])
def test_a_larger_place_beside_a_smaller_one_says_where_it_is_and_never_widens_it(need, stated, status):
    row = _place(stated, need)
    assert row["cells"]["place"]["status"] == status, row["cells"]["place"]
    assert (row["verdict"] == fit.DROPPED) == (status == fit.DOES_NOT_FIT)


def test_part_of_a_place_or_some_of_the_places_is_in_part_and_keeps_the_row():
    row = _place("Scotland", "UK")
    assert row["cells"]["place"] == {"status": "fits_in_part", "words": "in part, Scotland only (states Scotland)"} and row["verdict"] == fit.OPEN
    assert _place("England and Wales", "UK")["cells"]["place"]["words"].startswith("in part, England and Wales only")
    two = _place("United Kingdom", "UK", "France")["cells"]["place"]
    assert two == {"status": "fits_in_part", "words": "in part, UK; not France (states United Kingdom)"}
    assert _place("United Kingdom", "UK", "Texas")["cells"]["place"]["status"] == fit.COULD_NOT_CHECK
    assert _place("Germany", "UK", "France")["verdict"] == fit.DROPPED


@pytest.mark.parametrize("need,sentence,named", [
    ("UK", "All hospitals in the United Kingdom", True), ("US", "Contact us for details", False), ("US", "All US counties", True),
    ("Ireland", "All of Northern Ireland", False), ("Wales", "New South Wales", False), ("Italy", "Data as IT teams record it", False)])
def test_a_sentence_names_a_place_by_any_of_its_names_and_not_by_a_word_like_it(need, sentence, named):
    assert places.named_in(need, sentence) is named


def test_the_place_list_has_no_name_or_code_twice():
    names = [n for line in places._LIST.strip().splitlines() for n in [line.split("|")[0]]]
    codes = [c for line in places._LIST.strip().splitlines() if line.count("|") == 2 for c in line.split("|")[2].split()]
    assert len(names) == len(set(names)) and len(codes) == len(set(codes))
    assert all(set(parts) <= set(names) for parts in places.PARTS.values())


# ── O2: period ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("stated,need,status,words", [
    ("2011-2018", "2015-2023", "fits_in_part", "in part, 2015 to 2018 (covers 2011-2018)"),
    ("2018-2030", "2015-2018", "fits_in_part", "in part, 2018 only (covers 2018-2030)"),
    ("2016-2017", "2015-2023", "fits_in_part", "in part, 2016 to 2017 (covers 2016-2017)"),
    ("2011-2023", "2015-2023", "fits", "covers 2011-2023"),
    ("2011-2014", "2015-2023", "does_not_fit", "covers 2011-2014, outside 2015-2023"),
])
def test_a_period_that_covers_some_of_the_need_is_in_part(stated, need, status, words):
    row = _period(stated, need)
    assert row["cells"]["period"] == {"status": status, "words": words}
    assert (row["verdict"] == fit.DROPPED) == (status == "does_not_fit")


def test_in_part_never_passes_and_never_drops():
    ds = {**_ds(extras=[{"key": "temporal_coverage", "value": "2011-2018"}, {"key": "spatial_coverage", "value": "France"}]),
          "licence_id": "cc-by", "licence": {"commercial": True}, "formats": ["CSV"], "size": 10}
    ask = lambda period: fit.winnow([ds], fit.DataRequest(period=period, places=["France"], need_commercial=True,  # noqa: E731
                                                          formats=["CSV"], max_size_bytes=100))
    whole, part = ask("2012-2015"), ask("2015-2023")
    assert (whole["passes"], whole["open"]) == (1, 0)
    assert (part["passes"], part["open"], part["dropped"], part["could_not_check"]) == (0, 1, 0, 0)


# ── O3: DCAT and data.json ────────────────────────────────────────────────────

def test_the_eurostat_feeds_period_and_places_are_read_in_all_three_uses():
    ds = _rows(EUROSTAT)[0]
    cov = fit.coverage_of(ds["record"])
    assert (cov["period"], cov["places"]) == ("2011-01-01 to 2023-12-31", "Netherlands, Romania, United Kingdom")
    cells = fit.fit_row(ds, fit.DataRequest(period="2015-2023", places=["UK"]))["cells"]
    assert cells["period"]["status"] == cells["place"]["status"] == fit.FITS
    assert fit.fit_row(ds, fit.DataRequest(places=["France"]))["verdict"] == fit.DROPPED

    df = pd.DataFrame({"year": [2011, 2012, 2023], "value": [1, 2, 3]})
    prof = {"ran_at": "t", "distributions": [{"name": "a.csv", "state": prof_mod.PROFILED, "words": "profiled",
                                              "scope_facts": scope_facts.of_frame(df, sample_ratio=1.0)}]}
    judged = scope.judge(ds, prof).measures
    assert judged["period"]["stated"] == "2011-01-01 to 2023-12-31" and judged["period"]["verdict"] == scope.AGREE
    assert judged["place"]["stated"] == "Netherlands, Romania, United Kingdom"

    props = publish.scope_body(ds)["properties"]
    assert props["dataCoverageStartTime"].startswith("2011-01-01") and props["dataCoverageEndTime"].startswith("2023-12-31")
    assert props["additionalProperties"]["place"] == "Netherlands, Romania, United Kingdom"
    assert publish.asset_body(ds)["properties"]["additionalProperties"]["coveragePeriod"] == "2011-01-01 to 2023-12-31"


def _linked():
    return next(r for r in _rows(FIX / "dcat_catalog_compact_graph_page1.json") if r["record"].get("temporal"))


def test_dates_in_a_linked_entry_are_kept_with_the_record_and_read():
    ds = _linked()
    period = fit.coverage_of(ds["record"])["period"]
    assert period.endswith(" to 2026-10-21") and fit.coverage_unread(ds["record"]) == {}
    assert ds["record"]["temporal"]["@id"].startswith("_:")                 # the entry itself is still as it was read
    assert json.loads(json.dumps(ds["record"])) == ds["record"]             # as the store keeps it


def test_a_record_kept_before_that_says_not_read_and_to_scout_again():
    ds = copy.deepcopy(_linked())
    del ds["record"]["_temporal"]
    cell = fit.fit_row(ds, fit.DataRequest(period="2015"))["cells"]["period"]
    assert cell["status"] == fit.COULD_NOT_CHECK and "not read" in cell["words"] and "scout this dataset again" in cell["words"]
    before = scope.judge(ds, None).measures["stated"]
    assert before["period"] is None and "not read" in before["not_read"]["period"]


@pytest.mark.parametrize("name", ["pod_arcgis_hub_head.json", "pod_arcgis_hub_uri_licence_head.json"])
def test_a_bounding_box_is_not_read_as_a_place_and_the_field_is_named(name):
    rows = [r for r in _rows(FIX / name) if r["record"].get("spatial")]
    assert rows
    for ds in rows:
        row = fit.fit_row(ds, fit.DataRequest(places=["UK"]))
        assert row["coverage"]["places"] == NOT_REPORTED and row["verdict"] != fit.DROPPED
        assert "coverage place not read" in row["cells"]["place"]["words"] and "spatial: " in row["cells"]["place"]["words"]
        assert "scout" not in row["cells"]["place"]["words"]                # it would not help


@pytest.mark.parametrize("value", [
    "http://sws.geonames.org/2635167/", "-110.9,32.1,-110.8,32.2", '{"type": "Polygon", "coordinates": []}',
    "POLYGON((1 2, 3 4))", {"@id": "http://publications.europa.eu/resource/authority/country/IRL"},
    {"@type": "dct:Location", "dcat:bbox": "x"}, ["France", {"@id": "_:n1"}]])
def test_a_place_in_another_form_is_not_read(value):
    for record in ({"spatial": value}, {"dct:spatial": value}, {"http://purl.org/dc/terms/spatial": [value]}):
        assert stated_coverage.stated_places(record) is None and stated_coverage.unread_places(record)


@pytest.mark.parametrize("value,period,side", [
    ("2011-01-01/2023-12-31", "2011-01-01 to 2023-12-31", ""), ("2011/2018", "2011 to 2018", ""), ("2011-2018", "2011 to 2018", ""),
    ("2017-01-01T00:00:00Z/2018-06-30T23:59:59+01:00", "2017-01-01 to 2018-06-30", ""), ("2015/..", "2015", "start"),
    ("../2015", "2015", "end"), ("2021", "2021", ""),
    ({"startDate": "2011-01-01", "endDate": "2018-12-31"}, "2011-01-01 to 2018-12-31", ""),
    ([{"http://www.w3.org/ns/dcat#startDate": [{"@value": "2011-01-01"}]}], "2011-01-01", "start"),
])
def test_the_forms_of_a_dcat_period(value, period, side):
    for key in ("temporal", "dct:temporal", "http://purl.org/dc/terms/temporal"):
        assert stated_coverage.stated_period({key: value}) == (period, side)
        assert fit.coverage_side({key: value}) == side


@pytest.mark.parametrize("value", ["2011-01-01/P1Y", "R/P1Y", "2018/2011", "0001-01-01/9999-12-31", "revised in 2015", "2011/2012/2013",
                                   ["2011", "2015"], {"startDate": "2011", "endDate": "soon"}, {"@id": "http://x.example/period"}])
def test_a_period_in_another_form_is_not_read_and_never_drops(value):
    row = fit.fit_row(_ds(temporal=value), fit.DataRequest(period="1950"))
    assert row["coverage"]["period"] == NOT_REPORTED and row["verdict"] == fit.OPEN
    assert "coverage period not read" in row["cells"]["period"]["words"] and "temporal" in row["cells"]["period"]["words"]


@pytest.mark.parametrize("record", [{}, {"temporal": None, "spatial": ""}, {"temporal": "n/a", "spatial": []}, {"temporalResolution": "P1D"},
                                    {"spatial_resolution": "10m"}, None])
def test_a_field_that_is_absent_or_empty_is_not_stated(record):
    assert fit.coverage_unread(record) == {}
    row = fit.fit_row({**_ds(), "record": record}, fit.DataRequest(period="2020", places=["UK"]))["cells"]
    assert row["period"]["words"] == "the portal states no coverage period" and row["place"]["words"] == "the portal states no coverage place"


def test_the_scope_check_says_not_read_where_it_said_nothing_stated():
    df = pd.DataFrame({"year": [2011, 2012], "latitude": [51.0, 52.0], "longitude": [0.1, 0.2]})
    prof = {"ran_at": "t", "distributions": [{"name": "a.csv", "state": prof_mod.PROFILED, "words": "profiled",
                                              "scope_facts": scope_facts.of_frame(df, sample_ratio=1.0)}]}
    r = scope.judge(_ds(temporal="R/P1Y", spatial="-1,50,1,53"), prof)
    assert r.measures["period"]["verdict"] == r.measures["place"]["verdict"] == scope.COULD_NOT_TELL
    assert "not read" in r.measures["period"]["words"] and "not read" in r.measures["place"]["words"]
    assert "nothing stated" not in r.summary


def test_the_librarys_copy_of_the_reader_is_the_same_file_and_its_reader_uses_it():
    import trellis_analytics_re.open_data_stated as theirs
    from trellis_analytics_re.ods import OdsReader

    assert Path(theirs.__file__).read_text(encoding="utf-8") == Path(stated_coverage.__file__).read_text(encoding="utf-8")
    assert stated_coverage.PLACEHOLDERS == cadence.PLACEHOLDERS | {NOT_REPORTED}
    for record in (_rows(EUROSTAT)[0]["record"], _linked()["record"], _rows(FIX / "pod_arcgis_hub_head.json")[0]["record"]):
        want = fit.coverage_of(record)
        got = OdsReader._open_data_stated(OdsReader.__new__(OdsReader), record)
        assert (got["period"], got["places"]) == (want["period"], want["places"])


# ── O4: already in the catalog? ───────────────────────────────────────────────

IRI = "https://data.example/dataset/1"
ROW = {"identifier_kind": "dcat_identifier", "record": {"@id": IRI, "dct:identifier": ["urn:x:one", "two"]}}


class NoStore:
    def dataset_by_identifier(self, _):
        return None


def _match(answers, row=ROW, identifier="one"):
    asked = []

    def lookup(name):
        asked.append(name)
        got = answers.get(name)
        if isinstance(got, Exception):
            raise got
        return got
    return match_mod.match_identifier(NoStore(), identifier, egeria_lookup=lookup, row=row), asked


def test_what_publish_writes_is_what_the_match_looks_for():
    assert publish.qualified_name({"identifier": "one"}) == match_mod.catalog_names("one", ROW)[0]


@pytest.mark.parametrize("name,asked", [("OpenData::one", 1), (f"DCATDataset::{IRI}", 2), ("DCATDataset::urn:x:one", 3)])
def test_a_dataset_is_found_under_each_name_it_can_have_and_the_first_one_ends_it(name, asked):
    got, names = _match({name: "g-1"})
    assert got.status == match_mod.ALREADY and got.where == "Egeria g-1" and len(names) == asked


def test_the_names_of_other_rows():
    assert match_mod.catalog_names("demo:x", {"identifier_kind": "portal_id", "record": {"id": "4a-uuid"}}) == ["OpenData::demo:x"]
    doi = {"identifier_kind": "doi", "record": {"@id": "_:b1", "identifier": "https://doi.org/10.1/x"}}
    assert match_mod.catalog_names("10.1/x", doi) == ["OpenData::10.1/x", "DCATDataset::https://doi.org/10.1/x"]


def test_an_identifier_another_publisher_could_also_use_is_not_looked_for():
    asked = lambda i: match_mod.catalog_names("x", {"identifier_kind": "dcat_identifier", "record": {"identifier": i}})[1:]  # noqa: E731
    assert [asked(i) for i in ("1", "population-2023", "ab:", "10.1")] == [[], [], [], []]
    for i in ("https://data.example/1", "urn:x:1", "10.5281/zenodo.1", "0f8fad5b-d9cb-469f-a165-70867728950e"):
        assert asked(i) == [f"DCATDataset::{i}"]


def test_a_miss_says_what_was_looked_for_and_not_that_the_catalog_lacks_it():
    got, names = _match({})
    assert got.status == match_mod.NOT_HELD and got.words == "not found under the names Resource Explorer looks for"
    assert all(n in got.detail for n in names) and len(names) == 3


def test_one_failed_lookup_is_could_not_check_unless_another_name_is_found():
    got, _ = _match({f"DCATDataset::{IRI}": TimeoutError("slow")})
    assert got.status == match_mod.COULD_NOT_CHECK and "TimeoutError" in got.detail and IRI in got.detail
    got, _ = _match({"OpenData::one": TimeoutError("slow"), "DCATDataset::urn:x:one": "g-1"})
    assert got.status == match_mod.ALREADY


def test_an_egeria_that_stops_answering_is_not_asked_for_every_name_of_every_row(monkeypatch):
    import resource_explorer.egeria_lookup as lookup_mod
    asked = []

    def read(_expert, name):
        asked.append(name)
        raise TimeoutError("slow")
    monkeypatch.setattr(lookup_mod, "guid_by_qualified_name", read)
    lookup = match_mod.EgeriaIdentifierLookup(connect=object)
    for i in range(25):
        assert match_mod.match_identifier(NoStore(), str(i), egeria_lookup=lookup, row=ROW).status == match_mod.COULD_NOT_CHECK
    assert len(asked) == match_mod.MAX_FAILURES_IN_A_ROW
