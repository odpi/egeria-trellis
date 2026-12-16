"""Who sees an activity row (`run_rights.Viewer.may_see_row`), through the routes.

Decision (project owner, 2026-12-15): a row on a resource in someone else's private investigation is hidden unless the
person asking owns that investigation or is the row's `actor`; curators and admins have no exception."""
from __future__ import annotations

import ast
import pathlib

import pytest

import resource_explorer
from resource_explorer import run_rights as rr
from resource_explorer.a2a_auth import CallerIdentity, current_caller
from resource_explorer.registry import ActivityEntry
from tests.test_run_rights import (  # noqa: F401 - fixtures
    ME,
    OTHER,
    OWNER,
    as_user,
    client,
    private,
    registry,
)

each_resource = pytest.mark.parametrize("entity_type", ["repo", "database", "filesystem"])
FINDING = {"annotation_type": "RequestForAction", "analysis_name": "Hygiene", "summary": "no licence"}


def acting(user, fn):
    reset = current_caller.set(
        CallerIdentity(user_id=user, egeria_token=None, auth_source="app-jwt") if user else None)
    try:
        return fn()
    finally:
        current_caller.reset(reset)


def wrote(registry, entry_id, entity_type, slug, actor="", ts="2026-12-01T00:00:00", **more):  # noqa: F811
    acting(actor, lambda: registry.write_activity(ActivityEntry(**{
        "id": entry_id, "ts": ts, "operation": "survey", "intent": "analysis", "entity_type": entity_type,
        "entity_slug": slug, "status": "ok", "summary": "s", "annotations": [FINDING], **more})))
    return entry_id


def listed(client, user, query="", role=""):  # noqa: F811
    r = client.get(f"/api/activity/{query}", headers=as_user(user, role))
    assert r.status_code == 200, r.text
    return [x.get("entry_id") or x["id"] for x in r.json()]


# ── reading ─────────────────────────────────────────────────────────────────────────────────────────────────────────

@each_resource
def test_a_row_on_a_private_resource_is_its_owners_and_its_actors(client, registry, entity_type):  # noqa: F811
    wrote(registry, "e1", entity_type, "al-pha", actor=ME)
    wrote(registry, "e2", entity_type, "al-pha")                        # nobody recorded: the owner's only
    private(registry, entity_type, "al-pha")
    for query in ("", "rfas", f"?entity_type={entity_type}&entity_slug=al-pha"):
        assert sorted(listed(client, OWNER, query)) == ["e1", "e2"]
        assert listed(client, ME, query) == ["e1"]
        for role in ("", "curator", "admin"):
            assert listed(client, OTHER, query, role) == []


@pytest.mark.parametrize("member,row", [("al-pha", "al_pha"), ("al_pha", "al-pha"), ("Al-Pha", "al_pha")])
def test_every_spelling_of_a_slug_is_one_resource(client, registry, member, row):  # noqa: F811
    wrote(registry, "e1", "repo", row)
    private(registry, "repo", member)
    assert listed(client, OTHER) == [] and listed(client, OWNER) == ["e1"]


def test_a_row_on_a_resource_in_no_private_investigation_is_everyones(client, registry):  # noqa: F811
    wrote(registry, "e1", "repo", "beta", actor=ME)
    private(registry, "repo", "alpha")
    private(registry, "database", "beta")                                # another kind with the same slug
    assert listed(client, OTHER) == ["e1"]


@each_resource
def test_a_hidden_id_answers_as_an_unknown_one(client, registry, entity_type):  # noqa: F811
    wrote(registry, "e1", entity_type, "alpha", actor=ME)
    private(registry, entity_type, "alpha")
    for path in ("{}", "{}/declared-vs-received"):
        for role in ("", "admin"):
            r, unknown = (client.get("/api/activity/" + path.format(i), headers=as_user(OTHER, role)) for i in ("e1", "no"))
            assert r.status_code == unknown.status_code == 404 and r.text == unknown.text
        assert client.get("/api/activity/" + path.format("e1"), headers=as_user(ME)).status_code in (200, 409)


def test_signed_out_sees_no_private_row(registry):  # noqa: F811
    row = {"entity_type": "repo", "entity_slug": "alpha", "actor": ""}
    private(registry, "repo", "alpha")
    for identity in (None, CallerIdentity(user_id="", egeria_token=None, auth_source="anonymous")):
        viewer = rr.Viewer(registry, identity)
        assert not viewer.may_see_row(row) and viewer.may_see_row({**row, "entity_slug": "beta"})


