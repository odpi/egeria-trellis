"""The decision trace's one-time backfill (D0 follow-up): decisions derived from the history RE kept before the trace.

Pinned: running it twice adds nothing; the dry run writes nothing; every row says ``source='backfill'``, an offer of
``not_recorded``, the source's own time, an actor only where recorded (``unknown`` otherwise), a root only where
recorded (``unfiled`` otherwise); a private investigation's history stays its owner's; a note's text never appears, a
disposition's reason appears only as its own decision's reason (project owner, 2026-12-15), and a long description keeps only its first 200 characters; disposition changes chain by
``outcome_of``; history at or after the first live decision is left to the live trace; an ownerless investigation gets
an owner only from a recorded creator.
"""
from __future__ import annotations

import json

import pytest

from resource_explorer import decision_backfill as bf
from resource_explorer import decision_log as dl
from resource_explorer.a2a_auth import CallerIdentity, current_caller
from resource_explorer.registry import ProjectRegistry

OWNER, OTHER = "owen", "olive"
NOTE = "a private note the journal kept: never copied"
REASON = "a disposition reason a person typed: kept as the reason, nowhere else"
OLD = "2026-01-0{}T10:00:00+00:00"


def _as(user):
    return CallerIdentity(user_id=user, egeria_token="t", auth_source="app-jwt", role="user")


@pytest.fixture
def reg(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'bf.db'}"
    monkeypatch.setenv("REGISTRY_DATABASE_URL", url)
    r = ProjectRegistry(database_url=url)
    r._init_schema()
    token = current_caller.set(_as(OWNER))
    try:
        shared = r.create_investigation("Open study", project_classification="StudyProject")["slug"]
        private = r.create_investigation("Secret study", project_classification="StudyProject",
                                         visibility=ProjectRegistry.VISIBILITY_CREATOR_ONLY,
                                         description="d" * 600)["slug"]
    finally:
        current_caller.reset(token)
    with r._conn() as c:
        c.execute("UPDATE investigations SET created_at = ? WHERE slug = ?", (OLD.format(1), shared))
        c.execute("UPDATE investigations SET created_at = ? WHERE slug = ?", (OLD.format(1), private))
        # two investigations nobody owns: one whose creation the live trace recorded, one with no record at all
        for slug in ("ownerless-known", "ownerless-unknown"):
            c.execute("INSERT INTO investigations (slug, display_name, created_by, created_at, status, visibility) "
                      "VALUES (?, ?, '', ?, 'open', 'shared')", (slug, slug, OLD.format(2)))
        # a member of the private investigation
        c.execute("INSERT INTO working_sets (slug, display_name, created_at) VALUES ('ws-private', 'ws', ?)",
                  (OLD.format(2),))
        c.execute("INSERT INTO investigation_resource_lists (investigation_slug, working_set_slug, added_at) "
                  "VALUES (?, 'ws-private', ?)", (private, OLD.format(2)))
        c.execute("INSERT INTO working_set_members (working_set_slug, entity_type, entity_slug, state, added_at) "
                  "VALUES ('ws-private', 'repo', 'crm', 'in-scope', ?)", (OLD.format(3),))
        # a work list with a member, with no investigation
        c.execute("INSERT INTO work_lists (slug, display_name, entity_type, investigation, created_by, created_at) "
                  "VALUES ('candidates', 'Candidates', 'repo', '', ?, ?)", (OWNER, OLD.format(2)))
        c.execute("INSERT INTO work_list_members (work_list_slug, entity_slug, entity_type, added_at) "
                  "VALUES ('candidates', 'crm', 'repo', ?)", (OLD.format(3),))
        # dispositions: set, then changed
        for i, d in ((4, "using"), (5, "tracking")):
            c.execute("INSERT INTO repo_disposition_history (entity_type, entity_slug, github_url, disposition, reason,"
                      " decided_by, decided_at) VALUES ('repo', 'crm', 'https://github.com/x/crm', ?, ?, ?, ?)",
                      (d, REASON, OWNER if i == 4 else "", OLD.format(i)))
        # a publish run and a journal note
        c.execute("INSERT INTO activity_log (id, ts, operation, intent, entity_type, entity_slug, status) "
                  "VALUES ('pub-old', ?, 'publish', 'curate', 'repo', 'crm', 'ok')", (OLD.format(6),))
        c.execute("INSERT INTO resource_journal (id, entity_type, entity_slug, author, written_at, body, suggested_to) "
                  "VALUES ('j1', 'repo', 'crm', ?, ?, ?, '[\"erin\"]')", (OWNER, OLD.format(7), NOTE))
    # the live trace starts later: its first row (a create naming a person) is the cutoff
    token = current_caller.set(_as("erin"))
    try:
        with dl.decision(r, "define", "create", entity_type="investigation", entity_slug="ownerless-known",
                         offer=dl.NOT_RECORDED, choice={"display_name": {"old": None, "new": "x"}}):
            pass
    finally:
        current_caller.reset(token)
    return r, shared, private


