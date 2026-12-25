"""Publish on a database and on a file system sends what is saved on the page, through the real sender: the plan, the outbox,
the drain and the creators all run. Only the Egeria client is a stand-in (`test_feedback_to_egeria.Egeria`, which binds the
real pyegeria signatures)."""
from __future__ import annotations

import pytest

from resource_explorer import catalogue_commit as cc
from resource_explorer import curation_egeria as ce
from resource_explorer import egeria_outbox as ob
from resource_explorer import feedback_egeria as fe
from resource_explorer import single_publish
from resource_explorer.journal import Journal
from tests import test_catalogue_commit as commit
from tests import test_files1_register_attach_root as attach
from tests.test_catalogue_commit import (  # noqa: F401
    _curation_access_reads,
    _zones,
    registry,
    world,
)
from tests.test_feedback_to_egeria import Egeria, View, caller
from tests.test_files1_register_attach_root import _zone_access_open, fs, reg  # noqa: F401

ME = commit.ME
OTHER = "someoneelse"


@pytest.fixture
def egeria(monkeypatch):
    eg = Egeria()

    def clients(identity=None):
        who = ob.drain_identity(identity)
        eg.identities.append(who)
        return ob.OutboxClients(feedback=View(eg, who.user_id), acting_as=who.user_id), lambda qn: ""

    monkeypatch.setattr(ob, "_default_clients", clients)
    return eg


def save_items(reg_, kind, slug, me):
    reg_.add_resource_tag(kind, slug, "sales")
    for who in (me, OTHER):
        reg_.add_resource_feedback(kind, slug, 4, "", f"by {who}", author=who)
        Journal(reg_).write(kind, slug, author=who, body=f"note by {who}")


def went(eg, guid, me):
    """The tag, and only `me`'s rating and note, once each, all written as `me`."""
    assert [(el, eg.tags[t]["name"]) for el, t in eg.tag_links] == [(guid, "sales")] and len(eg.tags) == 1
    assert list(eg.ratings) == [(guid, me)]
    assert [(n["createdBy"], n["anchor"], n["description"]) for n in eg.notes.values()] == [(me, guid, f"note by {me}")]
    assert {(i.kind, i.user_id) for i in eg.identities} == {("caller", me)}


def writes(eg):
    return [c for c in eg.calls if c[0].startswith(("add_", "create_", "remove_"))]


@pytest.fixture
def as_me():
    from resource_explorer.a2a_auth import current_caller

    reset = caller(ME)
    yield
    current_caller.reset(reset)


def test_a_databases_publish_sends_them_once_as_the_presser(world, egeria, as_me):  # noqa: F811
    fake = commit.FakeEgeria(commit.SOURCE)
    r = world["registry"]
    save_items(r, "database", "db", ME)
    commit.choose(world, "sales", "catalogue")
    _, rec = commit.press(world, fake, refresh=False)
    s = commit.step(rec, "saved_items")
    assert (s["state"], s["detail"]) == ("done", "tags and group 1 sent · your rating and notes 2 sent")
    went(egeria, fake.db_guid, ME)
    assert rec["state"] == "done"
    n = len(writes(egeria))
    _, rec = commit.press(world, fake, refresh=False)
    assert commit.step(rec, "saved_items")["detail"] == "nothing saved to send" and len(writes(egeria)) == n


def test_a_note_egeria_refuses_is_named_and_the_rest_and_the_zone_still_go(world, egeria, as_me):  # noqa: F811
    fake = commit.FakeEgeria(commit.SOURCE)
    save_items(world["registry"], "database", "db", ME)
    egeria.fail["create_note"] = RuntimeError("500 Egeria failed")
    commit.choose(world, "sales", "catalogue")
    _, rec = commit.press(world, fake, refresh=False)
    s = commit.step(rec, "saved_items")
    assert s["state"] == single_publish.PARTLY_SENT and "your note: not sent" in s["detail"]
    assert "tags and group 1 sent" in s["detail"] and "your rating and notes 1 sent" in s["detail"]
    assert rec["state"] == "done" and commit.step(rec, "zone_membership")["state"] == "done"
    assert cc.P_DATABASE in {p["proof"] for p in world["registry"].list_catalogue_commit_proofs("db")}