def test_a_row_about_an_investigation(client, registry):  # noqa: F811
    inv = acting(OWNER, lambda: registry.create_investigation("Hers", project_classification="PersonalProject"))
    shared = acting(OWNER, lambda: registry.create_investigation("Everyone's"))
    wrote(registry, "hers", "investigation", inv["slug"], actor=ME)
    wrote(registry, "shared", "investigation", shared["slug"])
    wrote(registry, "gone", "investigation", "no-longer-there", actor=ME)
    got = {u: {i for i in listed(client, u) if i in ("hers", "shared", "gone")} for u in (OWNER, ME, OTHER)}
    assert got == {OWNER: {"hers", "shared"}, ME: {"hers", "shared", "gone"}, OTHER: {"shared"}}


def test_a_row_about_a_work_list_follows_the_work_lists_page(client, registry):  # noqa: F811
    inv = acting(OWNER, lambda: registry.create_investigation("Hers", project_classification="PersonalProject"))
    with registry._conn() as conn:
        for slug, link in (("open", ""), ("linked", inv["slug"])):
            conn.execute("INSERT INTO work_lists (slug, display_name, investigation, created_at) VALUES (?, ?, ?, ?)",
                         (slug, slug, link, "2026-12-01"))
    for slug in ("open", "linked", "deleted"):
        wrote(registry, slug, "work_list", slug, actor=ME)
    mine = {u: set(listed(client, u, "?entity_type=work_list")) for u in (OWNER, ME, OTHER)}
    assert mine == {OWNER: {"open", "linked"}, ME: {"open", "linked", "deleted"}, OTHER: {"open"}}


def test_the_page_is_filled_past_hidden_rows_and_says_nothing_of_them(client, registry):  # noqa: F811
    private(registry, "repo", "alpha")
    for n in range(30):
        wrote(registry, f"new{n}", "repo", "alpha", ts=f"2026-12-02T00:00:{n:02d}")
    for n in range(3):
        wrote(registry, f"old{n}", "repo", "beta", ts=f"2026-12-01T00:00:0{n}")
    r = client.get("/api/activity/?entity_type=repo&limit=2", headers=as_user(OTHER))
    assert [x["id"] for x in r.json()] == ["old2", "old1"] and not any("hidden" in h.lower() for h in r.headers)
    assert listed(client, OTHER, "rfas?limit=2") == ["old2", "old1"]


def test_what_cannot_be_read_is_hidden_and_the_log_names_nothing(client, registry, monkeypatch, caplog):  # noqa: F811
    wrote(registry, "e1", "repo", "alpha", actor=ME)
    wrote(registry, "e2", "repo", "beta")
    monkeypatch.setattr(type(registry), "private_owners", lambda self: 1 / 0)
    caplog.set_level("WARNING", "resource_explorer.run_rights")
    assert listed(client, OTHER) == [] and listed(client, ME) == ["e1"]
    said = [r.getMessage() for r in caplog.records if r.name == "resource_explorer.run_rights"]
    assert len(said) == 2 and not any(w in " ".join(said) for w in ("alpha", "beta", ME, "e1", "e2"))


def test_the_private_resources_are_read_once_a_page(client, registry, monkeypatch):  # noqa: F811
    for n in range(50):
        wrote(registry, f"e{n}", "repo", f"r{n}")
    asked, real = [], type(registry).private_owners
    monkeypatch.setattr(type(registry), "private_owners", lambda self: asked.append(1) or real(self))
    assert len(listed(client, OTHER)) == 50 and len(asked) == 1


def test_the_worker_and_the_shell_read_every_row(registry):  # noqa: F811
    from resource_explorer.rfas import flatten_rfas

    wrote(registry, "e1", "repo", "alpha", actor=ME)
    private(registry, "repo", "alpha")
    assert [r["id"] for r in registry.list_activity(entity_type="repo")] == ["e1"]
    assert registry.get_activity("e1") and [r["entry_id"] for r in flatten_rfas(registry, "repo")] == ["e1"]


# ── the chat agents ─────────────────────────────────────────────────────────────────────────────────────────────────

def in_chat(user, question="which requests are open?", slug=None):
    """What the survey assistant's answer is written from, and the request list tool's answer, for `user`."""
    import asyncio

    from resource_explorer.agents.survey_meta_agent import SurveyMetaAgent
    from resource_explorer.agents.tools import list_rfas

    async def tool():
        return str(await list_rfas.run({"resource_slug": slug or ""}))

    return acting(user, lambda: (SurveyMetaAgent()._gather_context(question, slug), asyncio.run(tool())))


