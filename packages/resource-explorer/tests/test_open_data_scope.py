"""od_scope: the scope a dataset's publisher states, beside the scope its own values show (scope.py). Pure: records and
stored profiles are built here; no portal and no registry."""
import pandas as pd
import pytest

from resource_explorer.open_data import analyses, scope, scope_facts
from resource_explorer.open_data import profile as prof_mod


def _record(start=None, end=None, place=None):
    extras = []
    if start:
        extras.append({"key": "temporal_start", "value": start})
    if end:
        extras.append({"key": "temporal_end", "value": end})
    if place:
        extras.append({"key": "spatial_coverage", "value": place})
    return {"slug": "ds", "record": {"extras": extras}}


def _dist(name, df, ratio=1.0):
    return {"name": name, "state": prof_mod.PROFILED, "words": "profiled",
            "scope_facts": scope_facts.of_frame(df, sample_ratio=ratio)}


def _profile(*dists):
    return {"ran_at": "2026-12-21T00:00:00Z", "distributions": list(dists)}


MONTHS = pd.DataFrame({"month": [f"2020-{m:02d}-01" for m in range(1, 13)], "admin1": ["North", "South"] * 6})


def _judge(ds, p):
    r = scope.judge(ds, p)
    return r, r.measures


def test_never_profiled_is_not_measured_and_says_to_profile_first():
    r, _ = _judge(_record("2020-01-01", "2020-12-31"), None)
    assert r.state == "not_measured" and "Open Data Profile" in r.summary


def test_stated_and_found_agree_side_by_side_with_the_column_named():
    r, m = _judge(_record("2020-01-01", "2020-12-31"), _profile(_dist("a.csv", MONTHS)))
    p = m["period"]
    assert r.state == "measured" and p["verdict"] == scope.AGREE and p["stated"] == "2020-01-01 to 2020-12-31"
    assert (p["found"]["earliest"], p["found"]["latest"], p["found"]["column"], p["found"]["grain"]) == \
        ("2020-01-01", "2020-12-01", "month", "month")
    assert p["found"]["dataCoverageStartTime"] == "2020-01-01" and not p["at_least"]
    assert "column month" in r.summary


def test_stated_and_found_that_disagree_are_shown_as_differing():
    _, m = _judge(_record("2015", "2022"), _profile(_dist("a.csv", MONTHS)))
    assert m["period"]["verdict"] == scope.DIFFER and "less than the stated period" in m["period"]["words"]
    _, m = _judge(_record("2020-03-01", "2020-06-30"), _profile(_dist("a.csv", MONTHS)))
    assert m["period"]["verdict"] == scope.DIFFER and "starts before" in m["period"]["words"]


def test_nothing_stated_still_shows_what_was_found():
    _, m = _judge(_record(), _profile(_dist("a.csv", MONTHS)))
    assert m["period"]["verdict"] == scope.NOTHING_STATED and m["period"]["found"]["earliest"] == "2020-01-01"
    assert m["place"]["verdict"] == scope.NOTHING_STATED and m["place"]["found"]["codes"][0]["distinct"] == 2


def test_a_part_read_is_at_least_and_names_what_was_not_read():
    not_read = {"name": "big.csv", "state": prof_mod.OVER_CAP, "words": "not profiled · over the cap"}
    r, m = _judge(_record("2015", "2022"), _profile(_dist("a.csv", MONTHS, ratio=0.5), not_read))
    assert m["period"]["at_least"] and m["period"]["verdict"] == scope.AGREE and "(at least)" in m["period"]["words"]
    assert r.summary.startswith("at least ") and "big.csv" in r.explanation and "a.csv" in r.explanation


def test_placeholders_are_left_out_and_counted():
    df = pd.DataFrame({"valid_from": ["1900-01-01", "2021-01-01", "2022-01-01", "9999-12-31"]})
    r, m = _judge(_record(), _profile(_dist("a.csv", df)))
    assert m["period"]["found"]["earliest"] == "2021-01-01" and m["period"]["found"]["latest"] == "2022-01-01"
    assert m["placeholders"] == {"1900-01-01": 1, "9999-12-31": 1} and "2 placeholder date(s) left out" in r.summary


def test_a_real_zero_is_nothing_found_but_nothing_read_is_could_not_tell():
    plain = pd.DataFrame({"name": ["a", "b"], "visits": [1, 2]})
    r, m = _judge(_record(), _profile(_dist("a.csv", plain)))
    assert r.state == "measured" and m["period"]["verdict"] == scope.NOTHING_FOUND
    assert m["place"]["verdict"] == scope.NOTHING_FOUND
    over = {"name": "big.csv", "state": prof_mod.OVER_CAP, "words": "not profiled · over the cap"}
    r, m = _judge(_record("2020", "2021"), _profile(over))
    assert r.state == "not_measured" and m["period"]["verdict"] == scope.COULD_NOT_TELL and "big.csv" in m["period"]["words"]
    r, m = _judge(_record(), _profile(_dist("a.csv", plain), over))
    assert m["period"]["verdict"] == scope.COULD_NOT_TELL, "a part read with no date column is not a zero"


def test_a_stated_period_the_data_has_no_date_for_differs():
    _, m = _judge(_record("2020", "2021"), _profile(_dist("a.csv", pd.DataFrame({"x": [1]}))))
    assert m["period"]["verdict"] == scope.DIFFER and "no column could be read as dates" in m["period"]["words"]