def _tag_only(world):  # noqa: F811
    world["registry"].add_resource_tag("database", "db", "sales")
    commit.choose(world, "sales", "catalogue")
    return commit.FakeEgeria(commit.SOURCE)


def test_a_tag_still_in_the_queue_is_never_said_to_be_sent(world, egeria, as_me, monkeypatch):  # noqa: F811
    fake, works = _tag_only(world), ob._default_clients
    monkeypatch.setattr(ob, "_default_clients", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no Egeria client")))
    for press in ("first", "again, with nothing new to queue"):
        _, rec = commit.press(world, fake, refresh=False)
        s = commit.step(rec, "saved_items")
        assert (s["state"], s["detail"]) == (single_publish.PARTLY_SENT,
                                             "tag sales: not sent yet · Resource Explorer will try again"), press
    assert not egeria.tag_links
    monkeypatch.setattr(ob, "_default_clients", works)
    ob.drain_outbox(world["registry"], run_id=ce.run_id_for("database", "db"))
    _, rec = commit.press(world, fake, refresh=False)
    assert commit.step(rec, "saved_items")["detail"] == "nothing saved to send" and len(egeria.tag_links) == 1


def test_a_tag_waiting_for_its_access_check_says_so(world, egeria, as_me, monkeypatch):  # noqa: F811
    fake = _tag_only(world)
    why = f"{ob.ACCESS_WAIT_WORDS}: Egeria did not answer"
    monkeypatch.setattr(ob, "_curation_refusal", lambda *a, **k: (_ for _ in ()).throw(ob.OutboxAccessUnreadable(why)))
    _, rec = commit.press(world, fake, refresh=False)
    s = commit.step(rec, "saved_items")
    assert (s["state"], s["detail"]) == (single_publish.PARTLY_SENT, f"tag sales: not sent yet · {why}")


def test_a_tag_egeria_refused_is_named_on_every_press_until_it_is_removed(world, egeria, as_me, monkeypatch):  # noqa: F811
    fake, r = _tag_only(world), world["registry"]
    monkeypatch.setattr(ob, "_curation_refusal", lambda reg_, row: (
        "not permitted · this zone is for curators" if row["element_kind"] in ce.KINDS else ""))
    said = []
    for _ in range(2):
        _, rec = commit.press(world, fake, refresh=False)
        s = commit.step(rec, "saved_items")
        said.append(s["detail"])
        assert s["state"] == single_publish.PARTLY_SENT
    assert said[0] == said[1] and said[0].startswith("tag sales: not sent · not permitted · "), said
    r.remove_resource_tag("database", "db", "sales")
    _, rec = commit.press(world, fake, refresh=False)
    assert commit.step(rec, "saved_items")["detail"] == "nothing saved to send" and not egeria.tag_links


@pytest.mark.usefixtures("_zone_access_open")
def test_a_file_systems_publish_sends_them_once_and_scoutings_press_sends_none(fs, egeria, monkeypatch):  # noqa: F811
    real = single_publish.send_with_publish
    attach._boundary(monkeypatch)
    monkeypatch.setattr(single_publish, "send_with_publish", real)
    c, h = attach._client(), attach._headers()
    me = c.get("/api/auth/me", headers=h).json()
    me = me.get("user_id") or me["user"]["user_id"]
    save_items(fs, "filesystem", "nas", me)
    # "Get the picture" and the survey card: the folder and nothing else
    r = c.post("/api/filesystems/nas/attach-root", headers=h)
    assert r.status_code == 200 and r.json()["state"] == "attached", r.text
    assert egeria.calls == [] and fs.list_outbox_rows_for_kinds("filesystem", "nas", ce.KINDS + fe.KINDS) == []
    # Curate's Publish
    j = c.post("/api/filesystems/nas/attach-root", json={"send_saved_items": True}, headers=h).json()
    assert (j["sent_state"], j["sent_words"]) == ("done", "tags and group 1 sent · your rating and notes 2 sent")
    went(egeria, j["guid"], me)
    assert len(fs.list_outbox_rows_for_kinds("filesystem", "nas", ce.KINDS + fe.KINDS)) == 3
    n = len(writes(egeria))
    j = c.post("/api/filesystems/nas/attach-root", json={"send_saved_items": True}, headers=h).json()
    assert j["sent_words"] == "nothing saved to send" and len(writes(egeria)) == n
