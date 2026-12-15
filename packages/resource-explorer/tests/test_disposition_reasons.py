"""The reason a person gives with a disposition: kept on the decision, and read only by those who may see that decision.

Pinned here:
  * a reason given on each of the three routes is on the decision row (a repository, another kind, inside an investigation);
  * two changes inside an investigation after the first choice: three rows, three reasons;
  * no reason reads "no reason given"; a row from before reasons were kept reads "reason not recorded";
  * a reason given while working in a private investigation is hidden from another person in every place that returns it,
    and the disposition itself is not; the same for a history row from before it was linked to its decision;
  * too long is refused, and so is a reason in the address, with nothing changed and the reason not repeated;
  * the backfill fills only certain matches, and a second run changes nothing.
"""
from __future__ import annotations

import json
import logging

import pytest

from resource_explorer import decision_backfill as bf
from resource_explorer import decision_log as dl
from resource_explorer import disposition_reasons as dr
from resource_explorer.a2a_auth import CallerIdentity, current_caller
from resource_explorer.registry import DatabaseEntity, Project, ProjectRegistry

OWNER, OTHER = "owen", "olive"
URL = "https://github.com/x/crm"
SECRET = "the vendor's contract ends in March"


def _as(user):
    return CallerIdentity(user_id=user, egeria_token="t", auth_source="app-jwt", role="user")


@pytest.fixture
def reg(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'r.db'}"
    monkeypatch.setenv("REGISTRY_DATABASE_URL", url)
    r = ProjectRegistry(database_url=url)
    r._init_schema()
    r.add(Project(slug="crm", display_name="CRM", github_url=URL, collections=[]))
    return r


def _inv(reg, name, *, private):
    token = current_caller.set(_as(OWNER))
    try:
        return reg.create_investigation(name, project_classification="StudyProject", visibility=(
            ProjectRegistry.VISIBILITY_CREATOR_ONLY if private else ProjectRegistry.VISIBILITY_SHARED))["slug"]
    finally:
        current_caller.reset(token)


@pytest.fixture
def web(reg, monkeypatch):
    """call(user, method, path, root=, **kw) through the app, signed in as `user`."""
    from fastapi.testclient import TestClient

    from resource_explorer.auth import create_access_token
    from resource_explorer.web.app import app

    client = TestClient(app)

    def call(user, method, path, root="", **kw):
        headers = {"Authorization": "Bearer " + create_access_token(user_id=user, egeria_token="t", role="user")}
        if root:
            headers[dl.ROOT_HEADER] = f"investigation:{root}"
        return client.request(method, path, headers=headers, **kw)

    return call


def _rows(reg, kind="disposition"):
    with reg._conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM decisions WHERE kind = ? ORDER BY ts, id", (kind,)).fetchall()]


def _set_repo(web, disposition, reason="", root="", user=OWNER):
    return web(user, "POST", "/api/discovery/disposition", root=root,
               json={"github_url": URL, "disposition": disposition, "reason": reason})


def _inside(web, inv, disposition, reason="", user=OWNER):
    return web(user, "POST", f"/api/investigations/{inv}/dispositions/repo/crm?disposition={disposition}",
               json={"reason": reason})


def _history(web, user):
    r = web(user, "GET", f"/api/discovery/disposition-history?github_url={URL}")
    assert r.status_code == 200, r.text
    return r.json()


# ── kept ────────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_reason_given_on_each_route_is_on_the_decision(reg, web):
    inv = _inv(reg, "Open study", private=False)
    assert _set_repo(web, "using", "it is ours").status_code == 200
    assert web(OWNER, "POST", "/api/discovery/disposition/database/sales",
               json={"disposition": "tracking", "reason": "  it may move  "}).status_code == 200
    assert _inside(web, inv, "abandoned", "not for this study").status_code == 200
    rows = _rows(reg)
    assert [r["reason_text"] for r in rows] == ["it is ours", "it may move", "not for this study"]
    assert {r["reason_code"] for r in rows} == {""} and {r["schema_version"] for r in rows} == {2}
    history_ids = [json.loads(r["choice_json"]).get("history_id") for r in rows]
    assert all(history_ids[:2]) and history_ids[2] is None, "the first two are linked to their history rows"


