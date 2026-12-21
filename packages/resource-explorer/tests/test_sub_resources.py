"""P1: "Make it a resource", one folder of a file system made a file system of its own (SYNTHETIC data).

Pinned here:
  * promoting one candidate of the CAE-like tree makes a child with the parent link and its slice of the parent's walk,
    re-rooted; its Start card counts at once, "from <parent>'s walk"; the parent's card says "Sub-resources: 1";
  * the child shares the parent's reach and credential REFERENCE; no secret column is carried;
  * a locator that is absolute, holds '..', or leads out through a symlink is refused, and nothing is written;
  * only the owner of an investigation holding the parent, or a curator, may press (403 otherwise, on the server);
  * the investigation: the parent's by default, another the caller may change, or a new one; private stays private;
  * removing the parent keeps its children as top-level resources by default (the link cleared), or removes them;
  * a folder already made a resource is not listed again; one gone from the newest walk says so;
  * on Start's everything view a parent with 20 children is one card with "Sub-resources: 20"; an investigation shows
    each member as its own card.
"""
from __future__ import annotations

import contextlib
import os

import pytest

from resource_explorer import start_summary
from resource_explorer import sub_resource_candidates as sc
from resource_explorer import sub_resources as sr
from resource_explorer.registry import FileSystemEntity, ProjectRegistry
from tests.test_sub_resource_candidates import _row, cae_tree, fake_ranker

WALK = "2026-12-14T10:00:00"
OWNER, STRANGER = "owner-a", "stranger-b"


@contextlib.contextmanager
def as_user(user_id: str, role: str = ""):
    from resource_explorer.a2a_auth import CallerIdentity, current_caller

    reset = current_caller.set(CallerIdentity(user_id=user_id, egeria_token="tok", auth_source="app-jwt", role=role))
    try:
        yield current_caller.get()
    finally:
        current_caller.reset(reset)


def _walk(reg, slug: str, rows: list[dict], at: str = WALK) -> None:
    reg.add_filesystem_walk_files(slug, at, rows)
    reg.add_filesystem_survey(slug, at, {"surveyed_at": at, "total_files": len(rows),
                                         "total_size_bytes": sum(r["size_bytes"] for r in rows)})


@pytest.fixture
def reg(tmp_path, monkeypatch):
    root = tmp_path / "share"
    root.mkdir()
    r = ProjectRegistry(db_path=str(tmp_path / "p1.db"))
    r.register_filesystem(FileSystemEntity(
        slug="cae", display_name="CAE", local_mount_point=str(root), canonical_mount_point="/mnt/share",
        protocol="local", reach_mode="mount", reach_host="nas-one", mount_kind="nfs4", credential_kind="secret_ref",
        credential_ref="store/entry-7", group_slug="lab-group", egeria_url="https://egeria.example:9443",
        egeria_user="someone", egeria_password="marker-not-to-carry", egeria_asset_guid="guid-of-parent"))
    _walk(r, "cae", cae_tree(runs=6))
    monkeypatch.setattr(sc, "_ranker", lambda: fake_ranker())
    sc.run(r, "cae")
    return r


@pytest.fixture
def owned(reg):
    """An investigation of OWNER's holding the parent."""
    with as_user(OWNER):
        inv = reg.create_investigation("Owner's study", visibility="shared")
        ws = reg.get_or_create_working_set(inv["slug"])
        reg.add_working_set_member(ws["slug"], "filesystem", "cae")
    return inv


def _promote(reg, inv, locator="tools/b", **kw):
    with as_user(OWNER) as me:
        return sr.promote(reg, "cae", locator, me, investigation=kw.pop("investigation", {"mode": "existing",
                                                                                         "slug": inv["slug"]}), **kw)


# ── the child ───────────────────────────────────────────────────────────────────────────────────────────────────────

