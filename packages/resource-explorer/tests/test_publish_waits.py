"""A publish waiting for a private investigation's owner is a wait, not a run, and it always closes. SYNTHETIC data.

Found on one host (2026-12-14): 27 `catalog` rows with status `pending` ("waits for <owner> to publish ..."),
written 2026-10-14 by private_publish.record_waiting and never closed. Start counted `pending` as a run in flight,
so 14 cards polled every 10 seconds for ever and their "Survey again" stayed disabled. Pinned here:
  * a wait is not in flight, and the card's button is not held by it;
  * the owner it waits on sees a needs line; anyone else a plain "waiting for <owner> to publish since <date>",
    with Withdraw for the person it ran as;
  * it closes three ways, each a row beside the wait that names it (never a deletion): published, withdrawn,
    expired after RE_PUBLISH_WAIT_DAYS days (default 5);
  * GET /api/analyses/facts for open data answers 200 and empty, with words, instead of a 500.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from resource_explorer import publish_waits as pw
from resource_explorer import start_summary as ss
from resource_explorer.a2a_auth import CallerIdentity
from resource_explorer.registry import ActivityEntry, FileSystemEntity, ProjectRegistry

OWNER, ASKER, OTHER = "alice", "bob", "carol"
SLUG = "box"
NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)


@pytest.fixture
def reg(tmp_path, monkeypatch):
    r = ProjectRegistry(db_path=str(tmp_path / "waits.db"))
    r.register_filesystem(FileSystemEntity(slug=SLUG, display_name="Box", local_mount_point=str(tmp_path)))
    monkeypatch.setattr(ss, "_published", lambda *a, **k: False)
    monkeypatch.delenv(pw.WAIT_DAYS_ENV, raising=False)
    return r


def _wait(r, *, days_ago: float, asker: str = ASKER) -> str:
    """The row private_publish.record_waiting writes, dated `days_ago` before NOW."""
    wid = str(uuid.uuid4())
    r.write_activity(ActivityEntry(
        id=wid, ts=(NOW - timedelta(days=days_ago)).isoformat(), operation="catalog", intent="assessment",
        entity_type="filesystem", entity_slug=SLUG, entity_name="Box", status="pending",
        summary=(f"waits for {OWNER} to publish · file system '{SLUG}' is in {OWNER}'s creator-only investigation, "
                 f"and only {OWNER} can write its private survey report (this ran as {asker}); nothing was written"),
        detail=f"awaits-owner · {OWNER} · bulk · run-{wid[:8]}"))
    return wid


def _closes(r) -> dict[str, tuple[str, str]]:
    """{wait id: (how, status)} for every close row."""
    out = {}
    for row in r.list_activity(entity_type="filesystem", entity_slug=SLUG, operation="catalog", limit=100):
        parts = str(row.get("detail") or "").split(" · ")
        if parts[0] == pw.CLOSE_MARK:
            out[parts[1]] = (parts[2], row["status"])
    return out


def _who(user: str, role: str = "user") -> CallerIdentity:
    return CallerIdentity(user_id=user, egeria_token="t", auth_source="app-jwt", role=role)


# ── a wait is not a run ─────────────────────────────────────────────────────────────────────────────────────

def test_a_wait_is_not_in_flight_and_does_not_hold_the_button(reg):
    _wait(reg, days_ago=1)
    assert "pending" not in ss.LIVE_STATUSES
    c = ss.card(reg, "filesystem", SLUG, now=NOW, viewer_id=OTHER)
    assert c["in_flight"] is False and c["in_flight_words"] == ""
    assert c["button"]["enabled"], c["button"]


def test_the_clis_pending_database_survey_is_neither_running_nor_failed(reg):
    # Review of #1248: `survey database` writes "pending" while Egeria's survey works. Nothing settles that row, so it
    # is not counted as in flight (it would be forever); it is not a failure either.
    from resource_explorer.registry import DatabaseEntity

    reg.register_database(DatabaseEntity(slug="cli-db", display_name="CLI db", db_type="postgresql", host="localhost",
                                         port=5432, database_name="d"))
    reg.write_activity(ActivityEntry(id=None, ts="2026-12-14T10:00:00", operation="survey", intent="assessment",
                                     entity_type="database", entity_slug="cli-db", status="pending",
                                     summary="Database survey (egeria): 0 tables"))
    c = ss.card(reg, "db", "cli-db", now=NOW)
    assert c["in_flight"] is False and c["last_run_failed"] == ""


def test_the_owner_sees_a_needs_line_and_everyone_else_a_plain_wait(reg):
    wid = _wait(reg, days_ago=1)
    mine = ss.card(reg, "filesystem", SLUG, now=NOW, viewer_id=OWNER)
    assert [n["words"] for n in mine["needs_you"] if n.get("waits_for_you")] == [
        "publish: this waits for you to publish its private survey report"]
    assert mine["publish_waits"] == [] and mine["needs_attention"]
    theirs = ss.card(reg, "filesystem", SLUG, now=NOW, viewer_id=OTHER)
    assert not [n for n in theirs["needs_you"] if n.get("waits_for_you")]
    [w] = theirs["publish_waits"]
    assert w["id"] == wid and w["words"].startswith(f"waiting for {OWNER} to publish since 2026-12-13")
    assert w["withdraw"] is False, "only the person it ran as (or the owner, or an admin) withdraws it"
    assert ss.card(reg, "filesystem", SLUG, now=NOW, viewer_id=ASKER)["publish_waits"][0]["withdraw"] is True


# ── the three closes ────────────────────────────────────────────────────────────────────────────────────────

def test_the_awaited_publish_closes_it_with_a_row_that_names_it(reg):
    from resource_explorer.activity_logger import log_catalog

    wid = _wait(reg, days_ago=1)
    log_catalog(reg, entity_type="filesystem", entity_slug=SLUG, entity_name="Box", entity_location="",
                status="ok", summary=f"published by {OWNER}")
    assert pw.sweep(reg, "filesystem", SLUG, now=NOW + timedelta(days=1)) == []
    assert _closes(reg) == {wid: ("published", "ok")}
    assert reg.get_activity(wid)["status"] == "pending", "the wait row stays as written"


def test_the_person_it_ran_as_withdraws_it_and_nobody_else_can(reg):
    wid = _wait(reg, days_ago=1)
    with pytest.raises(pw.NotYours):
        pw.withdraw(reg, "filesystem", SLUG, wid, _who(OTHER))
    with pytest.raises(pw.NotYours):
        pw.withdraw(reg, "filesystem", SLUG, wid, None)
    assert _closes(reg) == {}
    pw.withdraw(reg, "filesystem", SLUG, wid, _who(ASKER))
    assert _closes(reg) == {wid: ("withdrawn", "cancelled")}
    with pytest.raises(LookupError):
        pw.withdraw(reg, "filesystem", SLUG, wid, _who(ASKER))          # closed: not open any more


@pytest.mark.parametrize("who,role", [(OWNER, "user"), ("ada", "admin")], ids=["owner", "admin"])
def test_the_owner_or_an_admin_may_withdraw_too(reg, who, role):
    wid = _wait(reg, days_ago=1)
    pw.withdraw(reg, "filesystem", SLUG, wid, _who(who, role))
    assert _closes(reg) == {wid: ("withdrawn", "cancelled")}


@pytest.mark.parametrize("setting", [None, "3", "12"])
def test_a_wait_expires_after_the_configured_days(reg, monkeypatch, setting):
    if setting is None:
        monkeypatch.delenv(pw.WAIT_DAYS_ENV, raising=False)
    else:
        monkeypatch.setenv(pw.WAIT_DAYS_ENV, setting)
    days = pw.wait_days()
    assert days == (pw.DEFAULT_WAIT_DAYS if setting is None else int(setting))
    old = _wait(reg, days_ago=days + 0.5)
    young = _wait(reg, days_ago=days - 0.5)
    still = pw.sweep(reg, "filesystem", SLUG, now=NOW)
    assert [w["id"] for w in still] == [young]
    assert _closes(reg) == {old: ("expired", "cancelled")}
    row = next(r for r in reg.list_activity(entity_slug=SLUG, operation="catalog", limit=50)
               if str(r.get("detail") or "").startswith(f"{pw.CLOSE_MARK} · {old}"))
    assert row["summary"].startswith("expired · not published")


def test_the_default_is_five_days_and_a_bad_setting_falls_back_to_it(monkeypatch):
    assert pw.DEFAULT_WAIT_DAYS == 5
    for bad in ("0", "-2", "soon"):
        monkeypatch.setenv(pw.WAIT_DAYS_ENV, bad)
        assert pw.wait_days() == 5


def test_old_waits_close_on_the_first_read_with_no_data_fix(reg):
    """The host's rows were two months old: the first card read after this ships closes them."""
    ids = [_wait(reg, days_ago=61) for _ in range(3)]
    c = ss.card(reg, "filesystem", SLUG, now=NOW, viewer_id=OTHER)
    assert c["publish_waits"] == [] and not c["in_flight"]
    assert _closes(reg) == {i: ("expired", "cancelled") for i in ids}
    ss.card(reg, "filesystem", SLUG, now=NOW, viewer_id=OTHER)
    assert len(_closes(reg)) == 3, "a close is written once"


