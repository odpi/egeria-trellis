"""The add-on against a stand-in reader: Eurostat-shaped facts (NL and RO 2011 to 2023, UK only to 2018)."""
from types import SimpleNamespace

from od_usable.step import OLD_HOST, run


def _facts(commercial=True, profiled=True, stated_period="2011 to 2023"):
    cols = [{"kind": "date", "earliest": "2011", "latest": "2023", "dated": 34},
            {"kind": "place_code", "codes": ["NL", "RO", "UK"],
             "periods": {"column": "TIME_PERIOD", "by_code": {"NL": {"earliest": "2011", "latest": "2023"},
                                                               "RO": {"earliest": "2011", "latest": "2023"},
                                                               "UK": {"earliest": "2011", "latest": "2018"}}}}]
    return {"found": True,
            "record": {"licence": {"commercial": commercial},
                       "stated": {"period": stated_period, "places": "Europe", "cadence": ""}},
            "profile": {"distributions": [{"scope_facts": {"columns": cols}}]} if profiled else None}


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


def test_an_unsaid_licence_and_no_place_codes_could_not_tell_with_reasons():
    facts = _facts(commercial=None, profiled=False)
    r = _run({"scot": facts}, NEED)["scot"]
    assert r["state"] == "not_established" and r["value"]["Verdict"] == "could not tell"
    assert "commercial use" in r["reason"] and "no place codes" in r["reason"]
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
