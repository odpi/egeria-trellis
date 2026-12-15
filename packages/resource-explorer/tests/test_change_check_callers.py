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
    _fs,
    _open_data,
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


def test_a_check_from_before_the_last_survey_says_nothing_about_now(registry, share):  # noqa: F811
    (share / "top.csv").write_text("changed")
    cc.run_check(registry, "filesystem", "share")
    later = (datetime.now(UTC) + timedelta(minutes=1)).isoformat()
    with registry._conn() as conn:
        conn.execute("UPDATE file_systems SET last_surveyed_at = ? WHERE slug = 'share'", (later,))
    card = _card(registry)
    assert card["stale"]["stale"] is False and card["change_check"] is None


def test_open_data_that_changed_is_fixed_by_reimport():
    got = ss.staleness("open_data", imported_at="2026-12-10T00:00:00+00:00", limits=StartSettings(),
                       now=datetime(2026, 12, 12, tzinfo=UTC),
                       source_changed={"checked_at": "2026-12-11T09:00:00+00:00", "words": "changed: resource added: b"})
    assert got["stale"] and got["fix"] == ss.IMPORT and got["why"] == "checked 2026-12-11, changed: resource added: b"


def test_a_resource_never_surveyed_offers_no_check(registry, tmp_path):  # noqa: F811
    registry.register_filesystem(FileSystemEntity(slug="bare", display_name="Bare", local_mount_point=str(tmp_path)))
    assert _card(registry, slug="bare")["can_check"] is False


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
