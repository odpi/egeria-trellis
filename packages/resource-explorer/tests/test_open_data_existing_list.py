"""Importing open data into a work list that already exists: new datasets join it, datasets RE already holds join it too (they are not
imported again), nothing on the list is lost, and a list that is not there is refused before any portal is read."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from test_open_data import NO_EGERIA, FakeTransport, _register_demo, reg, store  # noqa: E402,F401

from resource_explorer.open_data import service  # noqa: E402
from resource_explorer.work_lists import WorkLists  # noqa: E402


@pytest.fixture
def world(store):
    portal = _register_demo(store)["slug"]
    ids = [r["dataset_id"] for r in service.run_search(store, portal, terms="dataset", pages=1, transport=FakeTransport())["rows"]]
    assert len(ids) >= 2

    def imp(*names, transport=None, **kw):
        return service.import_datasets(store, [service.Chosen(portal, n) for n in names], work_list_name=kw.pop("name", ""),
                                       transport=transport or FakeTransport(), egeria_lookup=kw.pop("egeria", NO_EGERIA), **kw)
    return imp, ids


def _members(reg, slug):
    return {m["entity_slug"]: m["rationale"] for m in WorkLists(reg).get(slug)["members"]}


def test_a_second_import_adds_to_the_list_and_makes_no_new_one(reg, store, world):
    imp, ids = world
    first = imp(ids[0], name="mine")
    second = imp(ids[1], work_list_slug=first["work_list"])
    assert second["imported"] == 1 and second["work_list"] == first["work_list"]
    assert len(WorkLists(reg).list_all()) == 1 and len(_members(reg, first["work_list"])) == 2
    assert {d["slug"] for d in store.datasets_in_work_list(first["work_list"])} == set(_members(reg, first["work_list"]))


def test_a_dataset_already_held_joins_the_named_list_and_stays_on_its_first(reg, store, world):
    imp, ids = world
    a, b = imp(ids[0], name="a")["work_list"], imp(ids[1], name="b")["work_list"]
    got = imp(ids[0], work_list_slug=b)
    row = got["rows"][0]
    assert (got["imported"], got["already_in_catalog"], got["added_to_list"], got["work_list"]) == (0, 1, 1, b)
    assert row["work_list_words"] == "added to this work list" and row["slug"] in _members(reg, b)
    assert len(store.list_datasets()) == 2                                               # not imported twice
    assert row["slug"] in {d["slug"] for d in store.datasets_in_work_list(a)}            # still on its first list
    assert len(store.datasets_in_work_list(b)) == 2                                      # so a press on b covers both, once each


def test_a_dataset_already_on_the_list_keeps_its_reason(reg, world):
    imp, ids = world
    wl = imp(ids[0], name="a")["work_list"]
    slug = next(iter(_members(reg, wl)))
    WorkLists(reg).set_member(wl, slug, entity_type="open_data", rationale="my own words")
    got = imp(ids[0], work_list_slug=wl)
    assert got["rows"][0]["work_list_words"] == "already on this work list" and got["added_to_list"] == 0
    assert _members(reg, wl) == {slug: "my own words"}


def test_a_missing_list_is_refused_before_any_portal_is_read(store, world):
    imp, ids = world
    transport = FakeTransport()
    with pytest.raises(service.NotFound, match="No work list 'gone'"):
        imp(ids[0], work_list_slug="gone", transport=transport)
    assert transport.calls == [] and store.list_datasets() == []


def test_without_a_list_a_held_dataset_makes_none_as_before(reg, world):
    imp, ids = world
    imp(ids[0], name="a")
    got = imp(ids[0], name="b")
    assert got["work_list"] == "" and "work_list_words" not in got["rows"][0] and len(WorkLists(reg).list_all()) == 1


def test_a_list_of_repositories_takes_datasets_and_its_open_data_view_shows_only_them(reg, store, world):
    imp, ids = world
    wl = WorkLists(reg).create("repos", ["some-repo"], entity_type="repo")["slug"]
    got = imp(ids[0], work_list_slug=wl)
    assert got["imported"] == 1 and WorkLists(reg).get(wl)["kinds"] == {"repo": 1, "open_data": 1}
    assert [d["slug"] for d in store.datasets_in_work_list(wl)] == [got["rows"][0]["slug"]]
