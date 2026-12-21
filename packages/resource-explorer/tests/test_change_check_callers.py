"""Check for changes, the callers (part 2): the Start card, a schedule, an Automate subscription and the batch route.

They sit on the one code path of change_check.py (tests/test_change_check.py), so what is tested here is what each does
with the answer: a change makes the card stale with the kind's own fix; "could not tell" is said and never clears or
freshens anything; a schedule only flags (no survey, no import, nothing queued) and is itself the actor of the
decision; a subscription hears once per change and once when a source has not answered N times in a row."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest import mock

import pytest

from resource_explorer import change_check as cc
from resource_explorer import decision_log as dl
from resource_explorer import scheduler
from resource_explorer import start_summary as ss
from resource_explorer.config import StartSettings
from resource_explorer.registry import FileSystemEntity
from tests.test_change_check import (  # noqa: F401 -- fixtures and fixtures' helpers
    WALK_AT,
    FakeGitHub,
    _db,
    _fs,
    _open_data,
    _repo,
    registry,
    signed_in,
)


@pytest.fixture
def share(registry, tmp_path):  # noqa: F811
    root = _fs(registry, tmp_path)
    just_before = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
    with registry._conn() as conn:
        conn.execute("UPDATE file_systems SET last_surveyed_at = ?, file_count = 3 WHERE slug = 'share'", (just_before,))
    return root


def _card(registry, kind="filesystem", slug="share"):  # noqa: F811
    return ss.card(registry, kind, slug, limits=StartSettings())


def _n_runs(registry) -> int:  # noqa: F811
    with registry._conn() as conn:
        return conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0]


# ── the Start card ──────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_change_makes_the_card_stale_with_survey_again_as_the_fix(registry, share):  # noqa: F811
    before = _card(registry)
    assert before["stale"]["stale"] is False and before["change_check"] is None and before["can_check"] is True
    (share / "top.csv").write_text("changed")
    cc.run_check(registry, "filesystem", "share", actor="alice")
    card = _card(registry)
    assert card["stale"]["stale"] is True and card["stale"]["fix"] == ss.SURVEY
    assert "changed: 1 file(s) changed size or modified time: top.csv" in card["stale"]["why"]


def test_unchanged_is_said_at_its_level_and_could_not_tell_is_said_as_that(registry, share, tmp_path):  # noqa: F811
    cc.run_check(registry, "filesystem", "share")
    said = _card(registry)["change_check"]
    assert said["result"] == cc.UNCHANGED and said["words"].startswith("unchanged at the top two folder levels")
    share.rename(tmp_path / "away")
    cc.run_check(registry, "filesystem", "share")
    card = _card(registry)
    assert card["change_check"]["result"] == cc.COULD_NOT_TELL and card["stale"]["stale"] is False
    assert card["change_check"]["words"].startswith("could not tell: source unreachable")


def test_a_card_reads_one_check_unless_one_of_them_says_changed(registry, share, monkeypatch):  # noqa: F811
    for _ in range(4):
        cc.run_check(registry, "filesystem", "share")
    read, real = [], registry.query_step_runs

    def counted(**kw):
        rows = real(**kw)
        if kw.get("step_key") == cc.STEP_KEY:
            read.append(len(rows))
        return rows

    monkeypatch.setattr(registry, "query_step_runs", counted)
    said = cc.notice(registry, "filesystem", "share")
    assert said["latest"]["result"] == cc.UNCHANGED and said["changed"] is None and sum(read) == 1
    (share / "top.csv").write_text("changed")
    cc.run_check(registry, "filesystem", "share")
    assert cc.notice(registry, "filesystem", "share")["changed"]["result"] == cc.CHANGED


def test_neither_could_not_tell_nor_another_method_clears_a_change(registry, share, tmp_path):  # noqa: F811
    (share / "a" / "one.txt").write_text("changed at level two")
    cc.run_check(registry, "filesystem", "share")                                  # depth 2 sees it
    assert cc.run_check(registry, "filesystem", "share", {"depth": 1})["result"] == cc.UNCHANGED
    assert _card(registry)["stale"]["stale"] is True, "a shallower look does not clear it"
    share.rename(tmp_path / "away")
    cc.run_check(registry, "filesystem", "share")
    (tmp_path / "away").rename(share)
    card = _card(registry)
    assert card["stale"]["stale"] is True and card["change_check"]["result"] == cc.COULD_NOT_TELL


def _surveyed_later(registry, table, slug):  # noqa: F811
    later = (datetime.now(UTC) + timedelta(minutes=1)).isoformat()
    with registry._conn() as conn:
        conn.execute(f"UPDATE {table} SET last_surveyed_at = ? WHERE slug = ?", (later, slug))
    return later


def test_a_change_stands_until_the_walk_it_was_compared_with_is_renewed(registry, share):  # noqa: F811
    (share / "top.csv").write_text("changed")
    cc.run_check(registry, "filesystem", "share")
    later = _surveyed_later(registry, "file_systems", "share")
    assert _card(registry)["stale"]["stale"] is True, "a survey that did not walk again clears nothing"
    rows = registry.list_filesystem_walk_files("share", registry.list_filesystem_walk_runs("share")[0]["run_id"])
    registry.add_filesystem_walk_files("share", later, [{**r, "hash_state": "not_hashed"} for r in rows])
    card = _card(registry)
    assert card["stale"]["stale"] is False and card["change_check"] is None


def _egeria_survey(registry, at):  # noqa: F811
    """A completed Egeria Folder Survey of the share whose report RE has read back."""
    from resource_explorer.native_survey_run import FOLDER_SURVEY_QN as QN

    registry.record_native_survey_submission("filesystem", "share", QN, at, engine_action_guid="ea-1", submitted_by="p")
    registry.record_native_survey_readback("ea-1", read_at=at, status="COMPLETED")
    registry.record_native_survey_report("ea-1", entity_type="filesystem", slug="share", process_qualified_name=QN, report_guid="r-1",
                                         report_at=at, read_at=at, annotations=[{"guid": "a1", "annotation_type": "X"}])


@pytest.mark.parametrize("outcome, again", [("egeria_verified", "Detail every file"), ("expected_reachable", "Detail every file"),
                                            ("", "Survey again")])
def test_after_egerias_own_survey_an_older_walk_finds_no_change_again(registry, share, outcome, again):  # noqa: F811
    if outcome:
        registry.record_reachability_check("share", probed_at="2026-12-01T09:00:00+00:00", outcome=outcome, probed_from="test")
    (share / "top.csv").write_text("changed")
    assert cc.run_check(registry, "filesystem", "share")["result"] == cc.CHANGED
    assert _card(registry)["stale"]["stale"] is True, "Egeria has not surveyed since: it stands"

    at = datetime.now(UTC).isoformat()
    _egeria_survey(registry, at)
    assert _card(registry)["stale"]["stale"] is False, "the survey clears it"
    got = cc.run_check(registry, "filesystem", "share")
    assert got["result"] == cc.COULD_NOT_TELL, "not the same change against the same old walk"
    assert "RE keeps none for that survey" in got["details"][0] and again in got["details"][0]
    card = _card(registry)
    assert card["stale"]["stale"] is False and card["change_check"]["result"] == cc.COULD_NOT_TELL

    # A walk measured beside Egeria's survey is compared with again
    rows = registry.list_filesystem_walk_files("share", registry.list_filesystem_walk_runs("share")[0]["run_id"])
    registry.add_filesystem_walk_files("share", datetime.now(UTC).isoformat(), [{**r, "hash_state": "not_hashed"} for r in rows])
    assert cc.run_check(registry, "filesystem", "share")["result"] == cc.CHANGED, "those rows still hold the old size"
    assert _card(registry)["stale"]["stale"] is True


@pytest.mark.parametrize("method, live, table, renewed", [
    ("structure", [{"table_schema": "s", "table_name": "t2", "column_name": "id", "data_type": "integer"}], "database_tables",
     {"schema_name": "s", "table_name": "t2", "row_count": 5}),
    ("statistics", [{"schemaname": "s", "relname": "t", "n_tup_ins": 9, "n_tup_upd": 0, "n_tup_del": 0}], "database_table_activity",
     {"schema_name": "s", "table_name": "t", "rows_inserted": 9, "rows_updated": 0, "rows_deleted": 0})])
def test_a_databases_change_stands_until_what_its_method_compares_with_is_renewed(registry, monkeypatch, method, live, table, renewed):  # noqa: F811
    _db(registry, monkeypatch, live=live)
    assert cc.run_check(registry, "database", "db", {"method": method})["result"] == cc.CHANGED
    later = (datetime.now(UTC) + timedelta(minutes=1)).isoformat()
    assert cc.held_at(registry, "database", "db", method) == WALK_AT
    assert cc.notice(registry, "database", "db", later)["changed"], "a survey that renewed something else"
    registry.write_detail_rows(table, "db", later, rows=[renewed])
    assert cc.notice(registry, "database", "db", later)["changed"] is None


# ── a repository: the code that was read, not the last survey of any kind ───────────────────────────────────────────

@pytest.fixture
def repo(registry):  # noqa: F811
    """A repository whose code was read at commit aaaaaaa, then found by a check to be at ccccccc."""
    _repo(registry)
    for key, month, sha, ms in (("repo_file_inventory", 12, "a" * 40, {"wall_ms": 40000, "acquisition_ms": 20000}),
                                ("repo_file_inventory", 11, "9" * 40, {"wall_ms": 999000}),
                                ("repo_health", 12, None, {"wall_ms": 5000})):
        registry.record_step_run("r", key, f"2026-{month}-01T10:00:00+00:00", metrics=ms, survey_commit_sha=sha)
    with registry._conn() as conn:
        conn.execute("UPDATE projects SET last_surveyed_at = ? WHERE slug = 'r'", ((datetime.now(UTC) - timedelta(minutes=5)).isoformat(),))
    assert cc.run_check(registry, "repo", "r", github=FakeGitHub(head="c" * 40))["result"] == cc.CHANGED
    return registry


def test_a_scouting_scan_does_not_clear_a_repositorys_change_and_reading_the_code_does(repo):
    _surveyed_later(repo, "projects", "r")                                          # the Scouting scan: no code read
    card = _card(repo, "repo", "r")
    assert card["stale"]["stale"] is True and "head moved from aaaaaaa to ccccccc" in card["stale"]["why"]
    repo.record_repo_branch_runs("r", "run2", [{"ref_name": "main", "ref_kind": "branch", "surveyed_commit": "c" * 40,
                                                "tier": "surveyed", "is_default": 1}])
    assert _card(repo, "repo", "r")["stale"]["stale"] is False
    assert cc.run_check(repo, "repo", "r", github=FakeGitHub(head="c" * 40))["result"] == cc.UNCHANGED


def test_survey_again_on_a_changed_repository_reads_the_code_and_says_what_it_costs(repo, monkeypatch):
    from resource_explorer import repo_read_again as again

    stale = {"stale": True, "fix": ss.SURVEY, "why": "x", "source_changed": True}
    state = {"surveyed": True, "to_review": 0, "to_send": 0, "published": None, "in_flight": False}
    plan = again.plan(repo, "r")
    assert plan["steps"] == ["repo_file_inventory"], "only the steps that read code"
    assert plan["words"] == ("Downloads the code again and reruns the survey step that reads it. "
                             "Last time: about 1m 00s."), "the newest run's time and its download"
    b = ss.button("repo", **state, stale=stale, read_again=plan["words"])
    assert b["state"] == ss.SURVEY_AGAIN and b["run"] == again.RUN and b["reads"] == plan["words"]
    assert ss.button("repo", **state, stale={**stale, "source_changed": False})["run"] == "repo_scouting_scan", "old by age only"
    seen = {}
    real = ss.button
    monkeypatch.setattr(ss, "button", lambda kind, **kw: seen.update(kw) or real(kind, **kw))
    _card(repo, "repo", "r")
    assert seen["read_again"] == plan["words"], "the card gives the button its cost"


def test_the_cost_is_never_guessed(registry):  # noqa: F811
    from resource_explorer import repo_read_again as again

    _repo(registry)
    plan = again.plan(registry, "r")
    assert plan["steps"] == [again.DEFAULT_STEP] and plan["words"].endswith("has not been measured yet.")
    registry.record_step_run("r", "repo_file_inventory", "2026-12-01T10:00:00+00:00", metrics={"wall_ms": 3000}, survey_commit_sha="a" * 40)
    registry.record_step_run("r", "repo_secret_scan", "2026-12-01T10:00:00+00:00", metrics={}, survey_commit_sha="a" * 40)
    plan = again.plan(registry, "r")
    assert plan["steps"] == ["repo_file_inventory", "repo_secret_scan"]
    assert plan["words"].endswith("the 2 survey steps that read it. Last time: about 3s (1 of 2 steps timed).")


def test_the_route_queues_the_code_steps_once_and_no_scouting_scan(repo, signed_in, monkeypatch):  # noqa: F811
    import json

    from fastapi.testclient import TestClient

    from resource_explorer.auth import create_access_token
    from resource_explorer.web.app import app
    from tests.zone_fakes import open_access

    open_access(monkeypatch)
    headers = {"Authorization": "Bearer " + create_access_token(user_id="alice", egeria_token="t")}
    got = TestClient(app).post("/api/projects/r/read-code-again", headers=headers)
    assert got.status_code == 200, got.text
    with repo._conn() as conn:
        rows = [dict(r) for r in conn.execute("SELECT id, kind, target, result_ref FROM runs").fetchall()]
    assert [(r["id"], r["kind"], r["result_ref"]) for r in rows] == [(got.json()["run_id"], "stage_batch", got.json()["activity_id"])]
    assert json.loads(rows[0]["target"]) == {"slug": "r", "stage": "code-reading", "step_keys": ["repo_file_inventory"]}
    assert TestClient(app).post("/api/projects/none/read-code-again", headers=headers).status_code == 404


def test_open_data_that_changed_is_fixed_by_reimport():
    got = ss.staleness("open_data", imported_at="2026-12-10T00:00:00+00:00", limits=StartSettings(),
                       now=datetime(2026, 12, 12, tzinfo=UTC),
                       source_changed={"checked_at": "2026-12-11T09:00:00+00:00", "words": "changed: resource added: b"})
    assert got["stale"] and got["fix"] == ss.IMPORT and got["why"] == "checked 2026-12-11, changed: resource added: b"


def test_a_resource_never_surveyed_offers_no_check(registry, tmp_path):  # noqa: F811
    registry.register_filesystem(FileSystemEntity(slug="bare", display_name="Bare", local_mount_point=str(tmp_path)))
    assert _card(registry, slug="bare")["can_check"] is False


def _access(monkeypatch, allowed):
    """Who may start a survey, decided here; returns what was asked."""
    from types import SimpleNamespace

    asked = []

    def decide(registry_, entity_type, slug, write, **kw):
        asked.append((entity_type, slug, write))
        return SimpleNamespace(allowed=allowed, reason="" if allowed else "alice may not start an action on this resource")

    monkeypatch.setattr("resource_explorer.workflows.curate.resource_access", decide)
    return asked


@pytest.mark.parametrize("path", ["read-code-again", "scouting-scan"])
def test_starting_a_repository_survey_needs_the_start_right_as_a_file_system_does(repo, signed_in, monkeypatch, path):  # noqa: F811
    from fastapi.testclient import TestClient

    from resource_explorer.auth import create_access_token
    from resource_explorer.web.app import app

    headers = {"Authorization": "Bearer " + create_access_token(user_id="alice", egeria_token="t")}
    asked = _access(monkeypatch, False)
    before = len(repo.list_activity(entity_type="repo", entity_slug="r", limit=50))
    r = TestClient(app).post(f"/api/projects/r/{path}", headers=headers)
    assert r.status_code == 403 and r.json()["detail"] == "alice may not start an action on this resource"
    assert asked == [("repo", "r", "start_action")]
    assert _n_runs(repo) == 0 and len(repo.list_activity(entity_type="repo", entity_slug="r", limit=50)) == before
    _access(monkeypatch, True)
    assert TestClient(app).post(f"/api/projects/r/{path}", headers=headers).status_code == 200 and _n_runs(repo) == 1


def test_the_repositorys_button_is_disabled_with_the_reason_before_any_press(repo, signed_in, monkeypatch):  # noqa: F811
    from fastapi.testclient import TestClient

    from resource_explorer.auth import create_access_token
    from resource_explorer.web.app import app

    headers = {"Authorization": "Bearer " + create_access_token(user_id="alice", egeria_token="t")}
    repo.set_disposition_for_entity("repo", "r", "investigating")   # out of date counts once it is taken on
    asked = _access(monkeypatch, False)
    b = TestClient(app).get("/api/start/repo/r", headers=headers).json()["button"]
    assert (b["state"], b["enabled"], b["refused"]) == (ss.SURVEY_AGAIN, False, True)
    assert b["why"] == "alice may not start an action on this resource" and asked == [("repo", "r", "start_action")]
    _access(monkeypatch, True)
    b = TestClient(app).get("/api/start/repo/r", headers=headers).json()["button"]
    assert b["enabled"] is True and "refused" not in b


def test_who_may_start_is_asked_only_where_the_button_starts_a_repository_survey(repo, share):
    repo.set_disposition_for_entity("repo", "r", "investigating")   # out of date counts once it is taken on
    asked = []

    def ask(entity_type, slug):
        asked.append(slug)
        raise RuntimeError("Egeria did not answer")

    b = ss.card(repo, "repo", "r", limits=StartSettings(), start_refusal=ask)["button"]
    assert b["enabled"] is False and b["why"] == "Whether you may start a survey could not be checked."
    ss.card(repo, "filesystem", "share", limits=StartSettings(), start_refusal=ask)
    repo.record_repo_branch_runs("r", "run2", [{"ref_name": "main", "ref_kind": "branch", "surveyed_commit": "c" * 40,
                                                "tier": "surveyed", "is_default": 1}])
    assert ss.card(repo, "repo", "r", limits=StartSettings(), start_refusal=ask)["button"]["state"] not in (ss.OVERVIEW, ss.SURVEY_AGAIN)
    assert asked == ["r"], "not for a file system, nor for a repository with nothing to start"


# ── a schedule ──────────────────────────────────────────────────────────────────────────────────────────────────────

def _schedule(registry, slug="share", entity_type="filesystem"):  # noqa: F811
    registry.save_schedule(entity_type=entity_type, entity_slug=slug, analysis_id=cc.STEP_KEY, schedule="daily",
                           enabled=True, created_by="alice")


def _fire(registry):  # noqa: F811
    """Make the schedule due and run the timer's own pass."""
    with registry._conn() as conn:
        conn.execute("UPDATE resource_schedules SET next_run = '2020-01-01T00:00:00+00:00'")
    scheduler._run_due()


