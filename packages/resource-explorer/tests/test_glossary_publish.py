"""Q-0087 on its way out: one database Publish and one file-system Publish take the confirmed glossary terms with everything
else, the verdict routes, the press on the Survey card and the Start page. Egeria is stand-ins throughout."""
from __future__ import annotations

import json

import pytest

from resource_explorer import glossary_terms as gt
from resource_explorer import start_summary as ss
from resource_explorer.surveyors.database.egeria_database_surveyor import EgeriaDatabaseSurveyor
from tests import test_catalogue_commit as commit
from tests import test_dva_db_data_value_assignment as dva
from tests import test_glossary_terms as g
from tests import test_one_publish as one
from tests.test_catalogue_commit import (  # noqa: F401
    _curation_access_reads,
    _zones,
    registry,
    world,
)
from tests.test_files1_register_attach_root import _zone_access_open, fs, reg  # noqa: F401
from tests.test_one_publish import database, parts  # noqa: F401
from tests.test_publish_sends_saved_items import as_me, egeria  # noqa: F401

KEY = "sales.customers.email › Term::Email"
COLUMN = {"column_name": "email", "ordinal_position": 1, "schema_name": "sales", "table_name": "customers", "data_type": "text",
          "base_type": "text", "is_nullable": 1, "is_primary_key": 0, "foreign_key_json": None, "description": "", "state": "measured"}


@pytest.fixture
def db(database, monkeypatch):  # noqa: F811
    """The database's one Publish, with the real sender for the glossary terms over its own stand-in column and links."""
    reg = database.registry
    reg.write_detail_rows("database_columns", "db", dva.BATCH, rows=[COLUMN])
    gt.run("database", reg.get_database("db"), reg, reader=lambda: g.answer(g.term("Email")))
    monkeypatch.setattr(g, "SLUG", "db")
    database.terms = g.Egeria(reg, monkeypatch, columns={})
    database.fake.publish_glossary_terms = lambda entity, registry=None: gt.publish_database(database.terms.surveyor, entity, registry)
    return database


def test_a_databases_publish_counts_the_terms_and_sends_them_once(db):
    preview, rec = db.press()
    assert commit.step(rec, "glossary_terms")["state"] == "skipped"
    assert not [ln for ln in preview["manifest"]["lines"] if ln["id"] == "glossary_terms"]

    g.say(db.registry, KEY, "confirm", slug="db")
    preview, rec = db.press()
    line = next(ln for ln in preview["manifest"]["lines"] if ln["id"] == "glossary_terms")
    assert line["count"] == 1 and line["text"].startswith("1 glossary term you confirmed or withdrew goes ")
    assert commit.step(rec, "glossary_terms") | {"at": ""} == commit.step(rec, "glossary_terms") | {"at": "", "state": "skipped"}
    assert "waiting until Egeria lists the column" in commit.step(rec, "glossary_terms")["detail"] and rec["state"] == "done"

    db.terms.columns["email"] = "col-email"
    _, rec = db.press()
    assert commit.step(rec, "glossary_terms")["detail"] == "1 glossary term in Egeria" and len(db.terms.classifier.links) == 1
    db.press()
    assert len(db.terms.classifier.links) == 1

    g.say(db.registry, KEY, "reject", slug="db")
    _, rec = db.press()
    assert commit.step(rec, "glossary_terms")["detail"] == "1 glossary term withdrawn"


def test_terms_that_cannot_go_do_not_stop_the_rest(db):
    g.say(db.registry, KEY, "confirm", slug="db")
    db.fake.publish_glossary_terms = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("500 down"))
    _, rec = db.press()
    assert "500 down" in commit.step(rec, "glossary_terms")["detail"] and rec["state"] == "done"
    assert commit.step(rec, "zone_membership")["state"] == "done" and gt.waiting(db.registry, "database", "db") == 1


def test_the_gateway_sends_through_the_database_surveyor(monkeypatch):
    from resource_explorer.catalogue_gateway import PyegeriaCatalogueGateway

    sent = []
    monkeypatch.setattr(gt, "publish_database", lambda surveyor, entity, registry: sent.append((type(surveyor), entity, registry)) or {"ok": 1})
    gateway = PyegeriaCatalogueGateway.__new__(PyegeriaCatalogueGateway)
    monkeypatch.setattr(PyegeriaCatalogueGateway, "_surveyor", lambda self: EgeriaDatabaseSurveyor(platform_url="https://e.invalid", view_server="v"),
                        raising=False)
    assert gateway.publish_glossary_terms("entity", registry="reg") == {"ok": 1}
    assert sent == [(EgeriaDatabaseSurveyor, "entity", "reg")]