@each_resource
def test_chat_tells_nobody_of_a_private_resource(client, registry, entity_type):  # noqa: F811
    from resource_explorer.a2a_auth import signed_out_request

    wrote(registry, "e1", entity_type, "alpha", actor=ME, summary="found in alpha")
    wrote(registry, "e2", entity_type, "beta", ts="2026-11-01T00:00:00")
    private(registry, entity_type, "alpha")

    def named(user, slug=None):
        ctx, listed_there = in_chat(user, slug=slug)
        return ({r["entity_slug"] for r in ctx["recent_activity"]} & {"alpha", "beta"},
                {r["entity"] for r in ctx["rfas"]}, "`alpha`" in listed_there)

    for user in (OWNER, ME):
        assert named(user) == ({"alpha", "beta"}, {"alpha", "beta"}, True)
        assert named(user, "alpha") == ({"alpha"}, {"alpha"}, True)
    assert named(OTHER) == ({"beta"}, {"beta"}, False)
    assert named(OTHER, "alpha") == (set(), set(), False)
    assert named("") == ({"alpha", "beta"}, {"alpha", "beta"}, True), "no person and no web request: RE itself"
    reset = signed_out_request.set(True)
    try:
        assert named("") == ({"beta"}, {"beta"}, False)
    finally:
        signed_out_request.reset(reset)


def test_chat_finds_a_quiet_resources_own_rows(client, registry):  # noqa: F811
    from resource_explorer.registry import Project

    registry.add(Project(slug="quiet", display_name="Quiet", github_url="https://example.org/quiet"))
    wrote(registry, "old", "repo", "quiet", ts="2026-01-01T00:00:00")
    for n in range(250):
        wrote(registry, f"new{n}", "repo", "busy", ts=f"2026-12-02T00:{n // 60:02d}:{n % 60:02d}")
    ctx, _ = in_chat(OTHER, slug="quiet")
    assert {r["entity_slug"] for r in ctx["recent_activity"]} == {"quiet"} == {r["entity"] for r in ctx["rfas"]}


def test_looking_far_back_reads_only_what_the_rule_needs(client, registry, monkeypatch):  # noqa: F811
    private(registry, "repo", "alpha")
    for n in range(30):
        wrote(registry, f"new{n}", "repo", "alpha", ts=f"2026-12-02T00:00:{n:02d}")
    wrote(registry, "old", "repo", "beta")
    given = []
    monkeypatch.setattr(rr.Viewer, "may_see_row", lambda self, row: given.append(set(row)) or row["entity_slug"] != "alpha")
    rows = client.get("/api/activity/?entity_type=repo&limit=2", headers=as_user(OTHER)).json()
    assert [r["id"] for r in rows] == ["old"] and rows[0]["summary"] == "s" and rows[0]["annotations"] == [FINDING]
    assert all(keys == set(registry.KEEP_COLUMNS) for keys in given)


# ── writing ─────────────────────────────────────────────────────────────────────────────────────────────────────────

WRITES = [("post", "/api/activity/rfas/{}::0/dismiss", {"reason": "wont_do"}),
          ("patch", "/api/activity/rfas/{}::0", {"status": "deferred"}),
          ("patch", "/api/activity/rfas/{}::0/notes", {"notes": "n"})]


def stored(registry):  # noqa: F811
    with registry._conn() as conn:
        return [[dict(r) for r in conn.execute(f"SELECT * FROM {t}").fetchall()]
                for t in ("rfa_actions", "rfa_dismissals", "activity_log")]


@pytest.mark.parametrize("method,path,body", WRITES, ids=["dismiss", "status", "note"])
def test_a_write_on_a_hidden_request_is_not_found_and_changes_nothing(client, registry, method, path, body):  # noqa: F811
    wrote(registry, "e1", "repo", "alpha", actor=ME)
    private(registry, "repo", "alpha")
    before = stored(registry)
    for role in ("", "admin"):
        r, unknown = (getattr(client, method)(path.format(i), json=body, headers=as_user(OTHER, role))
                      for i in ("e1", "no"))
        assert r.status_code == unknown.status_code == 404 and r.text.replace("e1", "no") == unknown.text
    assert stored(registry) == before