def test_a_scheduled_check_flags_and_never_queues_a_survey(registry, share):  # noqa: F811
    _schedule(registry)
    (share / "top.csv").write_text("changed")
    before = _n_runs(registry)
    with mock.patch.object(scheduler, "_execute", side_effect=AssertionError("no survey path")):
        _fire(registry)
    assert _n_runs(registry) == before, "nothing is queued: it flags only"
    a = cc.history(registry, "filesystem", "share")[0]
    assert a["result"] == cc.CHANGED and a["actor"] == cc.SCHEDULE_ACTOR and a["set_by"] == "alice"
    row = dl.list_decisions(registry, entity_slug="share", limit=5)[0]
    assert row["actor"] == cc.SCHEDULE_ACTOR and row["choice"]["by"] == "schedule (set by alice)"
    sched = registry.get_schedules("filesystem", "share")[0]
    assert sched["last_run_status"] == "ok" and sched["last_run_activity_id"] == a["activity_id"]
    with registry._conn() as conn:
        ops = [r[0] for r in conn.execute("SELECT operation FROM activity_log WHERE entity_slug = 'share'").fetchall()]
    assert ops == ["discover"], "one row for the check, and no 'survey' row"


def test_a_scheduled_check_that_is_refused_is_an_error_with_its_words(registry, share):  # noqa: F811
    _schedule(registry)
    assert cc._claim("filesystem", "share")
    try:
        _fire(registry)
    finally:
        cc._release("filesystem", "share")
    sched = registry.get_schedules("filesystem", "share")[0]
    assert sched["last_run_status"] == "error"
    assert "already checking" in registry.get_activity(sched["last_run_activity_id"])["summary"]


