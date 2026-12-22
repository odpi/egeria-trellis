"""od_scope through the real path: the profile run stores the scope facts, od_scope runs as the queue runs it (no portal
call), and the dataset route reads the stored result back."""
from resource_explorer.workflows.analysis import run_open_data_analysis
from tests.test_open_data import reg, store  # noqa: F401 - fixtures
from tests.test_open_data_profile import (  # noqa: F401
    BODIES,
    B,
    ProfileFake,
    _no_egeria_catalog,
    _run,
    listed,
)


class NoCalls(ProfileFake):
    def get_bytes(self, url, cap):
        raise AssertionError("od_scope made a portal call")


def test_scope_runs_from_the_stored_profile_and_the_dataset_route_shows_it(store, listed, monkeypatch):  # noqa: F811
    from resource_explorer.open_data import scope
    from resource_explorer.web.routes import open_data as route

    monkeypatch.setitem(BODIES, "visits_2.csv", b"month,admin1,visits\n2021-01-01,North,1\n2021-03-01,South,2\n")
    _run(store, listed)
    slug = next(d["slug"] for d in store.datasets_in_work_list(listed) if B in str(d.get("identifier")))
    out = run_open_data_analysis(slug, "od_scope", registry=store.registry, transport_factory=NoCalls)
    assert out.status == "ok", out.error
    seen = scope.view(store.registry, store.get_dataset(slug))
    assert seen["state"] == "measured" and seen["period"]["found"]["column"] == "month"
    assert seen["period"]["found"]["periods_missing"] == 1 and seen["period"]["verdict"] == "nothing_stated"
    monkeypatch.setattr(route, "_store", lambda: store)
    assert route.get_dataset(slug)["scope"]["summary"] == seen["summary"]


def test_scope_before_any_profile_is_not_measured(store, listed):  # noqa: F811
    from resource_explorer.open_data import scope

    slug = store.datasets_in_work_list(listed)[0]["slug"]
    assert run_open_data_analysis(slug, "od_scope", registry=store.registry, transport_factory=NoCalls).status == "ok"
    assert scope.view(store.registry, store.get_dataset(slug))["state"] == "not_measured"


def _scope_row(od_store, slug):
    from resource_explorer.open_data import dataset_questions

    res = dataset_questions.build(od_store.get_dataset(slug), registry=od_store.registry)
    return next(q for q in res["questions"] if q["id"] == "Q-0156")


def test_the_scope_row_offers_the_profile_first_until_a_profile_has_run(store, listed):  # noqa: F811
    slug = next(d["slug"] for d in store.datasets_in_work_list(listed) if B in str(d.get("identifier")))
    before = _scope_row(store, slug)["run"]
    assert before["analysis_id"] == "od_scope" and before["label"] == "Run"
    assert before["first"]["analysis_id"] == "external_data_profile" and "has not run on this dataset" in before["first"]["words"]
    _run(store, listed)
    after = _scope_row(store, slug)["run"]
    assert after["first"] is None and after["label"] == "Run"
    assert run_open_data_analysis(slug, "od_scope", registry=store.registry, transport_factory=NoCalls).status == "ok"
    assert _scope_row(store, slug)["run"]["label"] == "Run again"


def test_every_wired_open_data_question_can_be_run_and_priced_from_its_row(store, listed):  # noqa: F811
    from resource_explorer.open_data import analyses, dataset_questions

    d = store.get_dataset(store.datasets_in_work_list(listed)[0]["slug"])
    rows = [q for q in dataset_questions.build(d, registry=store.registry)["questions"] if q["kind"] == "open_data"]
    offered = {q["run"]["analysis_id"] for q in rows if q.get("run")}
    assert {"od_scope", "od_licence_usable", "od_cadence_kept"} <= offered
    for a in offered:
        assert analyses.refusal(a) is None and analyses.price(a, d)["priced"] is True
    assert analyses.refusal("external_data_profile") is None, "the profile offered first runs on one dataset too"
