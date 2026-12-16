"""Linking nested folders in Egeria (folder_links): the nesting, the same-folder test, the links as read, and the press."""
import os
from types import SimpleNamespace

import pytest

from resource_explorer import folder_links as fl
from resource_explorer.mount_source import Mount

LOCAL = [Mount(point="/", fstype="apfs", source="disk")]


def fs(slug, canonical, local="", **kw):
    return SimpleNamespace(slug=slug, canonical_mount_point=canonical, local_mount_point=local or canonical, **{
        "protocol": "local", "reach_host": "", **kw})


class Egeria:
    """Folder entries and links. `hidden` entries exist but are not shown; `fail` names a call that raises, with its turn."""

    def __init__(self, entries, links=()):
        self.entries = dict(entries)                       # guid -> path
        self.up = {}
        for parent, child in links:
            self.up.setdefault(child, []).append(parent)
        self.hidden, self.zones, self.writes, self.fail, self.calls, self.default_zones = set(), {}, [], {}, {}, []

    def _turn(self, name):
        self.calls[name] = self.calls.get(name, 0) + 1
        if self.fail.get(name) == self.calls[name]:
            raise fl.FolderGatewayError("no answer")

    def parents(self, guid):
        self._turn("parents")
        if set(self.up.get(guid, [])) & self.hidden:
            raise fl.HiddenParent("a folder you can't see")        # what the real gateway says: see the gateway's own test
        return [fl.Folder(p, self.entries[p], p) for p in self.up.get(guid, []) if p not in self.hidden]

    def find_folder(self, path):
        self._turn("find_folder")
        return next((g for g, p in self.entries.items() if p == path and g not in self.hidden), "")

    def qualified_name(self, guid):
        return f"FileFolder::{guid}:{self.entries[guid]}"

    def create_folder(self, path, *, name, file_system, zones):
        self._turn("create_folder")
        guid = f"new-{name}"
        self.entries[guid], self.zones[guid] = path, [*zones, *self.default_zones]
        self.writes.append(("entry", path))
        return guid

    def link(self, parent, child):
        self._turn("link")
        self.up.setdefault(child, []).append(parent)
        self.writes.append(("link", parent, child))

    def zones_of(self, guid):
        return self.zones.get(guid, [])


TWO, THREE = ["/s", "/s/a"], ["/s", "/s/runs", "/s/runs/a"]


def press(eg, paths, *, agreed=None, zones=(), known=frozenset(), made=lambda step: None):
    agreed = fl.plan("inner", "outer", paths, eg, known=known).steps if agreed is None else agreed
    eg.calls.clear()
    return fl.link("inner", "outer", paths, eg, agreed=agreed, zones=list(zones), file_system="store", known=known, made=made)


def state(eg, paths):
    return fl.chain_state("inner", "outer", paths, eg, outer_name="Store")


# ── the nesting ──────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_nearest_folder_that_contains_it_comes_first():
    store, runs, inner = fs("store", "/s"), fs("runs", "/s/runs/"), fs("inner", "/s/runs/a")
    assert [o.slug for o in fl.containing(inner, [store, inner, runs])] == ["runs", "store"]
    assert fl.levels(inner, store) == THREE


@pytest.mark.parametrize("outer", ["/data/a", "/data/ab", "/data/ab/c", "", "data", "/data/../data"])
def test_a_similar_name_the_folder_itself_or_no_path_does_not_contain_it(outer):
    assert fl.containing(fs("inner", "/data/ab"), [fs("outer", outer, local="/x")]) == []


def test_a_folder_on_another_machine_is_not_the_nearest():
    inner = fs("i", "/data/x/y", reach_host="one")
    a, b = fs("a", "/data", reach_host="one"), fs("b", "/data/x", reach_host="two")
    assert [o.slug for o in fl.containing(inner, [b, a])] == ["a"]
    assert [o.slug for o in fl.containing(inner, [fs("t", "/data", reach_host="two"), fs("n", "/data"), a])] == ["a", "n"]


def test_other_kinds_of_store_are_not_compared():
    assert fl.containing(fs("i", "/s/a"), [fs("o", "/s", protocol="s3")]) == []
    assert fl.containing(fs("i", "/s/a", protocol="smb"), [fs("o", "/s")]) == []


# ── the same machine ─────────────────────────────────────────────────────────────────────────────────────────────

def test_two_recorded_hosts_decide():
    outer = fs("o", "/s", reach_host="One")
    assert fl.same_store(outer, fs("i", "/s/a", reach_host="one"), mounts=LOCAL) == (True, "")
    same, why = fl.same_store(outer, fs("i", "/s/a", reach_host="two"), mounts=LOCAL)
    assert not same and "different machines" in why