def test_promote_makes_a_child_with_its_link_and_its_slice_of_the_walk(reg, owned):
    got = _promote(reg, owned)
    assert got["name"] == "b" and got["files"] == 14 and got["walk"] == WALK
    child = reg.get_filesystem(got["slug"])
    assert child.local_mount_point.endswith("/share/tools/b") and child.canonical_mount_point == "/mnt/share/tools/b"
    link = reg.get_resource_parent("filesystem", got["slug"])
    assert (link["parent_kind"], link["parent_slug"], link["parent_locator"], link["from_walk"]) == (
        "filesystem", "cae", "tools/b", WALK)
    rows = reg.list_filesystem_walk_files(got["slug"], WALK)
    assert sorted(r["file_path"] for r in rows)[:2] == ["README.md", "pyproject.toml"]
    assert {r["led_by"] for r in rows} == {sr.LED_BY_PARENT}
    src = next(r for r in rows if r["file_path"] == "src/m0.py")
    assert (src["folder_path"], src["folder_depth"]) == ("src", 1)
    # the parent's own rows are untouched (measurements stay where they are, D-SUB-4)
    assert len(reg.list_filesystem_walk_files("cae", WALK)) == len(cae_tree(runs=6))


def test_the_child_shares_the_reach_and_credential_reference_and_never_a_secret(reg, owned):
    child = reg.get_filesystem(_promote(reg, owned)["slug"])
    assert (child.reach_mode, child.reach_host, child.mount_kind) == ("mount", "nas-one", "nfs4")
    assert (child.credential_kind, child.credential_ref) == ("secret_ref", "store/entry-7")
    assert child.egeria_url == "https://egeria.example:9443" and child.group_slug == "lab-group"
    assert child.egeria_password == "" and child.egeria_user == "" and child.egeria_asset_guid == ""


def test_start_counts_the_child_at_once_from_the_parents_walk_and_the_parent_says_one(reg, owned):
    slug = _promote(reg, owned)["slug"]
    card = start_summary.card(reg, "filesystem", slug)
    files = card["numbers"][0]
    assert files["label"] == "files" and files["value"] == 14
    assert any(p["words"] == "from CAE's file detail" for p in card["status"]), card["status"]
    heads = start_summary.cards(reg)["cards"]
    parent = next(h for h in heads if h["slug"] == "cae")
    assert [c["slug"] for c in parent["children"]] == [slug]
    assert slug not in {h["slug"] for h in heads}, "folded under its listed parent"


def test_disposition_using_becomes_undecided_and_another_is_inherited(reg, owned):
    reg.set_disposition_for_entity("filesystem", "cae", "using", decided_by=OWNER)
    a = _promote(reg, owned)
    assert a["disposition"] == "undecided"
    reg.set_disposition_for_entity("filesystem", "cae", "rejected", decided_by=OWNER)
    b = _promote(reg, owned, locator="vendor/c")
    assert b["disposition"] == "rejected"
    assert reg.get_disposition_for_entity("filesystem", b["slug"])["disposition"] == "rejected"


def test_no_schedule_is_made(reg, owned):
    slug = _promote(reg, owned)["slug"]
    with reg._conn() as conn:
        n = conn.execute("SELECT COUNT(*) FROM resource_schedules WHERE entity_slug = ?", (slug,)).fetchone()[0]
    assert n == 0


# ── the locator ─────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("bad,why", [("../elsewhere", "dotdot"), ("tools/../../x", "dotdot"), ("/etc", "absolute"),
                                     ("~/x", "absolute"), ("C:/x", "absolute"), ("a\\b", "absolute"), ("", "empty"),
                                     ("./", "is_root")])
def test_escaping_or_empty_locators_are_refused_and_nothing_is_written(reg, owned, bad, why):
    before = len(reg.list_filesystems())
    with pytest.raises(sr.Refused) as e:
        _promote(reg, owned, locator=bad)
    assert e.value.words == sr.WORDS[why] and e.value.status == 400
    assert len(reg.list_filesystems()) == before