def test_changing_it_twice_inside_an_investigation_keeps_three_reasons(reg, web):
    inv = _inv(reg, "Open study", private=False)
    folio = reg.get_or_create_folio(inv)["slug"]
    reg.add_working_set_member(folio, "repo", "crm", membership_rationale="holds customers")
    for d, why in (("investigating", "one"), ("using", "two"), ("abandoned", "three")):
        assert _inside(web, inv, d, why).status_code == 200
    assert [r["reason_text"] for r in _rows(reg)] == ["one", "two", "three"]
    said = [(r["disposition"], r["reason"], r["investigation_name"]) for r in _history(web, OWNER)]
    assert said == [("investigating", "one", "Open study"), ("using", "two", "Open study"), ("abandoned", "three", "Open study")]
    [member] = reg.list_investigation_members(inv)
    assert member["membership_rationale"] == "holds customers", "why it is in scope is another question"


def test_none_given_and_not_recorded_are_said_apart(reg, web):
    _set_repo(web, "using")
    with reg._conn() as c:
        c.execute("INSERT INTO repo_disposition_history (entity_type, entity_slug, github_url, disposition, reason, decided_by,"
                  " decided_at) VALUES ('repo', 'crm', ?, 'tracking', '', '', '2026-01-01T10:00:00')", (URL,))
        c.execute("INSERT INTO decisions (id, ts, actor, root_type, entity_type, entity_slug, kind, action, offer_json,"
                  " choice_json, schema_version) VALUES ('old', '2026-01-01T10:00:00+00:00', 'owen', 'unfiled', 'repo', 'crm',"
                  " 'disposition', 'set', '{}', '{\"disposition\": \"tracking\"}', 1)")
    assert [r["reason_words"] for r in _history(web, OWNER)] == ["reason not recorded", "no reason given"]
    got = web(OWNER, "GET", "/api/v1/decisions").json()["decisions"]
    assert [(r["reason_state"], r["reason_words"]) for r in got] == [("none", "no reason given"),
                                                                     ("not_recorded", "reason not recorded")]


# ── who may read it ─────────────────────────────────────────────────────────────────────────────────────────────────

def _everywhere(reg, web, user) -> dict[str, str]:
    """Every place that returns a disposition's reason, as text, read as `user`."""
    from resource_explorer import batch_io
    from resource_explorer.workflows import (
        discovery,  # noqa: F401 -- its search rows read registry.get_disposition
    )

    token = current_caller.set(_as(user))
    try:
        direct = {"the current one": reg.get_disposition(URL),
                  "several at once": reg.get_dispositions_for_entities("repo", ["crm"]),
                  "a database": reg.get_dispositions_for_entities("database", ["sales"]),
                  "the registry's history": reg.get_disposition_history(URL),
                  "the decisions and their export": dl.list_decisions(reg),
                  "a batch file": batch_io.export_rows(reg) if hasattr(batch_io, "export_rows") else None}
    finally:
        current_caller.reset(token)
    paths = (f"/api/discovery/disposition-history?github_url={URL}", "/api/discovery/disposition-history/database/sales",
             "/api/discovery/disposition/database/sales", "/api/discovery/disposition/repo/crm", "/api/projects/crm/scouting-overview",
             "/api/v1/decisions")
    out = {k: json.dumps(v, default=str) for k, v in direct.items() if v is not None}
    for p in paths:
        r = web(user, "GET", p)
        assert r.status_code == 200, (p, r.text)
        out[p] = r.text
    return out


