"""Coverage and cadence that a portal states in its own fields: opendata.nhs.scot's `nhs_coverage` sentence and
`nhs_frequency`, open.canada.ca's `frequency`. A sentence is shown as written; only a plain
"Covers ... since YYYY" is read from it."""
import pandas as pd
import pytest

from resource_explorer.open_data import fit, publish, scope, scope_facts
from resource_explorer.open_data import profile as prof_mod
from resource_explorer.open_data.absence import NOT_REPORTED

CANCER = "Covers all registered cancer incidence in Scotland since 2000."


def _ds(**record):
    return {"slug": "ds", "title": "T", "identifier": "i", "licence_id": NOT_REPORTED, "record": record}


@pytest.mark.parametrize("text,period", [
    (CANCER, "since 2000"),
    ("Covers births in Scotland since 1997/98.", "since 1997"),
    ("Covers Primary Care Out of Hours activity since April 2014.", "since 2014"),
    ("Covers all deaths in Scotland since Financial Year 2016/17.", "since 2016"),
    ("All NHS Boards. Covers births in Scotland since 1997.", "since 1997"),
    ("All deaths in Scotland since Financial Year 2016/17.", NOT_REPORTED),       # does not say it is what the data covers
    ("Hospitals open in Scotland since 1948.", NOT_REPORTED),
    ("Covers hospitals open since 1948.", NOT_REPORTED),
    ("Covers all practices that closed since 2015.", NOT_REPORTED),
    ("Covers patients registered in Fife since 2010.", NOT_REPORTED),
    ("Covers all boards, using one system since 2015.", NOT_REPORTED),
    ("Covers all NHS Boards. One system has been used since 2015.", NOT_REPORTED),
    ("Covers births in Scotland since 1997 for some boards.", NOT_REPORTED),
    ("Covers all Emergency Department activity since week ending 22 February 2015", "since 2015"),
    ("Data covers all Health Boards in Scotland since quarter ending September 2015.", "since 2015"),
    ("Covers attendances since June 2007, and since January 2018 for demographics.", NOT_REPORTED),     # two starts
    ("The method changed since 2015.", NOT_REPORTED),
    ("Island boards are not included since 2012.", NOT_REPORTED),
    ("Hospitals in Scotland from 1996/97 to 2025/26", NOT_REPORTED),       # not "since": shown, not read
    ("Since week commencing 20 April, samples have been collected.", NOT_REPORTED),
    ("Covers all NHS Boards in Scotland.", NOT_REPORTED),
])
def test_only_one_clear_since_year_is_read_as_the_stated_start(text, period):
    rec = {"nhs_coverage": text}
    cov = fit.coverage_of(rec)
    assert cov["period"] == period and cov["places"] == NOT_REPORTED        # a sentence is never reported as a place
    assert fit.coverage_side(rec) == ("start" if period != NOT_REPORTED else "")
    assert fit.coverage_statement(rec) == text


def test_the_records_own_dates_come_before_the_sentence():
    rec = {"nhs_coverage": CANCER, "extras": [{"key": "temporal_start", "value": "2005"}, {"key": "temporal_end", "value": "2010"}]}
    assert fit.coverage_of(rec)["period"] == "2005 to 2010" and fit.coverage_side(rec) == ""


@pytest.mark.parametrize("value", [None, "", "  ", 5, ["x"], "n/a"])
def test_an_empty_or_odd_coverage_field_states_nothing(value):
    assert fit.coverage_statement({"nhs_coverage": value}) is None and fit.coverage_side({"nhs_coverage": value}) == ""


@pytest.mark.parametrize("record,cadence", [
    ({"frequency": "P1Y"}, "P1Y"), ({"nhs_frequency": "Annual"}, "Annual"), ({"frequency": "unknown"}, NOT_REPORTED),
    ({"frequency": "P1Y", "extras": [{"key": "update_frequency", "value": "monthly"}]}, "monthly")])
def test_the_stated_cadence_of_the_two_portals(record, cadence):
    assert fit.coverage_of(record)["cadence"] == cadence


