"""Open data scope facts: what a dataset's own values say about its period, grain, gaps and places (scope_facts.py)."""
import pandas as pd
import pytest

from resource_explorer.open_data import scope_facts as sf


def _one(df, name, **kw):
    (fact,) = [c for c in sf.of_frame(df, **kw)["columns"] if c["column_name"] == name]
    return fact


def test_a_daily_column_gives_its_period_grain_and_gaps():
    days = pd.date_range("2024-01-01", "2024-01-31", freq="D").delete(list(range(9, 14)) + [20])
    f = _one(pd.DataFrame({"report_date": days.strftime("%Y-%m-%d")}), "report_date")
    assert (f["kind"], f["earliest"], f["latest"], f["grain"]) == ("date", "2024-01-01", "2024-01-31", "day")
    assert f["periods_present"] == 25 and f["periods_missing"] == 6
    assert f["largest_gaps"][0] == {"from": "2024-01-10", "to": "2024-01-14", "periods": 5}
    assert f["largest_gaps"][1]["periods"] == 1


def test_placeholder_dates_are_left_out_of_the_period_and_counted_by_value():
    vals = ["1900-01-01", "2020-03-01", "2020-04-01", "9999-12-31", "9999-12-31", "2020-06-01"]
    f = _one(pd.DataFrame({"period": vals}), "period")
    assert f["earliest"] == "2020-03-01" and f["latest"] == "2020-06-01"
    assert f["placeholders"] == {"1900-01-01": 1, "9999-12-31": 2}
    assert f["grain"] == "month" and f["periods_missing"] == 1
    assert f["dated"] == 6 and f["not_dates"] == 0


def test_a_value_that_is_not_a_date_is_counted_not_dated():
    vals = [f"2020-{m:02d}-01" for m in range(1, 13)] * 2 + ["unknown"]
    f = _one(pd.DataFrame({"period": vals}), "period")
    assert f["dated"] == 24 and f["not_dates"] == 1 and f["values_read"] == 25


def test_only_placeholders_is_no_period_never_a_made_up_one():
    f = _one(pd.DataFrame({"end_date": ["9999-12-31", "9999-12-31"]}), "end_date")
    assert f["earliest"] is None and f["latest"] is None and f["placeholders"] == {"9999-12-31": 2}


@pytest.mark.parametrize("dates, grain", [
    (["2021-01-01", "2023-01-01"], "year"),
    (["2021-01-01", "2021-04-01", "2021-10-01"], "quarter"),
    (["2021-01-01", "2021-02-01"], "month"),
    (["2024-01-01", "2024-01-08", "2024-01-22"], "week"),
    (["2024-01-01", "2024-01-03"], "day"),
    (["2024-01-01T10:15:00", "2024-01-01T11:00:00"], "sub-day"),
])
def test_the_grain_is_measured_from_the_values(dates, grain):
    assert _one(pd.DataFrame({"when": dates}), "when")["grain"] == grain


def test_a_year_held_as_a_number_is_a_year_column_with_its_gaps():
    f = _one(pd.DataFrame({"year": [2015, 2016, 2019, 2019]}), "year")
    assert (f["earliest"], f["latest"], f["grain"], f["periods_missing"]) == ("2015", "2019", "year", 2)


def test_a_number_not_named_as_a_year_is_not_read_as_dates():
    assert sf.of_frame(pd.DataFrame({"count": [2015, 2016]}))["columns"] == []


def test_latitude_and_longitude_give_their_limits_and_count_the_impossible():
    df = pd.DataFrame({"Latitude": [10.5, -3.0, 95.0], "lng": [100.0, -170.0, 30.0]})
    lat, lon = _one(df, "Latitude"), _one(df, "lng")
    assert (lat["min"], lat["max"], lat["out_of_range"]) == (-3.0, 10.5, 1)
    assert (lon["min"], lon["max"], lon["out_of_range"]) == (-170.0, 100.0, 0)