def test_the_column_with_the_most_real_dates_is_chosen_and_the_others_listed():
    df = pd.DataFrame({"updated": ["2024-05-01"] * 2 + [None] * 4,
                       "report_date": [f"2019-01-{d:02d}" for d in range(1, 7)]})
    _, m = _judge(_record(), _profile(_dist("a.csv", df)))
    assert m["period"]["found"]["column"] == "report_date"
    assert [o["column"] for o in m["other_date_columns"]] == ["updated"]


def test_coordinates_give_the_box_across_files():
    a = pd.DataFrame({"lat": [1.0, 2.0], "lon": [30.0, 31.0]})
    b = pd.DataFrame({"latitude": [-4.5], "longitude": [35.5]})
    r, m = _judge(_record(place="Kenya"), _profile(_dist("a.csv", a), _dist("b.csv", b)))
    assert m["place"]["found"]["bounds"] == {"min_latitude": -4.5, "max_latitude": 2.0,
                                             "min_longitude": 30.0, "max_longitude": 35.5}
    assert m["place"]["stated"] == "Kenya" and m["place"]["verdict"] == scope.COULD_NOT_TELL
    assert "lat -4.5 to 2" in r.summary


@pytest.mark.parametrize("text, bounds", [("2019-01-01T00:00:00 to 2020-06-30", ("2019-01-01", "2020-06-30")),
                                         ("2010/2015", ("2010", "2015")), ("ongoing", None)])
def test_a_stated_period_is_read_to_its_own_precision(text, bounds):
    assert scope._stated_bounds(text) == bounds


def test_the_runner_is_built_in_and_makes_no_portal_call():
    r = analyses.runner_for("od_scope")
    assert r is not None and r.calls({}) == 0


def test_a_date_column_not_read_as_dates_is_could_not_tell_naming_it():
    df = pd.DataFrame({"period": ["03/04/2020", "05/06/2020"], "x": [1, 2]})
    _, m = _judge(_record("2020", "2021"), _profile(_dist("a.csv", df)))
    p = m["period"]
    assert p["verdict"] == scope.COULD_NOT_TELL and "period" in p["words"] and "cannot be told apart" in p["words"]
    assert m["unread_date_columns"][0]["column"] == "period"


def test_an_unread_date_column_beside_a_read_one_is_named_in_the_explanation():
    df = pd.DataFrame({"month": ["2020-01-01", "2020-02-01"], "issued": ["03/04/2020", "05/06/2020"]})
    r, m = _judge(_record(), _profile(_dist("a.csv", df)))
    assert m["period"]["found"]["column"] == "month" and "Not read as dates: issued" in r.explanation


def test_the_summary_sets_the_stated_period_beside_the_found_one():
    r, _ = _judge(_record("2015", "2022"), _profile(_dist("a.csv", MONTHS)))
    assert "2020-01-01 to 2020-12-01" in r.summary and "stated: 2015 to 2022" in r.summary
    r, _ = _judge(_record(), _profile(_dist("a.csv", MONTHS)))
    assert "stated: nothing stated" in r.summary


def test_latitude_without_longitude_says_only_what_was_found():
    r, m = _judge(_record(), _profile(_dist("a.csv", pd.DataFrame({"lat": [1.5, 2.5]}))))
    assert m["place"]["found"]["bounds"] == {"min_latitude": 1.5, "max_latitude": 2.5}
    assert m["place"]["verdict"] == scope.NOTHING_STATED and "lat 1.5 to 2.5" in r.summary and "long" not in r.summary


def test_a_place_whose_own_period_is_shorter_is_named_against_the_stated_period():
    rows = [(g, y) for g in ("NL", "RO") for y in range(2011, 2024)] + [("UK", y) for y in range(2011, 2019)]
    df = pd.DataFrame(rows, columns=["geo", "TIME_PERIOD"])
    r, m = _judge(_record("2011", "2023"), _profile(_dist("leukaemia.csv", df)))
    assert m["period"]["verdict"] == scope.AGREE
    codes = m["place"]["found"]["codes"][0]
    assert codes["shorter"] == [{"code": "UK", "earliest": "2011", "latest": "2018"}]
    assert "places with a shorter period: UK (2011 to 2018)" in r.summary


def test_a_record_that_states_only_a_start_is_compared_on_its_start_only():
    df = pd.DataFrame({"year": list(range(2000, 2024))})
    r, m = _judge(_record(start="2000"), _profile(_dist("incidence.csv", df)))
    assert m["period"]["stated"] == "from 2000" and m["period"]["verdict"] == scope.AGREE
    assert "states only a start (2000)" in m["period"]["words"] and "stated: from 2000" in r.summary
    _, early = _judge(_record(start="2005"), _profile(_dist("incidence.csv", df)))
    assert early["period"]["verdict"] == scope.DIFFER and "before the stated start (2005)" in early["period"]["words"]


def test_a_record_that_states_only_an_end_is_compared_on_its_end_only():
    df = pd.DataFrame({"year": list(range(2011, 2019))})
    _, m = _judge(_record(end="2018"), _profile(_dist("deaths.csv", df)))
    assert m["period"]["stated"] == "to 2018" and m["period"]["verdict"] == scope.AGREE