@pytest.mark.parametrize("want,status", [("2019-2023", fit.COULD_NOT_CHECK), ("1990-1995", fit.DOES_NOT_FIT), ("1995-2001", fit.COULD_NOT_CHECK)])
@pytest.mark.parametrize("record", [{"nhs_coverage": CANCER}, {"extras": [{"key": "temporal_start", "value": "2000"}]}])
def test_a_start_with_no_end_never_drops_a_later_request(record, want, status):
    """Read as the one year 2000, "since 2000" dropped a dataset from a request for 2019-2023."""
    assert fit.fit_row(_ds(**record), fit.DataRequest(period=want))["cells"]["period"]["status"] == status


@pytest.mark.parametrize("text", ["Hospitals open in Scotland since 1948.", "Covers all practices that closed since 2015.",
                                  "All boards use one system since 2015."])
def test_a_since_that_dates_something_else_never_drops_a_dataset(text):
    row = fit.fit_row(_ds(nhs_coverage=text), fit.DataRequest(period="1940-1945"))
    assert row["cells"]["period"]["status"] == fit.COULD_NOT_CHECK and row["verdict"] != fit.DROPPED


def test_an_end_with_no_start_drops_only_a_later_request():
    rec = {"extras": [{"key": "temporal_end", "value": "2010"}]}
    status = lambda p: fit.fit_row(_ds(**rec), fit.DataRequest(period=p))["cells"]["period"]["status"]  # noqa: E731
    assert status("2015") == fit.DOES_NOT_FIT and status("2005") == fit.COULD_NOT_CHECK


@pytest.mark.parametrize("text,place,status", [
    (CANCER, "Scotland", fit.FITS), ("All dispensers", "Scotland", fit.COULD_NOT_CHECK),
    ("Covers the UK, excluding Scotland", "Scotland", fit.COULD_NOT_CHECK), (CANCER, "Texas", fit.COULD_NOT_CHECK)])
def test_a_coverage_sentence_can_name_the_place_and_never_rules_one_out(text, place, status):
    assert fit.fit_row(_ds(nhs_coverage=text), fit.DataRequest(places=[place]))["cells"]["place"]["status"] == status


def _profile(years):
    df = pd.DataFrame({"year": years, "region": ["S08000015", "S08000016"] * (len(years) // 2)})
    return {"ran_at": "2026-12-22T00:00:00Z", "distributions": [{"name": "a.csv", "state": prof_mod.PROFILED, "words": "profiled",
                                                                "scope_facts": scope_facts.of_frame(df, sample_ratio=1.0)}]}


def test_the_scope_check_sets_the_stated_start_and_the_sentence_beside_what_was_found():
    r = scope.judge(_ds(nhs_coverage=CANCER), _profile([2000, 2001, 2002, 2003]))
    p = r.measures["period"]
    assert p["stated"] == "since 2000" and p["verdict"] == scope.AGREE and "no end is stated" in p["words"]
    assert r.measures["place"]["stated"] is None and r.measures["place"]["coverage"] == CANCER
    assert "stated: since 2000" in r.summary and CANCER in r.summary
    r = scope.judge(_ds(nhs_coverage=CANCER), _profile([1998, 1999, 2000, 2001]))
    assert r.measures["period"]["verdict"] == scope.DIFFER


def test_before_the_profile_the_sentence_is_already_shown():
    r = scope.judge(_ds(nhs_coverage=CANCER), None)
    assert r.measures["stated"] == {"period": "since 2000", "places": None, "coverage": CANCER}


def test_the_published_asset_carries_the_portals_words():
    got = publish.asset_body(_ds(nhs_coverage=CANCER, nhs_frequency="Annual"))["properties"]["additionalProperties"]
    assert got["coveragePeriod"] == "since 2000" and got["coverageStatement"] == CANCER and got["updateCadence"] == "Annual"
    assert "coveragePlace" not in got
    props = publish.scope_body(_ds(nhs_coverage=CANCER))["properties"]
    assert "dataCoverageStartTime" not in props and props["additionalProperties"]["period"] == "since 2000"