def _decisions(reg):
    with reg._conn() as c:
        return [dict(x) for x in c.execute("SELECT * FROM decisions WHERE source = 'backfill' ORDER BY ts").fetchall()]


def test_the_dry_run_counts_and_writes_nothing(reg):
    r, _shared, _private = reg
    report = bf.run(r, dry_run=True)
    assert _decisions(r) == []
    assert report.written == 0
    assert report.planned[("investigations", "define")] == 4
    assert report.planned[("repo_disposition_history", "disposition")] == 2
    assert report.owners == [("ownerless-known", "erin")]
    with r._conn() as c:
        assert c.execute("SELECT created_by FROM investigations WHERE slug = 'ownerless-known'").fetchone()[0] == ""


def test_running_it_twice_adds_nothing(reg):
    r, _shared, _private = reg
    first = bf.run(r, dry_run=False)
    n = len(_decisions(r))
    assert first.written == n > 0
    second = bf.run(r, dry_run=False)
    assert second.written == 0 and len(_decisions(r)) == n
    assert sum(second.planned.values()) == 0 and sum(second.present.values()) == n - 1   # the set_owner row is its own


def test_every_row_is_marked_and_takes_its_time_actor_and_root_from_the_source(reg):
    r, shared, private = reg
    bf.run(r, dry_run=False)
    rows = _decisions(r)
    assert all(x["source"] == "backfill" and json.loads(x["offer_json"]) == dl.NOT_RECORDED for x in rows)
    assert all(x["schema_version"] == 1 and x["source_key"] for x in rows)
    by = {(x["kind"], x["action"], x["entity_slug"]): x for x in rows}
    created = by[("define", "create", shared)]
    assert (created["actor"], created["root_type"], created["root_slug"]) == (OWNER, "investigation", shared)
    assert created["ts"].startswith("2026-01-01T10:00:00")
    member = by[("define", "add_member", private)]
    assert member["actor"] == bf.UNKNOWN_ACTOR, "no actor was kept for a member: unknown, never guessed"
    assert json.loads(member["choice_json"]) == {"entity_type": "repo", "entity_slug": "crm", "state": "in-scope"}
    wl = by[("define", "add_member", "candidates")]
    assert (wl["root_type"], wl["root_slug"]) == ("work_list", "candidates")
    publish = by[("publish", "publish", "crm")]
    assert (publish["actor"], publish["root_type"]) == (bf.UNKNOWN_ACTOR, "unfiled")


def test_disposition_changes_chain_and_say_set_then_change(reg):
    r, _shared, _private = reg
    bf.run(r, dry_run=False)
    first, second = [x for x in _decisions(r) if x["kind"] == "disposition"]
    assert (first["action"], first["actor"], first["outcome_of"]) == ("set", OWNER, "")
    assert (second["action"], second["actor"], second["outcome_of"]) == ("change", bf.UNKNOWN_ACTOR, first["id"])


def test_a_private_investigations_history_stays_private(reg):
    r, shared, private = reg
    bf.run(r, dry_run=False)
    seen_by_other = {x["root_slug"] for x in dl.list_decisions(r, user_id=OTHER, limit=1000)}
    assert private not in seen_by_other and shared in seen_by_other
    mine = [x for x in dl.list_decisions(r, root_slug=private, user_id=OWNER, limit=1000)]
    assert {x["action"] for x in mine} == {"create", "add_member"}
    assert all(x["visibility"] == "creator-only" for x in mine)