def test_a_private_investigations_reason_is_hidden_from_another_person_everywhere(reg, web):
    reg.register_database(DatabaseEntity(slug="sales", display_name="Sales", host="h", port=5432, database_name="sales",
                                         db_type="postgresql"))
    inv = _inv(reg, "Secret study", private=True)
    assert _set_repo(web, "abandoned", SECRET, root=inv).status_code == 200
    assert web(OWNER, "POST", "/api/discovery/disposition/database/sales", root=inv,
               json={"disposition": "abandoned", "reason": SECRET}).status_code == 200
    assert _inside(web, inv, "ignored", SECRET).status_code == 200

    mine = _everywhere(reg, web, OWNER)
    assert not [k for k, v in mine.items() if SECRET not in json.dumps(json.loads(v), ensure_ascii=False)], "its owner reads it"
    theirs = _everywhere(reg, web, OTHER)
    assert not [k for k, v in theirs.items() if "contract ends" in v], "another person never does"
    assert "Secret study" not in json.dumps(theirs) and inv not in json.dumps(theirs)
    [row] = _history(web, OTHER)
    assert (row["disposition"], row["reason_state"], row["reason_words"]) == ("abandoned", "hidden", "reason not shown to you")
    assert json.loads(theirs["the current one"])["disposition"] == "abandoned", "the disposition is the resource's"


def test_an_unlinked_history_row_is_hidden_only_where_its_decision_could_be_a_private_one(reg, web):
    inv = _inv(reg, "Secret study", private=True)
    _set_repo(web, "abandoned", SECRET, root=inv)
    _set_repo(web, "using", "ours again")
    with reg._conn() as c:                       # as both were stored before the link and the reason were kept
        for r in _rows(reg):
            choice = {k: v for k, v in json.loads(r["choice_json"]).items() if k != "history_id"}
            c.execute("UPDATE decisions SET choice_json = ?, reason_text = '', schema_version = 1 WHERE id = ?",
                      (json.dumps(choice, sort_keys=True), r["id"]))
    assert [(r["disposition"], r["reason_state"]) for r in _history(web, OTHER)] == [("abandoned", "hidden"), ("using", "given")]
    assert [r["reason"] for r in _history(web, OWNER)] == [SECRET, "ours again"]


def test_a_reason_stays_hidden_after_the_repository_is_renamed(reg, web):
    inv = _inv(reg, "Secret study", private=True)
    _set_repo(web, "abandoned", SECRET, root=inv)
    reg.rename_project_slug("crm", "crm-two")
    token = current_caller.set(_as(OTHER))
    try:
        assert reg.get(reg.get_by_github_url(URL).slug).slug != "crm"
        assert reg.get_disposition(URL)["disposition"] == "abandoned" and reg.get_disposition(URL)["reason"] == ""
    finally:
        current_caller.reset(token)


def test_a_reason_is_in_a_shared_investigation_for_everyone(reg, web):
    inv = _inv(reg, "Open study", private=False)
    _set_repo(web, "abandoned", SECRET, root=inv)
    assert _history(web, OTHER)[0]["reason"] == SECRET


# ── refused ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_too_long_is_refused_and_nothing_changes(reg, web, caplog):
    inv = _inv(reg, "Open study", private=False)
    long = "zebra " * 400
    with caplog.at_level(logging.DEBUG):
        got = [_set_repo(web, "using", long), _inside(web, inv, "using", long),
               web(OWNER, "POST", "/api/discovery/disposition/database/sales", json={"disposition": "using", "reason": long})]
    for r in got:
        assert r.status_code == 400 and "2,399 characters; at most 1,000 are kept" in r.json()["detail"], r.text
        assert "zebra" not in r.text
    assert "zebra" not in caplog.text
    assert _rows(reg) == [] and reg.get_disposition(URL) is None and reg.investigation_dispositions(inv) == {}
    assert _set_repo(web, "using", "y" * dr.MAX_REASON_CHARS).status_code == 200


