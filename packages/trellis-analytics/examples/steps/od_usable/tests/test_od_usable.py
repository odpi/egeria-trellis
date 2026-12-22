"""The add-on against a stand-in reader: Eurostat-shaped facts (NL and RO 2011 to 2023, UK only to 2018)."""
from types import SimpleNamespace

from od_usable.step import OLD_HOST, run


def _facts(commercial=True, profiled=True, stated_period="2011 to 2023", read="whole", uk=("2011", "2018"), kept=True):
    cols = [{"kind": "date", "earliest": "2011", "latest": "2023", "dated": 34},
            {"kind": "place_code", "codes": ["NL", "RO", "UK"],
             "periods": {"column": "TIME_PERIOD", "by_code": {"NL": {"earliest": "2011", "latest": "2023"},
                                                               "RO": {"earliest": "2011", "latest": "2023"},
                                                               **({"UK": {"earliest": uk[0], "latest": uk[1]}} if uk else {})}}}]
    if not kept:
        cols[1] = {"kind": "place_code", "codes": [], "codes_kept": False}
    return {"found": True,
            "record": {"licence": {"commercial": commercial},
                       "stated": {"period": stated_period, "places": "Europe", "cadence": ""}},
            "profile": {"distributions": [{"scope_facts": {"columns": cols, "read": read}}]} if profiled else None}


def _run(facts, need, ods=None):
    reader = ods or SimpleNamespace(open_data_facts=lambda slug: facts.get(slug, {"found": False}))
    out = run(SimpleNamespace(parameters=need, ods=reader, members=[("open_data", s) for s in facts], set_slug="wl"))
    return {r["scope"]: r for r in out}


NEED = {"need_period": "2012-2020", "need_places": "NL,UK", "need_commercial": "yes"}


def test_a_place_the_data_stops_early_for_makes_it_usable_in_part():
    r = _run({"eurostat": _facts()}, NEED)["eurostat"]
    assert r["value"]["Verdict"] == "usable in part" and r["value"]["In Part"] == "UK only 2011 to 2018"


def test_a_licence_without_commercial_use_is_not_usable_with_the_ground():
    r = _run({"eurostat": _facts(commercial=False)}, NEED)["eurostat"]
    assert r["value"]["Verdict"] == "not usable" and "does not allow commercial use" in r["summary"]


def test_an_unsaid_licence_and_an_unprofiled_dataset_could_not_tell_with_reasons():
    facts = _facts(commercial=None, profiled=False)
    r = _run({"scot": facts}, NEED)["scot"]
    assert r["state"] == "not_established" and r["value"]["Verdict"] == "could not tell"
    assert "commercial use" in r["reason"] and "the data was not profiled" in r["reason"]
    assert "(stated)" in r["value"]["Period"]


def test_no_need_set_shows_the_scope_and_asks_for_the_need():
    r = _run({"eurostat": _facts()}, {})["eurostat"]
    assert "no need is set" in r["reason"] and "2011 to 2023 (found)" in r["reason"]


def test_an_older_host_is_said_in_words_and_the_roll_up_counts():
    out = _run({"a": _facts()}, NEED, ods=SimpleNamespace())
    assert out["a"]["reason"] == OLD_HOST and out["wl"]["summary"] == "1 could not tell"


def test_one_stated_date_is_not_read_as_a_span():
    r = _run({"scot": _facts(profiled=False, stated_period="2000")}, NEED)["scot"]
    assert r["value"]["Verdict"] == "could not tell"
    assert "the publisher states only '2000', not a start and an end" in r["reason"]


def test_some_of_the_places_is_usable_in_part_naming_which_and_none_of_them_says_so():
    part = _run({"e": _facts(read="part", uk=None)}, NEED)["e"]
    assert part["value"]["Verdict"] == "usable in part"
    assert part["value"]["In Part"].startswith("has NL of NL, UK; no rows for UK in what was read")
    whole = _run({"e": _facts(uk=None)}, NEED)["e"]
    assert whole["value"]["In Part"] == "has NL of NL, UK; no rows for UK"
    none = _run({"e": _facts()}, {**NEED, "need_places": "CA,US"})["e"]
    assert none["value"]["Verdict"] == "not usable" and "no rows for CA, US" in none["summary"]
    unsure = _run({"e": _facts(read="part")}, {**NEED, "need_places": "CA"})["e"]
    assert unsure["value"]["Verdict"] == "could not tell" and "no rows for CA in what was read" in unsure["reason"]


def test_a_place_with_no_date_in_its_rows_is_could_not_tell():
    r = _run({"e": _facts(uk=(None, None))}, NEED)["e"]
    assert r["value"]["Verdict"] == "could not tell" and "UK: no date read in its rows" in r["reason"]


def test_why_place_codes_are_unknown_is_said_and_no_raw_token_is_shown():
    r = _run({"e": _facts(kept=False)}, NEED)["e"]
    assert "more place codes than are kept" in r["reason"]
    facts = _facts(profiled=False, stated_period="2011-2023")
    facts["record"]["stated"]["places"] = "not_reported"
    r = _run({"s": facts}, NEED)["s"]
    assert "the data was not profiled (the publisher states: nothing)" in r["reason"]
    assert "not_reported" not in r["reason"] and "2011 to 2023 (stated)" in r["value"]["Period"]