def test_the_same_folder_on_disk_is_the_same_store_whatever_the_paths_look_like(tmp_path):
    (tmp_path / "store" / "a").mkdir(parents=True)
    (tmp_path / "short").symlink_to(tmp_path / "store" / "a")
    outer, inner = fs("o", "/s", str(tmp_path / "store")), fs("i", "/s/a", str(tmp_path / "short"))
    assert fl.same_store(outer, inner, mounts=LOCAL) == (True, "")


def test_a_copy_a_missing_folder_and_unreadable_mounts_are_not_known(tmp_path):
    for p in ("store/a", "copy/a"):
        (tmp_path / p).mkdir(parents=True)
    outer = fs("o", "/s", str(tmp_path / "store"))
    for inner, mounts, why in ((fs("i", "/s/a", str(tmp_path / "copy/a")), LOCAL, "not the same folder"),
                               (fs("i", "/s/b", str(tmp_path / "store/b")), LOCAL, "cannot see both"),
                               (fs("i", "/s/a", str(tmp_path / "store/a")), [], "could not be read")):
        same, words = fl.same_store(outer, inner, mounts=mounts)
        assert not same and why in words


def test_a_folder_on_a_network_mount_is_never_looked_at(tmp_path, monkeypatch):
    for name in ("isdir", "samefile"):
        monkeypatch.setattr(os.path, name, lambda *a: pytest.fail("looked at a network folder"))
    mounts = [*LOCAL, Mount(point="/net", fstype="nfs", source="server:/x")]
    same, why = fl.same_store(fs("o", "/s", "/net/s"), fs("i", "/s/a", "/net/s/a"), mounts=mounts)
    assert not same and "local disk" in why


def test_a_name_that_differs_only_in_case_is_not_known(tmp_path, monkeypatch):
    (tmp_path / "store" / "Runs").mkdir(parents=True)
    monkeypatch.setattr(os.path, "isdir", lambda p: True)             # as on a disk that ignores case
    monkeypatch.setattr(os.path, "samefile", lambda a, b: True)
    same, why = fl.same_store(fs("o", "/s", str(tmp_path / "store")), fs("i", "/s/runs", str(tmp_path / "store/runs")), mounts=LOCAL)
    assert not same and "written differently" in why


# ── the links as read ────────────────────────────────────────────────────────────────────────────────────────────

def test_linked_at_every_level():
    assert state(Egeria({"outer": "/s", "inner": "/s/a"}, [("outer", "inner")]), TWO).state == fl.LINKED
    eg = Egeria({"outer": "/s", "mid": "/s/runs", "inner": "/s/runs/a"}, [("outer", "mid"), ("mid", "inner")])
    got = state(eg, THREE)
    assert got.state == fl.LINKED and got.between == ["/s/runs"]


def test_no_link_and_a_link_to_a_hidden_folder_are_told_apart():
    eg = Egeria({"outer": "/s", "inner": "/s/a", "secret": "/x"})
    missing = state(eg, TWO)
    assert missing.state == fl.NOT_LINKED
    assert "Egeria shows no link" in missing.words and "may not check" in missing.words
    eg.up["inner"] = ["secret"]
    eg.hidden.add("secret")
    assert state(eg, TWO).state == fl.HIDDEN and "secret" not in state(eg, TWO).words
    out = press(eg, TWO, agreed=[fl.Step("link", "/s/a", "/s")])
    assert out.state == fl.STOPPED and eg.writes == [] and eg.up["inner"] == ["secret"]


def test_a_link_past_a_folder_in_between_is_not_linked():
    got = state(Egeria({"outer": "/s", "inner": "/s/runs/a"}, [("outer", "inner")]), THREE)
    assert got.state == fl.SKIPS_A_LEVEL


def test_another_parent_and_a_failed_read_have_their_own_words():
    eg = Egeria({"outer": "/s", "x": "/x", "inner": "/s/a"}, [("x", "inner")])
    assert state(eg, TWO).state == fl.OTHER_PARENT and "x" in state(eg, TWO).words
    eg.fail, eg.calls = {"parents": 1}, {}
    assert state(eg, TWO).state == fl.UNREADABLE


# ── the press ────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_list_before_a_press_is_what_the_press_adds_and_a_second_press_adds_nothing():
    eg = Egeria({"outer": "/s", "inner": "/s/runs/a"})
    steps = fl.plan("inner", "outer", THREE, eg).steps
    assert [(s.kind, s.path, s.parent) for s in steps] == [
        ("entry", "/s/runs", ""), ("link", "/s/runs", "/s"), ("link", "/s/runs/a", "/s/runs")] and eg.writes == []
    out = press(eg, THREE, zones=["z"])
    assert out.state == fl.DONE and [(a["kind"], a["path"], a["parent"]) for a in out.added] == [(s.kind, s.path, s.parent) for s in steps]
    assert eg.zones["new-runs"] == ["z"] and state(eg, THREE).state == fl.LINKED
    again = press(eg, THREE, agreed=steps)
    assert again.state == fl.DONE and again.added == [] and len(eg.writes) == 3