# ── a file system ───────────────────────────────────────────────────────────────────────────────────────────────

FILE_KEY = "a.csv › email › Term::Email"


@pytest.fixture
def nas(fs):  # noqa: F811
    fs.add_filesystem_file_columns("nas", "2026-12-20T10:00:00", [{"file_path": "a.csv", "column_name": "email", "ordinal": 1}])
    gt.run("filesystem", fs.get_filesystem("nas"), fs, reader=lambda: g.answer(g.term("Email")))
    return fs


def test_a_file_systems_publish_sends_the_terms_after_the_classes(nas, parts, monkeypatch):  # noqa: F811
    sent = []
    monkeypatch.setattr(gt, "publish_files", lambda surveyor, entity, registry: sent.append(entity.slug) or {"done": 1})
    monkeypatch.setattr(gt, "publish_outcome", lambda proof: ("done", "1 glossary term in Egeria"))
    assert "glossary" not in parts()["sent_words"] and sent == []
    g.say(nas, FILE_KEY, "confirm", "filesystem", "nas")
    said = parts()["sent_words"]
    assert sent == ["nas"] and said.index("data classes:") < said.index("glossary terms: 1 glossary term in Egeria")


@pytest.mark.parametrize("proof, state", [((one.single_publish.PARTLY_SENT, "1 glossary term not published: x"), "said"), (RuntimeError("500 down"), "raised")])
def test_a_file_systems_terms_that_fail_are_named_and_the_saved_items_still_go(nas, parts, monkeypatch, proof, state):  # noqa: F811
    def publish(*a):
        if state == "raised":
            raise proof
        return {}
    monkeypatch.setattr(gt, "publish_files", publish)
    monkeypatch.setattr(gt, "publish_outcome", lambda p: proof)
    g.say(nas, FILE_KEY, "confirm", "filesystem", "nas")
    j = parts()
    assert [f["what"] for f in j["sent_failures"]] == ["glossary terms"] and parts.calls[-1] == "saved"


@pytest.mark.parametrize("answer, state, words", [([{"id": "term|x", "state": "linked"}], "done", "links to columns: 1 linked"),
                                                  (RuntimeError("500 down"), one.single_publish.PARTLY_SENT, "links to columns: not sent")])
def test_every_publish_looks_for_columns_even_with_nothing_else_new(nas, parts, monkeypatch, answer, state, words):  # noqa: F811
    from resource_explorer import file_column_links

    def publish(*a):
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(file_column_links, "publish", publish)
    j = parts()
    assert j["sent_state"] == state and words in j["sent_words"] and parts.calls[-1] == "saved"


# ── the routes ──────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_file_system_routes_read_suggest_and_record_a_verdict(nas, parts, monkeypatch):  # noqa: F811
    client, headers = one.attach._client(), one.attach._headers()
    at = "/api/filesystems/nas"
    assert client.get(f"{at}/glossary-review", headers=headers).json()["to_review"] == 1
    r = client.put(f"{at}/glossary-review/verdict", headers=headers, json={"kind": "fs_glossary_term", "key": FILE_KEY, "verdict": "confirm"})
    assert r.status_code == 200 and r.json()["confirmed"] == 1 and r.json()["item"]["verdict"]["by"]
    bad = client.put(f"{at}/glossary-review/verdict", headers=headers, json={"kind": "fs_glossary_term", "key": "x", "verdict": "confirm"})
    assert bad.status_code == 422 and "not suggested now" in bad.json()["detail"]
    monkeypatch.setattr(gt, "read_terms", lambda: g.answer(g.term("Email"), g.term("E mail")))
    r = client.post(f"{at}/glossary-terms", headers=headers, json={"queued": False})
    assert r.status_code == 200 and r.json()["words"] == "2 terms suggested"
    for method, path in (("get", "glossary-review"), ("post", "glossary-terms")):
        assert getattr(client, method)(f"/api/filesystems/nope/{path}", headers=headers).status_code == 404