def test_place_codes_keep_the_codes_only_while_they_are_few():
    few = _one(pd.DataFrame({"country_code": ["KE", "UG", "KE"]}), "country_code")
    assert few["distinct"] == 2 and few["codes"] == ["KE", "UG"] and few["codes_kept"]
    many = _one(pd.DataFrame({"county": [f"C{i}" for i in range(sf.MAX_CODES_KEPT + 1)]}), "county")
    assert many["distinct"] == sf.MAX_CODES_KEPT + 1 and many["codes"] == [] and not many["codes_kept"]


def test_a_part_read_says_so():
    out = sf.of_frame(pd.DataFrame({"d": ["2024-01-01"]}), sample_ratio=0.4)
    assert out["read"] == "part" and "part of the file" in out["words"]


def test_no_rows_are_kept():
    df = pd.DataFrame({"report_date": ["2024-01-01", "2024-01-02"], "notes": ["secret a", "secret b"],
                       "value": [1, 2]})
    out = sf.of_frame(df)
    assert [c["column_name"] for c in out["columns"]] == ["report_date"]
    assert "secret" not in repr(out)


def test_an_unreadable_file_is_not_measured_with_a_reason(tmp_path):
    p = tmp_path / "x.parquet"
    p.write_bytes(b"not parquet")
    out = sf.of_file(p, "parquet")
    assert out["state"] == sf.NOT_MEASURED and out["words"]


def test_a_csv_on_disk_is_read_as_its_profile_reads_it(tmp_path):
    p = tmp_path / "x.csv"
    p.write_text("date,admin1\n2024-01-01,North\n2024-02-01,South\n")
    out = sf.of_file(p, "csv")
    assert out["state"] == sf.MEASURED and out["rows_read"] == 2 and out["read"] == "whole"
    assert {c["column_name"]: c["kind"] for c in out["columns"]} == {"date": "date", "admin1": "place_code"}


@pytest.mark.parametrize("name", ["admin1", "ADM2_PCODE", "iso3", "state_fips"])
def test_open_data_place_code_names_are_read_as_places(name):
    assert _one(pd.DataFrame({name: ["A", "B"]}), name)["kind"] == "place_code"


@pytest.mark.parametrize("vals, earliest, latest, form", [
    (["20200315", "20200401"], "2020-03-15", "2020-04-01", "YYYYMMDD"),
    (["Jan 2020", "March 2020", "Feb. 2020"], "2020-01-01", "2020-03-01", "a month named"),
    (["15/03/2020", "01/04/2020"], "2020-03-15", "2020-04-01", "day first"),
    (["03/15/2020", "04/01/2020"], "2020-03-15", "2020-04-01", "month first"),
    (["15-03-2020", "01-04-2020"], "2020-03-15", "2020-04-01", "dates with dashes, day first"),
    (["15.03.2020", "01.04.2020"], "2020-03-15", "2020-04-01", "dates with dots, day first"),
])
def test_unambiguous_date_forms_are_read_and_the_form_is_said(vals, earliest, latest, form):
    f = _one(pd.DataFrame({"period": vals}), "period")
    assert (f["kind"], f["earliest"], f["latest"]) == ("date", earliest, latest) and form in f["basis"]


def test_a_whole_number_date_is_read():
    f = _one(pd.DataFrame({"report_date": [20200315, 20200401]}), "report_date")
    assert (f["earliest"], f["latest"]) == ("2020-03-15", "2020-04-01")


@pytest.mark.parametrize("vals, why", [
    (["03/04/2020", "05/06/2020"], "cannot be told apart"),
    (["13/04/2020", "05/14/2020"], "day first in some values and the month first in others"),
    (["Q1 2020", "Q2 2020"], "no date form read here"),
])
def test_a_dated_column_that_cannot_be_read_without_a_guess_is_said_not_dropped(vals, why):
    f = _one(pd.DataFrame({"period": vals}), "period")
    assert f["kind"] == "date_unread" and why in f["why"] and "earliest" not in f