def test_a_dismissal_is_seen_and_cleared_as_its_resources_rows_are(client, registry):  # noqa: F811
    private(registry, "repo", "alpha")
    hers = registry.dismiss_rfa(entity_type="repo", entity_slug="alpha", analysis_name="a", summary_key="s",
                                reason="wont_do", created_by=ME)
    system = registry.dismiss_rfa(entity_type="repo", entity_slug=registry.RFA_SYSTEM_SCOPE, analysis_name="a",
                                  summary_key="s", reason="wont_do", created_by=ME)
    for user, want in ((OWNER, {hers["id"], system["id"]}), (ME, {hers["id"], system["id"]}), (OTHER, {system["id"]})):
        assert set(listed(client, user, "rfas/dismissals")) == want
    before = stored(registry)

    def clear(i, user):
        return client.post(f"/api/activity/rfas/dismissals/{i}/clear", json={}, headers=as_user(user))

    r, unknown = clear(hers["id"], OTHER), clear("no", OTHER)
    assert r.status_code == unknown.status_code == 404 and r.text.replace(hers["id"], "no") == unknown.text
    assert stored(registry) == before
    assert clear(hers["id"], OWNER).status_code == 200


def test_an_import_batch_leaves_out_a_hidden_repository(client, registry):  # noqa: F811
    for i, slug in (("r1", "alpha"), ("r2", "beta")):
        wrote(registry, i, "repo", slug, actor=ME, operation="scout")
    items = [{"github_url": f"https://example.org/{s}", "entry_id": i} for i, s in (("r1", "alpha"), ("r2", "beta"))]
    wrote(registry, "b", "repo", "a-source", actor=ME, operation="scout", items=items)
    private(registry, "repo", "alpha")

    def repos(user):
        return len(client.get("/api/discovery/import/b", headers=as_user(user)).json()["repos"])

    assert (repos(ME), repos(OWNER), repos(OTHER)) == (2, 2, 1)
    private(registry, "repo", "a-source")
    r, unknown = (client.get(f"/api/discovery/import/{i}", headers=as_user(OTHER)) for i in ("b", "no"))
    assert r.status_code == unknown.status_code == 404 and r.text == unknown.text


# ── the kinds of row ────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_kind_nobody_listed_and_a_lost_decision_with_no_slug_are_hidden(registry):  # noqa: F811
    viewer = rr.Viewer(registry, CallerIdentity(user_id=OTHER, egeria_token=None, auth_source="app-jwt"))
    assert not viewer.may_see_row({"entity_type": "something_new", "entity_slug": "x"})
    assert not viewer.may_see_row({"entity_type": "", "entity_slug": ""})
    assert viewer.may_see_row({"entity_type": "something_new", "entity_slug": "x", "actor": OTHER})
    assert not viewer.may_see_row({"entity_type": "repo", "entity_slug": "", "operation": "decision"})
    assert viewer.may_see_row({"entity_type": "repo", "entity_slug": "", "operation": "rfa"})


#: Where a row's kind is not written out: passed along from a caller that has a resource, or a constant counted below.
PASSED_ALONG = {"entity_type", "entity_type or 'repo'", "out['kind']", "str(entity_type or kwargs.get('entity_type') or '')",
                "ENTITY_TYPE", "KIND", "**"}


def test_the_lists_are_the_kinds_re_writes():
    from resource_explorer import dr_egeria_runner, feedback_routing, sub_resources

    root = pathlib.Path(resource_explorer.__file__).parent
    writers = {n.name: [a.arg for a in n.args.args].index("entity_type")
               for n in ast.parse((root / "activity_logger.py").read_text()).body
               if isinstance(n, ast.FunctionDef) and "entity_type" in [a.arg for a in n.args.args]}
    assert "log_rfa" in writers
    kinds = {feedback_routing.CATALOG_ENTITY[0], dr_egeria_runner.ENTITY_TYPE, sub_resources.KIND}
    others = set()
    for path in root.rglob("*.py"):
        for call in (n for n in ast.walk(ast.parse(path.read_text())) if isinstance(n, ast.Call)):
            name = getattr(call.func, "id", getattr(call.func, "attr", ""))
            kw = {k.arg: k.value for k in call.keywords}
            at = kw.get("entity_type")
            if name in writers and at is None and len(call.args) > writers[name]:
                at = call.args[writers[name]]
            if name in writers or name == "ActivityEntry":
                if isinstance(at, ast.Constant):
                    kinds.add(at.value)
                else:
                    others.add(ast.unparse(at) if at is not None else "**" if None in kw else f"none at {path}:{call.lineno}")
            elif name == "route" and isinstance(at, ast.Constant) and isinstance(call.func, ast.Attribute):
                kinds.add(at.value)                                       # a decision that could not be recorded
    assert others <= PASSED_ALONG, "a new way to say a row's kind: make sure the kind is listed in run_rights"
    assert kinds - {""} <= {*rr.MEMBER_RESOURCE_TYPES, "investigation", "work_list"} | set(rr.ON_NO_RESOURCE)
    assert set(rr.ON_NO_RESOURCE) <= kinds, "listed, but no longer written"