def test_the_schedule_route_takes_the_kinds_a_check_reads(registry, share, signed_in):  # noqa: F811
    from fastapi import HTTPException

    from resource_explorer.a2a_auth import current_caller
    from resource_explorer.web.routes import schedules as route

    _open_data(registry)
    entry = route.ScheduleEntry(analysis_id=cc.STEP_KEY, schedule="weekly")
    assert registry.list_all_schedules() == [], "no default schedule"
    assert route.save_schedule("filesystem", "share", entry)["status"] == "ok"
    assert route.save_schedule("open_data", "ds", entry)["status"] == "ok"
    with pytest.raises(HTTPException) as e:
        route.save_schedule("work_list", "wl", entry)
    assert e.value.status_code == 422 and "on one resource" in e.value.detail
    with pytest.raises(HTTPException) as e:
        route.save_schedule("filesystem", "nope", entry)
    assert e.value.status_code == 404
    out = route.run_schedule_now("filesystem", "share", cc.STEP_KEY)
    assert out["status"] == "ok" and out["change_check"].startswith("unchanged at")
    assert cc.history(registry, "filesystem", "share")[0]["actor"] == "alice", "run now is the person's own check"
    token = current_caller.set(None)
    try:
        with pytest.raises(HTTPException) as e:
            route.save_schedule("filesystem", "share", entry)
        assert e.value.status_code == 401
    finally:
        current_caller.reset(token)