def test_a_symlink_out_of_the_root_is_refused(reg, owned, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    root = reg.get_filesystem("cae").local_mount_point
    os.symlink(outside, os.path.join(root, "escape"))
    with pytest.raises(sr.Refused) as e:
        _promote(reg, owned, locator="escape")
    assert e.value.words == sr.WORDS["escapes"]


def test_a_folder_already_made_a_resource_is_refused_and_not_listed_again(reg, owned):
    slug = _promote(reg, owned)["slug"]
    with pytest.raises(sr.Refused) as e:
        _promote(reg, owned)
    assert e.value.status == 409
    s = sc.section(reg, "cae")
    assert "tools/b" not in [m for g in s["groups"] for m in g["examples"]] + [ln["locator"] for ln in s["lines"] + s["more"]]
    assert [c["slug"] for c in s["children"]] == [slug] and s["children"][0]["found"] is True


def test_a_child_whose_folder_left_the_newest_walk_says_so(reg, owned):
    _promote(reg, owned)
    _walk(reg, "cae", [r for r in cae_tree(runs=6) if not r["file_path"].startswith("tools/b/")], at="2026-12-15T10:00:00")
    [kid] = sc.section(reg, "cae")["children"]
    assert kid["found"] is False and kid["words"].endswith("folder not found in CAE's newest file detail")


def test_every_suggested_folder_carries_its_locator_and_a_group_is_not_pressable(reg):
    # The three repositories are ONE group (no press: groups are P4); the kedro project is a line of its own.
    s = sc.section(reg, "cae")
    lines = s["lines"] + s["more"]
    assert "pipe" in [ln["locator"] for ln in lines] and all(ln["locator"] for ln in lines)
    assert s["groups"] and all("locator" not in g for g in s["groups"])


def _register(reg, slug, **kw):
    parent = reg.get_filesystem("cae")
    base = {"slug": slug, "display_name": slug.title(), "protocol": "local", "reach_host": "nas-one",
            "local_mount_point": parent.local_mount_point + "/tools/b"}
    reg.register_filesystem(FileSystemEntity(**{**base, **kw}))


def _offered(reg, slug="cae"):
    s = sc.section(reg, slug)
    return [ln["locator"] for ln in s["lines"] + s["more"]] + [m for g in s["groups"] for m in g["examples"]]


def test_a_folder_registered_under_its_own_path_says_so_and_is_not_registered_twice(reg, owned):
    assert "tools/b" in _offered(reg)
    _register(reg, "beta", local_mount_point=reg.get_filesystem("cae").local_mount_point + "/tools//b/")
    assert "tools/b" not in _offered(reg)
    [kid] = sc.section(reg, "cae")["children"]
    assert (kid["slug"], kid["words"]) == ("beta", "tools/b: Beta · registered under its own path")
    before = [f.slug for f in reg.list_filesystems()]
    with as_user(OWNER) as me:
        assert "already registered as a resource: Beta" in sr.options(reg, "cae", "tools/b", me)["refusal"]
    with pytest.raises(sr.Refused) as e:
        _promote(reg, owned, investigation={"mode": "new", "name": "Not to be made"})
    assert e.value.status == 409 and "Beta" in e.value.words
    assert [f.slug for f in reg.list_filesystems()] == before
    with as_user(OWNER):
        assert "Not to be made" not in [i["display_name"] for i in reg.list_investigations(user_id=OWNER)]


def test_nothing_inside_a_separately_registered_folder_is_suggested_and_its_neighbour_still_is(reg):
    _register(reg, "tools", local_mount_point=reg.get_filesystem("cae").local_mount_point + "/tools")
    assert not [f for f in _offered(reg) if f.startswith("tools/")] and "pipe" in _offered(reg)


@pytest.mark.parametrize("fields, same", [
    ({}, True),
    ({"reach_host": ""}, True),                                                   # not recorded: the same path here
    ({"reach_host": "other-host"}, False),                                        # the same path on another machine
    ({"local_mount_point": "/elsewhere/b", "canonical_mount_point": "/mnt/share/tools/b"}, True),
    ({"local_mount_point": "/elsewhere/b", "canonical_mount_point": "/mnt/share/tools/b", "reach_host": ""}, False),
    ({"local_mount_point": "/mnt/shared-too/tools/b"}, False),
])
def test_which_registered_file_system_is_the_same_folder(reg, fields, same):
    _register(reg, "beta", **fields)
    assert ("tools/b" not in _offered(reg)) is same


def test_a_folder_registered_through_a_link_is_not_registered_twice(reg, owned, tmp_path):
    root = tmp_path / "share" / "tools" / "b"
    root.mkdir(parents=True)
    (tmp_path / "by-link").symlink_to(root)
    _register(reg, "beta", local_mount_point=str(tmp_path / "by-link"))
    with pytest.raises(sr.Refused) as e:
        _promote(reg, owned)
    assert e.value.status == 409 and "Beta" in e.value.words


def test_a_folder_made_from_another_file_system_names_it(reg, owned):
    _register(reg, "tools", local_mount_point=reg.get_filesystem("cae").local_mount_point + "/tools")
    _register(reg, "beta")
    reg.set_resource_parent("filesystem", "beta", parent_kind="filesystem", parent_slug="tools", parent_locator="b")
    assert [k["words"] for k in sc.section(reg, "cae")["children"]] == [
        "tools: Tools · registered under its own path", "tools/b: Beta · made from Tools"]


def test_an_object_store_folder_is_matched_by_store_bucket_and_prefix():
    def s3(slug, **kw):
        return FileSystemEntity(**{"slug": slug, "display_name": slug, "local_mount_point": "", "protocol": "s3",
                                   "endpoint_url": "https://store.example", "bucket": "one", **kw})

    top = s3("top", root_prefix="lake")
    assert sr._locator_in(top, s3("a", root_prefix="lake/raw/", endpoint_url="https://Store.example/")) == "raw"
    assert sr._locator_in(top, s3("b", root_prefix="lakeside/raw")) == ""
    assert sr._locator_in(top, s3("c", root_prefix="lake/raw", bucket="two")) == ""
    assert sr._locator_in(top, s3("d", root_prefix="lake")) == "", "its own root is not a folder inside it"
    assert sr._locator_in(top, FileSystemEntity(slug="e", display_name="e", local_mount_point="/lake/raw")) == ""


# ── who may press ───────────────────────────────────────────────────────────────────────────────────────────────────

def test_only_the_owner_of_an_investigation_holding_it_or_a_curator_may_press(reg, owned):
    with as_user(STRANGER) as them:
        assert sr.press_refusal(reg, "cae", them) == sr.WORDS["not_owner"]
        with pytest.raises(sr.Refused) as e:
            sr.promote(reg, "cae", "tools/b", them, investigation={"mode": "new", "name": "mine"})
        assert e.value.status == 403
    with as_user("curator-c", role="curator") as cur:
        assert sr.press_refusal(reg, "cae", cur) == ""
    with as_user(OWNER) as me:
        assert sr.press_refusal(reg, "cae", me) == ""
    assert len(reg.list_filesystems()) == 1


def test_a_file_system_in_no_investigation_is_a_curators_alone(reg):
    with as_user(OWNER) as me:
        assert sr.press_refusal(reg, "cae", me) == sr.WORDS["no_owner"]


# ── the investigation ───────────────────────────────────────────────────────────────────────────────────────────────

def _members(reg, inv_slug):
    return {m["entity_slug"] for m in reg.list_investigation_members(inv_slug)}


def test_the_parents_investigation_is_the_default_another_or_a_new_one(reg, owned):
    with as_user(OWNER) as me:
        o = sr.options(reg, "cae", "tools/b", me)
        assert o["default"] == owned["slug"] and o["name"] == "b" and o["refusal"] == ""
        other = reg.create_investigation("Other study", visibility="shared")
    a = _promote(reg, owned)
    assert a["slug"] in _members(reg, owned["slug"])
    b = _promote(reg, owned, locator="vendor/c", investigation={"mode": "existing", "slug": other["slug"]})
    assert b["slug"] in _members(reg, other["slug"]) and b["slug"] not in _members(reg, owned["slug"])
    c = _promote(reg, owned, locator="tools/a", investigation={"mode": "new", "name": "Tool A study"})
    assert c["investigation"]["name"] == "Tool A study" and c["slug"] in _members(reg, c["investigation"]["slug"])


def test_an_investigation_the_caller_may_not_change_is_refused(reg, owned):
    with as_user(STRANGER):
        theirs = reg.create_investigation("Not yours", visibility="shared")
    with pytest.raises(sr.Refused) as e:
        _promote(reg, owned, investigation={"mode": "existing", "slug": theirs["slug"]})
    assert e.value.status == 403 and len(reg.list_filesystems()) == 1


def test_a_private_parent_keeps_its_child_private(reg):
    with as_user(OWNER):
        private = reg.create_investigation("Private study", visibility="creator-only", egeria_binding="local",
                                           project_classification="")
        shared = reg.create_investigation("Shared study", visibility="shared")
        reg.add_working_set_member(reg.get_or_create_working_set(private["slug"])["slug"], "filesystem", "cae")
    with pytest.raises(sr.Refused) as e:
        _promote(reg, private, investigation={"mode": "existing", "slug": shared["slug"]})
    assert e.value.status == 409 and e.value.words == sr.WORDS["private"]
    got = _promote(reg, private, investigation={"mode": "new", "name": "Part study"})
    assert reg.get_investigation(got["investigation"]["slug"])["visibility"] == "creator-only"
    with as_user(OWNER) as me:
        assert sr.options(reg, "cae", "vendor/c", me)["private"] is True


# ── removal ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_removing_a_parent_keeps_its_children_top_level_and_removing_a_child_leaves_the_parent(reg, owned):
    a = _promote(reg, owned)["slug"]
    b = _promote(reg, owned, locator="vendor/c")["slug"]
    reg.remove_filesystem(b)
    assert reg.get_filesystem("cae") is not None and [c["entity_slug"] for c in reg.list_resource_children(
        "filesystem", "cae")] == [a]
    reg.remove_filesystem("cae")
    assert reg.get_filesystem(a) is not None and reg.get_resource_parent("filesystem", a) is None
    assert reg.list_filesystem_walk_files(a, WALK), "the child's own rows stay"


# ── Start's first view ──────────────────────────────────────────────────────────────────────────────────────────────

def test_a_parent_with_twenty_children_is_one_card_and_an_investigation_shows_its_members(reg, owned):
    rows = [_row(f"runs/run_{i:02d}/f.txt") for i in range(20)]
    _walk(reg, "cae", rows, at="2026-12-15T10:00:00")
    kids = [_promote(reg, owned, locator=f"runs/run_{i:02d}")["slug"] for i in range(20)]
    heads = start_summary.cards(reg)["cards"]
    assert [h["slug"] for h in heads] == ["cae"]
    assert len(heads[0]["children"]) == 20
    members = reg.list_investigation_members(owned["slug"])
    scoped = start_summary.cards(reg, members=members)["cards"]
    assert {h["slug"] for h in scoped} == {"cae", *kids}
    assert all(h["parent"]["slug"] == "cae" for h in scoped if h["slug"] != "cae")


# ── the routes ──────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def api(reg, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from resource_explorer.auth import create_access_token
    from resource_explorer.config import get_config
    from resource_explorer.web.app import app
    from resource_explorer.web.routes import filesystems
    from tests.zone_fakes import open_access

    monkeypatch.setattr(get_config().registry, "database_url", f"sqlite:///{tmp_path / 'p1.db'}")
    monkeypatch.setattr(filesystems, "_require_registration_right", lambda _r: None)
    open_access(monkeypatch)

    def client(user):
        return TestClient(app, headers={"Authorization": "Bearer " + create_access_token(user_id=user, egeria_token="t")})
    return client


@pytest.mark.usefixtures("mock_egeria_client_connections")
def test_the_press_is_refused_403_to_a_non_owner_and_made_for_the_owner(api, reg, owned):
    body = {"locator": "tools/b", "name": "Tool B", "investigation": {"mode": "existing", "slug": owned["slug"]}}
    r = api(STRANGER).post("/api/filesystems/cae/sub-resources", json=body)
    assert r.status_code == 403 and r.json()["detail"].startswith(sr.WORDS["not_owner"] + " (Your role: user")
    assert len(reg.list_filesystems()) == 1
    r = api(OWNER).post("/api/filesystems/cae/sub-resources", json={**body, "locator": "../x"})
    assert r.status_code == 400
    r = api(OWNER).post("/api/filesystems/cae/sub-resources", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "Tool B" and r.json()["files"] == 14
    kids = api(OWNER).get("/api/filesystems/cae/sub-resources").json()
    assert [k["name"] for k in kids] == ["Tool B"]


@pytest.mark.usefixtures("mock_egeria_client_connections")
def test_removing_a_parent_by_the_route_keeps_or_removes_its_children(api, reg, owned):
    a = _promote(reg, owned)["slug"]
    r = api(OWNER).delete("/api/filesystems/cae/")
    assert r.status_code == 200 and r.json()["children_kept"] == [a]
    assert reg.get_resource_parent("filesystem", a) is None and reg.get_filesystem(a) is not None


@pytest.mark.usefixtures("mock_egeria_client_connections")
def test_removing_a_parent_with_children_remove_removes_them_too(api, reg, owned):
    a = _promote(reg, owned)["slug"]
    r = api(OWNER).delete("/api/filesystems/cae/?children=remove")
    assert r.status_code == 200 and r.json()["children_removed"] == [a]
    assert reg.get_filesystem(a) is None and reg.get_filesystem("cae") is None
