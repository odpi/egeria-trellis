"""The Analytic Library's open_data_facts read (egeria-trellis-analytics 0.9), as Resource Explorer answers it: through
the step host's read-only reader, from the stored record, the newest stored profile and the stored open data results.
It keeps the seam's promise: no portal call (every socket is shut for the read) and never a row or a column's values."""
from __future__ import annotations

import json
import socket

import pytest

from tests.test_open_data import reg, store  # noqa: F401 - fixtures
from tests.test_open_data_profile import (  # noqa: F401 - fixtures and helpers
    A,
    _no_egeria_catalog,
    _run,
    listed,
)


def _facts(registry, slug):
    from resource_explorer.surveyors.survey_step_host import step_reader

    with step_reader(registry.database_url) as ods:
        return ods.open_data_facts(slug)


@pytest.fixture
def no_network(monkeypatch):
    """Any connection out of this process fails the test: the read must reach nothing but the registry file."""
    def refuse(*_a, **_k):
        raise AssertionError("open_data_facts tried to open a network connection")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def test_a_dataset_the_host_does_not_hold_is_not_found(store):  # noqa: F811
    assert _facts(store.registry, "no-such-dataset") == {"found": False}


def test_the_record_profile_and_results_come_from_what_is_stored_with_no_portal_call_and_no_rows(store, listed, monkeypatch):  # noqa: F811
    from resource_explorer.workflows.analysis import run_open_data_analysis

    _run(store, listed)
    slug = next(d["slug"] for d in store.datasets_in_work_list(listed) if A in str(d.get("identifier")))
    assert run_open_data_analysis(slug, "od_cadence_kept", registry=store.registry).status == "ok"
    ds = store.get_dataset(slug)

    def refuse(*_a, **_k):
        raise AssertionError("open_data_facts tried to open a network connection")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    got = _facts(store.registry, slug)

    assert got["found"] is True
    rec = got["record"]
    assert (rec["title"], rec["licence_id"], rec["modified"]) == (ds["title"], ds["licence_id"], ds["modified"])
    assert rec["licence"] == ds["licence"]
    assert set(rec["stated"]) == {"period", "places", "cadence"}
    dists = got["profile"]["distributions"]
    assert dists and all(d["state"] and d["words"] for d in dists)
    profiled = [d for d in dists if d["state"] == "profiled"]
    assert profiled and all(isinstance(d["rows"], int) for d in profiled)
    # never a column's values or a row: the CSV's own cells are not anywhere in what a step is given, except a place code
    # column's codes (up to 50), which the scope facts keep by design ("Leeds" and "York" in the city column)
    text = json.dumps(got)
    for cell in ("Ada", "ada@example.org", "bo@example.org"):
        assert cell not in text, cell
    places = [c for d in dists for c in (d.get("scope_facts") or {}).get("columns") or [] if c.get("kind") == "place_code"]
    kept = {code for c in places for code in c.get("codes") or []}
    for d in dists:
        for c in (d.get("scope_facts") or {}).get("columns") or []:
            if c.get("kind") != "place_code":
                assert not kept & set(map(str, c.values())), c
    assert "Leeds" in kept
    assert all(set(d) <= {"name", "format", "state", "words", "rows", "sample_ratio", "scope_facts"} for d in dists)
    assert got["results"]["od_cadence_kept"]["state"] and got["results"]["od_cadence_kept"]["summary"]
    # a result's measures: the analysis's own named keys only, and none of them dropped
    stored = store.registry.query_step_annotations("open_data", slug, "od_cadence_kept")[1][0]
    kept = stored["detail"]["additionalProperties"]["measures"]
    assert got["results"]["od_cadence_kept"]["measures"] == kept


def test_before_any_profile_the_profile_is_none_and_nothing_has_run(store, listed, no_network):  # noqa: F811
    slug = store.datasets_in_work_list(listed)[0]["slug"]
    got = _facts(store.registry, slug)
    assert got["found"] is True and got["profile"] is None and got["results"] == {}


def test_the_readers_open_data_names_are_resource_explorers():
    from trellis_analytics_re.ods import OdsReader

    from resource_explorer.open_data import profile
    from resource_explorer.open_data.absence import NOT_REPORTED

    assert (OdsReader.OPEN_DATA_PROFILE_STEP, OdsReader.OPEN_DATA_ENTITY) == (profile.STEP_KEY, profile.ENTITY_TYPE)
    assert OdsReader.NOT_REPORTED == NOT_REPORTED


@pytest.mark.parametrize("extras", [
    [],
    [{"key": "temporal_start", "value": "2020-01-01"}, {"key": "temporal_end", "value": "2021-12-31"}],
    [{"key": "Temporal_Coverage", "value": "2015/2022"}, {"key": "spatial", "value": "Kenya"}],
    [{"key": "temporal_end", "value": "2024"}, {"key": "update_frequency", "value": "monthly"},
     {"key": "geographic_coverage", "value": "  "}],
])
def test_the_readers_stated_facts_are_read_as_resource_explorer_reads_them(extras):
    from trellis_analytics_re.ods import OdsReader

    from resource_explorer.open_data.fit import coverage_of

    record = {"extras": extras}
    want = coverage_of(record)
    assert OdsReader._open_data_stated(OdsReader.__new__(OdsReader), record) == {k: want[k] for k in ("period", "places", "cadence")}


def test_a_result_keeps_only_its_analysiss_named_measures_and_an_unnamed_analysis_gives_none():
    from trellis_analytics_re.ods import OdsReader

    class Fake(OdsReader):
        def __init__(self):
            pass

        def query(self, sql, params=()):
            if "FROM open_data" in sql:
                return [{"title": "T", "record_json": "{}"}]
            if "FROM step_annotations" in sql:
                detail = {"additionalProperties": {"measures": {"licences_read": 1, "judged": True, "extra": "x"}}}
                return [{"step_key": "od_licence_usable", "result_state": "measured", "summary": "s", "measured_at": "t",
                         "detail_json": json.dumps(detail)},
                        {"step_key": "od_someday", "result_state": "measured", "summary": "s", "measured_at": "t",
                         "detail_json": json.dumps(detail)}]
            return []

    got = Fake().open_data_facts("d")["results"]
    assert got["od_licence_usable"]["measures"] == {"licences_read": 1, "judged": True}
    assert got["od_someday"]["measures"] == {}


@pytest.mark.parametrize("module", ["licence_usable", "cadence_kept"])
def test_every_measure_an_analysis_can_store_is_named_for_the_reader(module):
    """Read from the analysis's own source: every `measures={...}` key it writes is one the reader keeps."""
    import ast
    import importlib
    import inspect

    from trellis_analytics_re.ods import OdsReader

    mod = importlib.import_module(f"resource_explorer.open_data.{module}")
    written = {k.value for node in ast.walk(ast.parse(inspect.getsource(mod)))
               if isinstance(node, ast.keyword) and node.arg == "measures" and isinstance(node.value, ast.Dict)
               for k in node.value.keys if isinstance(k, ast.Constant)}
    assert written and written <= set(OdsReader.OPEN_DATA_MEASURE_KEYS[mod.ANALYSIS_ID]), written