def test_a_single_date_gets_no_grain_and_no_gaps():
    f = _one(pd.DataFrame({"as_of": ["2024-06-30", "2024-06-30"]}), "as_of")
    assert (f["earliest"], f["latest"], f["grain"], f["periods_missing"]) == ("2024-06-30", "2024-06-30", "", None)


@pytest.mark.parametrize("name", ["period", "value_a"])
def test_day_and_month_with_dashes_or_dots_are_read_whatever_the_column_is_named(name):
    for vals in (["15-03-2020", "01-04-2020"], ["15.03.2020", "01.04.2020"]):
        f = _one(pd.DataFrame({name: vals}), name)
        assert (f["kind"], f["earliest"], f["latest"]) == ("date", "2020-03-15", "2020-04-01"), vals


def test_dashes_or_dots_that_cannot_be_told_apart_are_said():
    f = _one(pd.DataFrame({"x": ["03.04.2020", "05.06.2020"]}), "x")
    assert f["kind"] == "date_unread" and "dates with dots whose day and month cannot be told apart" in f["why"]


def _sdmx(uk_to=2018):
    """An SDMX-CSV-shaped frame as Eurostat's leukaemia deaths by region: geo codes, TIME_PERIOD years, OBS_VALUE."""
    rows = [(g, y) for g in ("NL", "RO") for y in range(2011, 2024)] + [("UK", y) for y in range(2011, uk_to + 1)]
    df = pd.DataFrame(rows, columns=["geo", "TIME_PERIOD"])
    df["OBS_VALUE"] = 1.0
    return df


def test_sdmx_years_in_a_column_named_as_a_date_are_read_as_years():
    f = _one(_sdmx(), "TIME_PERIOD")
    assert (f["kind"], f["earliest"], f["latest"], f["grain"]) == ("date", "2011", "2023", "year")
    assert "named as a date" in f["basis"]


def test_geo_is_a_place_code_column_when_its_values_look_like_codes_and_not_otherwise():
    assert _one(_sdmx(), "geo")["codes"] == ["NL", "RO", "UK"]
    wkt = pd.DataFrame({"geo": ["POINT (5.1 52.0)", "POINT (26.1 44.4)"]})
    assert not [c for c in sf.of_frame(wkt)["columns"] if c["column_name"] == "geo"]


def test_each_place_keeps_its_own_period_in_the_main_date_column():
    p = _one(_sdmx(), "geo")["periods"]
    assert p["column"] == "TIME_PERIOD"
    assert p["by_code"]["NL"] == {"earliest": "2011", "latest": "2023", "rows": 13}
    assert p["by_code"]["UK"] == {"earliest": "2011", "latest": "2018", "rows": 8}


def test_a_place_with_no_date_in_its_rows_says_so_and_more_than_the_cap_keeps_no_periods():
    df = pd.DataFrame({"admin1": ["North", "North", "South"], "month": ["2020-01-01", "2020-02-01", None]})
    by = _one(df, "admin1")["periods"]["by_code"]
    assert by["South"] == {"earliest": None, "latest": None, "rows": 1, "words": "no date read in this place's rows"}
    many = pd.DataFrame({"admin1": [f"R{i}" for i in range(60)], "month": ["2020-01-01"] * 60})
    assert "periods" not in _one(many, "admin1")


def test_a_place_is_read_in_the_day_and_month_order_the_whole_column_settled():
    north = [f"{d:02d}/03/2021" for d in range(1, 29)]
    df = pd.DataFrame({"admin1": ["North"] * 28 + ["South"] * 2, "date": [*north, "02/04/2021", "05/06/2021"]})
    by = _one(df, "admin1")["periods"]["by_code"]
    assert by["South"] == {"earliest": "2021-04-02", "latest": "2021-06-05", "rows": 2}