# ── the withdraw route ──────────────────────────────────────────────────────────────────────────────────────

def test_the_withdraw_route_refuses_with_403_and_withdraws_for_the_asker(reg, monkeypatch):
    import asyncio

    from fastapi import HTTPException

    from resource_explorer.web.routes import start as routes

    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, *a, **k: setattr(self, "__dict__", reg.__dict__) or None)
    wid = _wait(reg, days_ago=1)
    monkeypatch.setattr("resource_explorer.a2a_auth.caller", lambda: _who(OTHER))
    with pytest.raises(HTTPException) as e:
        asyncio.run(routes.withdraw_publish_wait("filesystem", SLUG, wid))
    assert e.value.status_code == 403
    monkeypatch.setattr("resource_explorer.a2a_auth.caller", lambda: _who(ASKER))
    assert asyncio.run(routes.withdraw_publish_wait("filesystem", SLUG, wid))["withdrawn"] == wid
    with pytest.raises(HTTPException) as e:
        asyncio.run(routes.withdraw_publish_wait("filesystem", SLUG, wid))
    assert e.value.status_code == 404


# ── open data's facts ───────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("states_only", [False, True])
def test_open_data_facts_are_empty_with_words_not_a_500(states_only):
    from resource_explorer.web.routes.analyses import bulk_resource_facts

    out = bulk_resource_facts(slugs="rain,snow", analysis_ids="", states_only=states_only, entity_type="open_data")
    assert out["analysis_ids"] == [] and out["returned"] == 0 and out["requested"] == 2
    assert "open_data" in out["words"]
    assert (out["states"] if states_only else out["subjects"]) == {}


def test_a_close_that_cannot_be_written_says_so_on_the_card(reg, monkeypatch):
    _wait(reg, days_ago=30)

    def boom(*a, **k):
        raise RuntimeError("registry is read-only")

    monkeypatch.setattr(pw, "_close", boom)
    [w] = ss.card(reg, "filesystem", SLUG, now=NOW, viewer_id=OTHER)["publish_waits"]
    assert w["words"].endswith("it is due to close, but could not be closed just now")
    assert _closes(reg) == {}