def test_an_entry_that_is_there_is_used_whatever_its_zones():
    eg = Egeria({"outer": "/s", "mid": "/s/runs", "inner": "/s/runs/a"}, [("outer", "mid")])
    shown = fl.plan("inner", "outer", THREE, eg).steps
    assert shown == [fl.Step("found", "/s/runs", guid="mid", name="FileFolder::mid:/s/runs"), fl.Step("link", "/s/runs/a", "/s/runs")]
    out = press(eg, THREE, zones=["z"])
    assert out.state == fl.DONE and eg.writes == [("link", "mid", "inner")]


def test_another_entry_than_the_one_shown_stops_the_press():
    eg = Egeria({"outer": "/s", "mid": "/s/runs", "inner": "/s/runs/a"}, [("outer", "mid")])
    shown = fl.plan("inner", "outer", THREE, eg).steps
    del eg.entries["mid"]
    eg.entries["other"], eg.up["other"] = "/s/runs", ["outer"]
    out = press(eg, THREE, agreed=shown)
    assert out.state == fl.STOPPED and "has changed" in out.words and eg.writes == []


def test_an_entry_registered_on_another_machine_is_never_used():
    eg = Egeria({"outer": "/s", "mid": "/s/runs", "inner": "/s/runs/a"})
    for shared in ("outer", "mid", "inner"):
        got = fl.plan("inner", "outer", THREE, eg, elsewhere={shared})
        assert "another machine" in got.refused and got.steps == []


@pytest.mark.parametrize("links", [[("x", "inner")], [("outer", "mid"), ("x", "inner")], [("x", "mid")], [("x", "mid"), ("mid", "inner")]])
def test_a_folder_with_another_parent_is_left_alone(links):
    eg = Egeria({"outer": "/s", "mid": "/s/runs", "x": "/x", "inner": "/s/runs/a"}, links)
    out = press(eg, THREE, agreed=[])
    assert out.state == fl.STOPPED and "Nothing is changed" in out.words and eg.writes == []


@pytest.mark.parametrize("call, turn, left", [("create_folder", 1, 0), ("link", 1, 1), ("link", 2, 2)])
def test_a_failure_part_way_says_what_exists_and_the_next_press_finishes(call, turn, left):
    eg, kept = Egeria({"outer": "/s", "inner": "/s/runs/a"}), []
    agreed = fl.plan("inner", "outer", THREE, eg).steps
    eg.fail = {call: turn}
    out = press(eg, THREE, agreed=agreed, made=kept.append)
    assert out.state == fl.STOPPED and len(out.added) == len(kept) == left
    assert ("Nothing was added" in out.words) == (left == 0)
    eg.fail = {}
    assert press(eg, THREE).state == fl.DONE and state(eg, THREE).state == fl.LINKED and len(eg.writes) == 3


def test_a_read_that_fails_stops_the_press_before_it_writes():
    for call in ("parents", "find_folder"):
        eg = Egeria({"outer": "/s", "inner": "/s/runs/a"})
        eg.fail = {call: 1}
        out = press(eg, THREE, agreed=[])
        assert out.state == fl.STOPPED and eg.writes == []


def test_an_entry_known_here_but_hidden_from_the_person_is_never_made_again():
    eg = Egeria({"outer": "/s", "mid": "/s/runs", "inner": "/s/runs/a"})
    eg.hidden.add("mid")
    got = fl.plan("inner", "outer", THREE, eg, known={"/s/runs"})
    assert got.steps == [] and "can't see" in got.refused
    assert press(eg, THREE, agreed=[], known={"/s/runs"}).state == fl.STOPPED and eg.writes == []


def test_more_than_the_person_agreed_to_is_not_added():
    eg = Egeria({"outer": "/s", "inner": "/s/runs/a"})
    agreed = [s for s in fl.plan("inner", "outer", THREE, eg).steps if s.kind == "link"]
    assert press(eg, THREE, agreed=agreed).state == fl.STOPPED and eg.writes == []


def test_an_entry_in_other_zones_than_asked_stops_before_it_is_linked():
    eg = Egeria({"outer": "/s", "inner": "/s/runs/a"})
    eg.default_zones = ["mine"]
    out = press(eg, THREE, zones=["z"])
    assert out.state == fl.STOPPED and "mine, z" in out.words and eg.writes == [("entry", "/s/runs")]


def test_one_press_at_a_time_under_the_same_outer_folder():
    eg = Egeria({"outer": "/s", "inner": "/s/a"})

    def second(step):
        with pytest.raises(fl.Busy):
            press(Egeria({"outer": "/s", "inner": "/s/b"}), ["/s", "/s/b"])
    assert press(eg, TWO, made=second).state == fl.DONE