@pytest.fixture
def app_client(tmp_path, monkeypatch):
    """The real app over its own registry, holding one file system and one database, each with one suggested term."""
    from fastapi.testclient import TestClient

    from resource_explorer.auth import create_access_token
    from resource_explorer.registry import DatabaseEntity, FileSystemEntity, ProjectRegistry
    from resource_explorer.web.app import app
    from tests.zone_fakes import open_access

    store = ProjectRegistry(db_path=str(tmp_path / "app.db"))
    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **k: setattr(self, "__dict__", store.__dict__) or None)
    open_access(monkeypatch, caller_if_none="pat.example")
    store.register_filesystem(FileSystemEntity(slug="one", display_name="One", local_mount_point="/x", canonical_mount_point="/x"))
    store.add_filesystem_file_columns("one", "2026-12-20T10:00:00", [{"file_path": "a.csv", "column_name": "email", "ordinal": 1}])
    store.register_database(DatabaseEntity(slug="db", display_name="Db", db_type="postgresql", host="dbhost", port=5432, database_name="db"))
    store.write_detail_rows("database_columns", "db", dva.BATCH, rows=[COLUMN])
    monkeypatch.setattr(gt, "read_terms", lambda: g.answer(g.term("Email")))
    gt.run("database", store.get_database("db"), store)
    client = TestClient(app, headers={"Authorization": "Bearer " + create_access_token(user_id="pat.example", egeria_token="tok")})
    client.store = store
    return client


@pytest.mark.usefixtures("signed_in_caller")
def test_the_press_is_queued_runs_with_the_persons_session_and_is_in_the_activity_log(app_client, monkeypatch):
    from resource_explorer import filesystem_press, run_queue, run_reconciler

    # A run is queued only where this process can say when it started, which it asks `ps`: not every sandbox allows that.
    monkeypatch.setattr(run_reconciler, "process_identity", lambda me=run_reconciler.process_identity(): {**me, "started_at": "Wed Dec 23 10:00:00 2026"})
    monkeypatch.setattr(run_queue, "consumes_kind_here", lambda kind: True)
    r = app_client.post("/api/filesystems/one/glossary-terms", json={"queued": True})
    assert r.status_code == 200, r.text
    (run,) = [json.loads(x["target"]) for x in app_client.store.list_runs(kind="filesystem_press_run")]
    assert run["press"] == "suggest-terms" and "suggest-terms" in filesystem_press.NEEDS_SESSION
    assert run_queue.claim_and_execute_once(app_client.store) is not None
    rows = app_client.store.list_activity(entity_type="filesystem", entity_slug="one", limit=10)
    assert any(a["status"] == "ok" and "1 term suggested" in a["summary"] for a in rows), [a["summary"] for a in rows]
    assert app_client.get("/api/filesystems/one/glossary-review").json()["to_review"] == 1


@pytest.mark.usefixtures("signed_in_caller")
def test_the_database_routes_read_and_record_a_verdict(app_client):
    at = "/api/databases/db/glossary-review"
    assert app_client.get(at).json()["to_review"] == 1
    r = app_client.put(f"{at}/verdict", json={"kind": "db_glossary_term", "key": KEY, "verdict": "reject"})
    assert r.status_code == 200, r.text
    assert (r.json()["rejected"], r.json()["to_review"]) == (1, 0) and r.json()["item"]["verdict"]["by"] == "pat.example"
    assert app_client.put(f"{at}/verdict", json={"kind": "db_glossary_term", "key": "x", "verdict": "reject"}).status_code == 422
    assert app_client.get("/api/databases/nope/glossary-review").status_code == 404


# ── the Start page ──────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("kind, slug, key", [("filesystem", "nas", FILE_KEY), ("db", "db", KEY)])
def test_start_says_what_waits_and_links_to_it(request, kind, slug, key):
    store = request.getfixturevalue("nas") if kind == "filesystem" else request.getfixturevalue("db").registry
    needs, unread = [], []
    assert ss._glossary_needs(store, kind, slug, needs, unread) == (1, 0) and unread == []
    assert "glossary term to review" in json.dumps(needs) and "glossary-terms" in json.dumps(needs)
    g.say(store, key, "confirm", "filesystem" if kind == "filesystem" else "database", slug)
    needs = []
    assert ss._glossary_needs(store, kind, slug, needs, unread) == (0, 1) and "glossary term to publish" in json.dumps(needs)