def test_eurostat_against_coco_names_the_places_it_has_and_the_uk_cut_off():
    r = _run({"eurostat": _facts()}, {**NEED, "need_period": "2018-2022", "need_places": "UK,NL,RO,CA"})["eurostat"]
    assert r["value"]["Verdict"] == "usable in part"
    assert r["summary"] == ("usable in part: has UK, NL, RO of UK, NL, RO, CA; no rows for CA; UK only 2011 to 2018")


def test_a_dataset_with_no_file_profiled_says_so_once_with_the_profiles_words():
    facts = _facts()
    facts["profile"] = {"distributions": [
        {"name": "Dataset", "state": "over_cap", "words": "not profiled · over the cap (longer than the 50.0 MB cap)"},
        {"name": "Dataset", "state": "format_not_read", "words": "not profiled · format xml is not read here"}]}
    facts["record"]["stated"]["period"] = "not_reported"
    r = _run({"canada": facts}, {**NEED, "need_places": "UK,NL,RO,CA"})["canada"]
    assert r["value"]["Verdict"] == "could not tell"
    assert r["reason"].count("no data file was profiled") == 1 and "over the cap" in r["reason"]
    assert "no place code column" not in r["reason"]


def _scotland(read="part"):
    cols = [{"kind": "date", "earliest": "2000", "latest": "2024", "dated": 100},
            {"kind": "place_code", "codes": ["S92000003"],
             "periods": {"column": "Year", "by_code": {"S92000003": {"earliest": "2000", "latest": "2024"}}}},
            {"kind": "place_code", "codes": ["North of Scotland", "West of Scotland"],
             "periods": {"column": "Year", "by_code": {"North of Scotland": {"earliest": "2000", "latest": "2024"},
                                                       "West of Scotland": {"earliest": "2000", "latest": "2024"}}}}]
    return {"found": True, "record": {"licence": {"commercial": True}, "stated": {"period": "not_reported", "places": "not_reported"}},
            "profile": {"distributions": [{"scope_facts": {"columns": cols, "read": read}}]}}


def test_a_scottish_code_is_read_as_lying_in_the_uk_and_never_as_the_whole_uk():
    r = _run({"scot": _scotland()}, {**NEED, "need_period": "2018-2022", "need_places": "UK,NL,RO,CA"})["scot"]
    assert r["value"]["Verdict"] == "usable in part"
    assert r["value"]["In Part"] == "has UK of UK, NL, RO, CA; no rows for NL, RO, CA in what was read; UK: Scotland only"
    only_uk = _run({"scot": _scotland(read="whole")}, {**NEED, "need_places": "UK"})["scot"]
    assert only_uk["value"]["Verdict"] == "usable in part" and only_uk["value"]["In Part"] == "UK: Scotland only"
    assert _run({"scot": _scotland(read="whole")}, {**NEED, "need_places": "NL"})["scot"]["value"]["Verdict"] == "not usable"


def test_no_file_profiled_with_a_stated_period_still_checks_the_places():
    facts = _facts(stated_period="2011 to 2023")
    facts["profile"] = {"distributions": [{"name": "Dataset", "state": "over_cap",
                                           "words": "not profiled · over the cap (longer than the 50.0 MB cap)"}]}
    r = _run({"x": facts}, NEED)["x"]
    assert r["value"]["Verdict"] == "could not tell" and "places: no data file was profiled" in r["reason"]


def test_a_nation_keeps_its_own_years_and_the_whole_uk_code_is_the_uk():
    early = _scotland(read="whole")
    early["profile"]["distributions"][0]["scope_facts"]["columns"][1]["periods"]["by_code"]["S92000003"] = {
        "earliest": "2000", "latest": "2005"}
    r = _run({"s": early}, {**NEED, "need_period": "2018-2022", "need_places": "UK"})["s"]
    assert "UK: Scotland only, 2000 to 2005" in r["value"]["In Part"]
    nodate = _scotland(read="whole")
    nodate["profile"]["distributions"][0]["scope_facts"]["columns"] = [
        {"kind": "date", "earliest": "2000", "latest": "2024", "dated": 1},
        {"kind": "place_code", "codes": ["S92000003"], "periods": {"column": "Year", "by_code": {"S92000003": {"earliest": None}}}}]
    r = _run({"s": nodate}, {**NEED, "need_period": "2018-2022", "need_places": "UK"})["s"]
    assert r["value"]["Verdict"] == "could not tell" and "UK: Scotland only, and no date read in its rows" in r["reason"]
    uk = _scotland(read="whole")
    uk["profile"]["distributions"][0]["scope_facts"]["columns"][1] = {
        "kind": "place_code", "codes": ["K02000001"], "periods": {"column": "Year", "by_code": {"K02000001": {"earliest": "2000", "latest": "2024"}}}}
    assert _run({"u": uk}, {**NEED, "need_period": "2018-2022", "need_places": "UK"})["u"]["value"]["Verdict"] == "usable"