@pytest.mark.parametrize("name", ["rationale", "reason"])
def test_a_reason_in_the_address_is_refused_and_not_repeated(reg, web, name):
    inv = _inv(reg, "Open study", private=False)
    r = web(OWNER, "POST", f"/api/investigations/{inv}/dispositions/repo/crm?disposition=using&{name}=zebra")
    assert r.status_code == 400 and "in the request body" in r.json()["detail"] and "zebra" not in r.text
    assert _rows(reg) == [] and reg.investigation_dispositions(inv) == {}


# ── the backfill ────────────────────────────────────────────────────────────────────────────────────────────────────

def _old(reg, at, disposition, reason, decisions=1, slug="crm"):
    with reg._conn() as c:
        c.execute("INSERT INTO repo_disposition_history (entity_type, entity_slug, github_url, disposition, reason, decided_by,"
                  " decided_at) VALUES ('repo', ?, '', ?, ?, '', ?)", (slug, disposition, reason, f"2026-02-01T10:{at}"))
        for i in range(decisions):
            c.execute("INSERT INTO decisions (id, ts, actor, root_type, entity_type, entity_slug, stage, kind, action,"
                      " offer_json, choice_json, schema_version) VALUES (?, ?, 'owen', 'unfiled', 'repo', ?, 'scouting',"
                      " 'disposition', 'set', '{}', ?, 1)",
                      (f"d{at}-{i}", f"2026-02-01T10:{at}.5+00:00", slug, json.dumps({"disposition": disposition})))


def test_the_backfill_fills_only_certain_matches_and_only_once(reg):
    _old(reg, "00:00", "using", "certain")
    _old(reg, "10:00", "tracking", "two decisions could be it", decisions=2)
    _old(reg, "20:00", "using", "two history rows", decisions=1)
    _old(reg, "20:01", "using", "could be one decision", decisions=0)
    _old(reg, "30:00", "ignored", "", decisions=1)
    _old(reg, "40:00", "ignored", "nothing was recorded", decisions=0)
    _old(reg, "50:00", "ignored", "x" * 1001)

    dry = bf.run(reg, dry_run=True)
    assert len(dry.reasons) == 1 and not [r for r in _rows(reg) if r["reason_text"]], "the dry run writes nothing"
    assert dict(dry.reasons_left) == {"more than one could match": 3, "no decision recorded for it": 1,
                                      "longer than a decision keeps": 1}
    assert "reasons left alone: more than one could match: 3" in dry.lines()
    bf.run(reg, dry_run=False)
    after = _rows(reg)
    assert [(r["id"], r["reason_text"]) for r in after if r["reason_text"]] == [("d00:00-0", "certain")]
    filled = next(r for r in after if r["reason_text"])
    assert json.loads(filled["choice_json"])["history_id"] and filled["schema_version"] == 1
    blank = next(r for r in dl.list_decisions(reg, user_id="") if r["id"] == "d30:00-0")
    assert blank["reason_words"] == "reason not recorded", "a blank in the history does not prove none was given"
    again = bf.run(reg, dry_run=False)
    assert again.reasons == [] and _rows(reg) == after


def test_the_reason_is_filled_on_postgres_too(pg_registry):
    _old(pg_registry, "00:00", "using", "certain", slug="pg-reasons")
    bf.run(pg_registry, dry_run=False)
    with pg_registry._conn() as c:
        rows = [dict(r) for r in c.execute("SELECT reason_text FROM decisions WHERE entity_slug = 'pg-reasons'").fetchall()]
    assert [r["reason_text"] for r in rows] == ["certain"]
    hid = pg_registry.set_disposition_for_entity("repo", "pg-reasons", "tracking", reason="r")
    assert isinstance(hid, int)
    token = current_caller.set(_as(OTHER))
    try:
        assert [r["reason"] for r in dr.history(pg_registry, "repo", "pg-reasons")] == ["certain", "r"]
    finally:
        current_caller.reset(token)