# ── a subscription ──────────────────────────────────────────────────────────────────────────────────────────────────

def _rfas(registry) -> list[str]:  # noqa: F811
    with registry._conn() as conn:
        return [r[0] for r in conn.execute("SELECT summary FROM activity_log WHERE operation = 'rfa' ORDER BY ts").fetchall()]


def test_a_subscription_hears_once_per_change(registry, share):  # noqa: F811
    _schedule(registry)
    registry.create_subscription("filesystem", "share", cc.STEP_KEY, "")
    _fire(registry)
    assert _rfas(registry) == [], "unchanged is not news"
    (share / "top.csv").write_text("changed")
    _fire(registry)
    assert _rfas(registry) == ["Share: changed at the source"]
    _fire(registry)
    assert len(_rfas(registry)) == 1, "the same difference the next day is not news"
    (share / "new.txt").write_text("n")
    _fire(registry)
    assert len(_rfas(registry)) == 2, "a further change is"


def test_a_subscription_hears_when_a_source_could_not_be_read_n_times_in_a_row(registry, share, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv(cc.COULD_NOT_TELL_TIMES_ENV, "2")
    _schedule(registry)
    registry.create_subscription("filesystem", "share", cc.STEP_KEY, "Shared files")
    share.rename(tmp_path / "away")
    _fire(registry)
    assert _rfas(registry) == []
    cc.run_check(registry, "filesystem", "share", actor="alice")       # a person's own press is not the schedule's count
    _fire(registry)
    assert _rfas(registry) == ["Shared files: could not tell 2 times in a row"]
    _fire(registry)
    assert len(_rfas(registry)) == 1, "said once, not every day after"


def test_open_data_can_be_watched(registry, signed_in):  # noqa: F811
    from resource_explorer.web.routes import automate as route

    _open_data(registry)
    got = route.create_subscription(route.CreateSubscriptionRequest(entity_type="open_data", entity_slug="ds",
                                                                    analysis_id=cc.STEP_KEY))
    assert got.has_schedule is False


# ── a check is not a survey ─────────────────────────────────────────────────────────────────────────────────────────

def test_a_check_does_not_stand_in_for_a_surveys_steps(registry, share):  # noqa: F811
    """step_runs holds the checks, and a survey row counts as "its steps are on record" when any step run started in
    the two hours before it: a check there would hide a survey whose steps were never recorded."""
    cc.run_check(registry, "filesystem", "share")
    assert cc.STEP_KEY not in {k for k, _ in registry._step_run_times("filesystem", "share")}


def test_both_spellings_of_a_slug_share_one_history(registry, tmp_path):  # noqa: F811
    registry.register_filesystem(FileSystemEntity(slug="my_share", display_name="M", local_mount_point=str(tmp_path)))
    if registry.get_filesystem("my-share") is None:
        pytest.skip("this registry takes one spelling")
    a = cc.run_check(registry, "filesystem", "my-share")
    assert a["slug"] == registry.get_filesystem("my_share").slug
    assert [h["id"] for h in cc.history(registry, "filesystem", "my_share")] == [a["id"]]


# ── the batch route ─────────────────────────────────────────────────────────────────────────────────────────────────

def test_check_all_by_route_for_an_investigation_and_a_work_list(registry, share, signed_in):  # noqa: F811
    from fastapi import HTTPException

    from resource_explorer.web.routes import change_checks as route
    from resource_explorer.work_lists import WorkLists

    inv = registry.create_investigation("Looking", egeria_binding="local")
    registry.add_working_set_member(registry.get_or_create_working_set(inv["slug"])["slug"], "filesystem", "share")
    out = route.start_check(route.CheckRequest(investigation=inv["slug"]), request=None)
    assert [q["slug"] for q in out["queued"]] == ["share"] and out["scope"] == f"investigation:{inv['slug']}"
    wl = WorkLists(registry).create("L", ["share"], entity_type="filesystem")
    assert len(route.start_check(route.CheckRequest(work_list=wl["slug"]), request=None)["queued"]) == 1
    with pytest.raises(HTTPException) as e:
        route.start_check(route.CheckRequest(work_list="nope"), request=None)
    assert e.value.status_code == 404


def test_a_caller_without_rights_may_check_but_is_refused_survey_again(registry, share, signed_in, monkeypatch):  # noqa: F811
    """An automation signs in like anyone: the check is a read, and acting on it keeps the fix route's own rights."""
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from resource_explorer.auth import create_access_token
    from resource_explorer.web.app import app

    asked = []

    def no(registry_, entity_type, slug, write, **kw):
        asked.append(write)
        return SimpleNamespace(allowed=False, reason="alice may not start an action on this resource")

    monkeypatch.setattr("resource_explorer.workflows.curate.resource_access", no)
    client = TestClient(app)
    headers = {"Authorization": "Bearer " + create_access_token(user_id="alice", egeria_token="t")}
    (share / "top.csv").write_text("changed")
    got = client.post("/api/v1/change-checks", headers=headers, json={"kind": "filesystem", "slug": "share"})
    assert got.status_code == 200 and got.json()["result"] == cc.CHANGED and asked == []
    before = _n_runs(registry)
    r = client.post("/api/filesystems/share/stage-survey", headers=headers, json={"stage": "scouting"})
    assert r.status_code == 403 and "may not start an action" in r.json()["detail"] and asked == ["start_action"]
    assert _n_runs(registry) == before
