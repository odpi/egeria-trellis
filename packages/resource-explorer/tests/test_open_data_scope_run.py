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