def test_no_text_a_person_wrote_is_copied_but_a_dispositions_reason_as_its_reason(reg):
    r, _shared, private = reg
    bf.run(r, dry_run=False)
    rows = _decisions(r)
    assert [x["reason_text"] for x in rows if x["kind"] == "disposition"] == [REASON, REASON]
    dump = json.dumps([{k: v for k, v in x.items() if k != "reason_text" or x["kind"] != "disposition"} for x in rows])
    assert NOTE not in dump and REASON not in dump and "d" * 600 not in dump
    created = next(x for x in _decisions(r) if x["action"] == "create" and x["entity_slug"] == private)
    assert json.loads(created["choice_json"])["description"]["new"] == {"head": "d" * 200, "more": 400, "length": 600}
    journal = next(x for x in _decisions(r) if x["kind"] == "feedback")
    assert json.loads(journal["choice_json"]) == {"journal_id": "j1", "suggested_to": ["erin"]}


def test_history_after_the_trace_went_live_is_left_to_it(reg):
    r, _shared, _private = reg
    with r._conn() as c:
        c.execute("INSERT INTO activity_log (id, ts, operation, intent, entity_type, entity_slug, status) "
                  "VALUES ('pub-new', '2099-01-01T00:00:00+00:00', 'publish', 'curate', 'repo', 'crm', 'ok')")
    report = bf.run(r, dry_run=False)
    assert report.skipped["activity_log: at or after the trace went live"] == 1
    assert not [x for x in _decisions(r) if "pub-new" in x["choice_json"]]


def test_an_owner_comes_only_from_a_recorded_creator(reg):
    r, _shared, _private = reg
    bf.run(r, dry_run=False)
    with r._conn() as c:
        owners = {x["slug"]: x["created_by"] for x in
                  c.execute("SELECT slug, created_by FROM investigations WHERE slug LIKE 'ownerless-%'").fetchall()}
    assert owners == {"ownerless-known": "erin", "ownerless-unknown": ""}, "no record: it stays ownerless"
    [row] = [x for x in _decisions(r) if x["action"] == "set_owner"]
    assert json.loads(row["choice_json"])["owner"] == {"old": "", "new": "erin"}
    assert row["actor"] == dl.SERVICE_ACTOR
    bf.run(r, dry_run=False)
    assert len([x for x in _decisions(r) if x["action"] == "set_owner"]) == 1


def test_a_service_or_unknown_creator_is_not_an_owner(reg):
    r, _shared, _private = reg
    with r._conn() as c:
        c.execute("UPDATE decisions SET actor = ? WHERE entity_slug = 'ownerless-known'", (dl.SERVICE_ACTOR,))
    assert bf.run(r, dry_run=True).owners == []


def test_the_cli_dry_run_writes_nothing(reg):
    from typer.testing import CliRunner

    from resource_explorer.cli.main import app

    r, _shared, _private = reg
    out = CliRunner().invoke(app, ["decisions", "backfill", "--dry-run"])
    assert out.exit_code == 0, out.output
    assert "dry run: nothing written" in out.output and "investigations" in out.output
    assert _decisions(r) == []


def test_on_postgres_it_writes_once_and_a_second_run_adds_nothing(pg_registry, monkeypatch):
    """The same SQL on the registry's default engine (the PG tier: skipped without PGVECTOR_PASSWORD)."""
    r = pg_registry
    with r._conn() as c:
        c.execute("INSERT INTO investigations (slug, display_name, created_by, created_at, status, visibility) "
                  "VALUES ('pg-study', 'PG study', 'owen', ?, 'open', 'shared')", (OLD.format(1),))
        for i, d in ((2, "using"), (3, "tracking")):
            c.execute("INSERT INTO repo_disposition_history (entity_type, entity_slug, github_url, disposition, reason,"
                      " decided_by, decided_at) VALUES ('repo', 'pg-crm', 'https://github.com/x/pg-crm', ?, '', ?, ?)",
                      (d, OWNER, OLD.format(i)))
    assert bf.run(r, dry_run=True).written == 0
    first = bf.run(r, dry_run=False)
    assert first.written >= 3
    assert bf.run(r, dry_run=False).written == 0
    rows = [x for x in _decisions(r) if x["entity_slug"] in ("pg-study", "pg-crm")]
    assert {(x["kind"], x["action"]) for x in rows} == {("define", "create"), ("disposition", "set"),
                                                        ("disposition", "change")}


def test_an_entry_or_publish_filed_on_a_private_investigation_stays_private(reg):
    """A chat-turn journal entry and a journal publish are filed on the investigation itself: they take its root."""
    r, shared, private = reg
    with r._conn() as c:
        c.execute("INSERT INTO resource_journal (id, entity_type, entity_slug, author, written_at, body, suggested_to) "
                  "VALUES ('turn1', 'investigation', ?, ?, ?, 'a chat turn', '[\"erin\"]')", (private, OWNER, OLD.format(7)))
        c.execute("INSERT INTO activity_log (id, ts, operation, intent, entity_type, entity_slug, status) "
                  "VALUES ('pub-journal', ?, 'publish', 'curate', 'investigation', ?, 'ok')", (OLD.format(8), private))
        c.execute("INSERT INTO resource_journal (id, entity_type, entity_slug, author, written_at, body, suggested_to) "
                  "VALUES ('turn2', 'investigation', ?, ?, ?, 'a chat turn', '[]')", (shared, OWNER, OLD.format(7)))
    bf.run(r, dry_run=False)
    seen = json.dumps(dl.list_decisions(r, user_id=OTHER, limit=1000))
    assert private not in seen and "turn1" not in seen and "pub-journal" not in seen
    assert "turn2" in seen, "an entry on a shared investigation is seen as before"
    mine = json.dumps(dl.list_decisions(r, root_slug=private, user_id=OWNER, limit=1000))
    assert "turn1" in mine and "pub-journal" in mine


def test_an_entry_on_an_investigation_that_no_longer_exists_is_creator_only(reg):
    r, _shared, _private = reg
    with r._conn() as c:
        c.execute("INSERT INTO resource_journal (id, entity_type, entity_slug, author, written_at, body, suggested_to) "
                  "VALUES ('gone1', 'investigation', 'deleted-study', ?, ?, 'x', '[]')", (OWNER, OLD.format(7)))
    bf.run(r, dry_run=False)
    [row] = [x for x in _decisions(r) if '"gone1"' in x["choice_json"]]
    assert (row["root_type"], row["root_slug"], row["visibility"]) == ("investigation", "deleted-study", "creator-only")
    assert "gone1" not in json.dumps(dl.list_decisions(r, user_id=OTHER, limit=1000))
    assert "gone1" in json.dumps(dl.list_decisions(r, user_id=OWNER, limit=1000)), "its author still sees it"



def test_a_resource_in_two_lists_of_one_investigation_is_counted_as_the_one_row_written(reg):
    """Found on a real run: the dry run said 355 and the run wrote 350, because five resources were each in two resource
    lists of one investigation. A membership is keyed investigation:type:slug, so the pair is ONE decision: the dry run
    counts it once, the write writes it once (the earliest), and the fold is said in the report."""
    r, _shared, private = reg
    with r._conn() as c:
        c.execute("INSERT INTO working_sets (slug, display_name, created_at) VALUES ('ws-second', 'ws2', ?)",
                  (OLD.format(2),))
        c.execute("INSERT INTO investigation_resource_lists (investigation_slug, working_set_slug, added_at) "
                  "VALUES (?, 'ws-second', ?)", (private, OLD.format(2)))
        c.execute("INSERT INTO working_set_members (working_set_slug, entity_type, entity_slug, state, added_at) "
                  "VALUES ('ws-second', 'repo', 'crm', 'in-scope', ?)", (OLD.format(2),))     # earlier than ws-private's
    dry = bf.run(r, dry_run=True)
    assert dry.planned[("investigation_members", "define")] == 1
    assert dry.skipped["investigation_members: the same member more than once (one decision kept, the earliest)"] == 1
    real = bf.run(r, dry_run=False)
    members = [d for d in _decisions(r) if d["source_key"].startswith("investigation_members:")]
    assert len(members) == dry.planned[("investigation_members", "define")] == 1
    assert bf._when(members[0]["ts"]) == bf._when(OLD.format(2))   # the earliest of the two
    assert real.written == sum(dry.planned.values()) + len(dry.owners)
