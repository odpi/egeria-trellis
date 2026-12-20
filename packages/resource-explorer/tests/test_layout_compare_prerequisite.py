"""Compare's input is an Egeria Folder Survey that ran after the layout was published (live check, 2026-12-20).

Egeria checks a layout only in a survey that ran after the folder was bound to it. On the live check, Compare was pressed
on a report from before the publish and said "No layout check", with no way on from there. Pinned here, by the
prerequisite rule (T71-8a): a press whose input is missing says which, and offers the steps that make it as ONE run:
  * the input is missing only where Egeria leads, the profile is published here, and Egeria's newest report is older;
  * the steps are Egeria's survey, the wait for its report, then Compare, each carrying the profile;
  * the wait ends when a newer report is stored, says so when the survey ends without one, and stops at its limit;
  * the card's compare read says the missing survey; the route refuses a profile that is not chosen before queueing.
Names are SYNTHETIC.
"""
from __future__ import annotations

import json

import pytest

from resource_explorer import step_prerequisites as sp

PUBLISHED_AT = "2026-12-20T03:23:53+00:00"


@pytest.fixture
def egeria_leads(monkeypatch):
    from resource_explorer import file_reach
    from resource_explorer import layout_publish as lp

    state = {"lead": file_reach.EGERIA, "records": {"cae-sweep": {"choice": lp.RECORD_PUBLISHED, "author": "p",
                                                                 "changed_at": PUBLISHED_AT}},
             "report": {"at": "2026-12-20T02:41:00.000+00:00", "report_guid": "r-old", "published": True}}

    class Fork:
        def __init__(self, s):
            self.state = s

    monkeypatch.setattr(file_reach, "fork_for", lambda registry, fs: Fork(state["lead"]))
    monkeypatch.setattr(lp, "last_records", lambda registry, slug: state["records"])
    monkeypatch.setattr("resource_explorer.folder_survey_view.newest_egeria_report",
                        lambda registry, slug: state["report"])
    return state


class Reg:
    def get_filesystem(self, slug):
        return object()


def test_compare_needs_a_survey_newer_than_the_publish_only_where_egeria_leads(egeria_leads):
    from resource_explorer import file_reach
    from resource_explorer import layout_publish as lp

    assert sp.missing(Reg(), "fs", "layout-compare", profile_id="cae-sweep") == ["egeria-survey"]
    egeria_leads["report"] = {"at": "2026-12-20T03:31:44.778+00:00", "report_guid": "r-new", "published": True}
    assert sp.missing(Reg(), "fs", "layout-compare", profile_id="cae-sweep") == []
    egeria_leads["report"] = None
    assert sp.missing(Reg(), "fs", "layout-compare", profile_id="cae-sweep") == ["egeria-survey"], "never surveyed"
    egeria_leads["records"] = {"cae-sweep": {"choice": lp.RECORD_WITHDRAWN, "changed_at": PUBLISHED_AT}}
    assert sp.missing(Reg(), "fs", "layout-compare", profile_id="cae-sweep") == [], "not published: Compare says so"
    egeria_leads["records"] = {"cae-sweep": {"choice": lp.RECORD_PUBLISHED, "changed_at": PUBLISHED_AT}}
    egeria_leads["lead"] = file_reach.RE_ONLY
    assert sp.missing(Reg(), "fs", "layout-compare", profile_id="cae-sweep") == [], "RE leads: not this input"


def test_the_steps_are_egerias_survey_the_wait_and_compare_each_with_the_profile(egeria_leads):
    steps = sp.chain_steps(Reg(), "fs", "layout-compare", profile_id="cae-sweep")
    assert [(s["kind"], s["press"]) for s in steps] == [("press", "survey"), ("await-egeria", ""),
                                                         ("press", "layout-compare")]
    assert {s["profile_id"] for s in steps} == {"cae-sweep"}
    assert sp.words(steps) == ("Run Egeria's folder survey, then Wait for Egeria's survey report, then Compare layout "
                               "with Egeria · 3 steps")
    egeria_leads["report"] = {"at": "2026-12-20T03:31:44+00:00", "report_guid": "r-new", "published": True}
    assert [s["press"] for s in sp.chain_steps(Reg(), "fs", "layout-compare", profile_id="cae-sweep")] == ["layout-compare"]


def test_the_wait_ends_when_a_newer_report_is_read_back(egeria_leads):
    from resource_explorer import filesystem_chain as fc

    calls = []

    def refresh():
        calls.append(1)
        egeria_leads["report"] = {"at": "2026-12-20T03:31:44+00:00", "report_guid": "r-new", "published": True}
        return False

    assert fc._await_egeria(Reg(), "fs", {"profile_id": "cae-sweep"}, refresh=refresh,
                            sleep=lambda s: None, clock=lambda: 0) == ""
    assert calls == [1]


def test_the_wait_says_when_the_survey_ended_without_a_newer_report(egeria_leads):
    from resource_explorer import filesystem_chain as fc

    words = fc._await_egeria(Reg(), "fs", {"profile_id": "cae-sweep"}, refresh=lambda: False,
                             sleep=lambda s: None, clock=lambda: 0)
    assert words.startswith("Egeria's folder survey ended without a report newer than the layout's publish")


def test_the_wait_stops_at_its_limit_and_says_the_survey_goes_on(egeria_leads):
    from resource_explorer import filesystem_chain as fc

    t = {"now": 0.0}
    slept = []

    def sleep(s):
        slept.append(s)
        t["now"] += s

    words = fc._await_egeria(Reg(), "fs", {"profile_id": "cae-sweep"}, refresh=lambda: True, sleep=sleep,
                             clock=lambda: t["now"])
    assert "had not finished after 30 minutes" in words and "press Compare when it has" in words
    assert slept and all(s == fc.AWAIT_EGERIA_POLL_SECONDS for s in slept)


# ── the routes ───────────────────────────────────────────────────────────────────────────────────────────────────

SLUG = "trial-fs"


@pytest.fixture
def api(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from resource_explorer import layout_profile_choice as lpc
    from resource_explorer.auth import create_access_token
    from resource_explorer.registry import FileSystemEntity, ProjectRegistry
    from resource_explorer.web.app import app
    from tests.zone_fakes import open_access

    registry = ProjectRegistry(db_path=str(tmp_path / "cmp.db"))
    registry.register_filesystem(FileSystemEntity(slug=SLUG, display_name="Trial", local_mount_point=str(tmp_path),
                                                  egeria_asset_guid="folder-guid-1"))
    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **k: setattr(self, "__dict__", registry.__dict__) or None)
    monkeypatch.setattr("resource_explorer.run_queue.consumes_kind_here", lambda kind: True)
    open_access(monkeypatch, caller_if_none="cmp-tester")
    lpc.save(registry, SLUG, ["cae-sweep"], author="cmp-tester")
    headers = {"Authorization": "Bearer " + create_access_token(user_id="cmp-tester", egeria_token="tok")}
    return registry, TestClient(app), headers


@pytest.mark.usefixtures("signed_in_caller")
def test_the_compare_read_says_the_missing_survey_and_the_press_queues_one_run(api, egeria_leads):
    registry, client, headers = api
    (row,) = client.get(f"/api/filesystems/{SLUG}/layout-compare").json()["profiles"]
    assert row["prerequisite"]["why"] == sp.SURVEY_BEFORE_PUBLISH_WORDS
    assert row["prerequisite"]["words"].endswith("· 3 steps")
    r = client.post(f"/api/filesystems/{SLUG}/with-prerequisites", headers=headers,
                    json={"press": "layout-compare", "profile_id": "fea-sweep"})
    assert r.status_code == 400 and registry.list_runs(kind="filesystem_press_run") == []
    out = client.post(f"/api/filesystems/{SLUG}/with-prerequisites", headers=headers,
                      json={"press": "layout-compare", "profile_id": "cae-sweep"}).json()
    assert out["status"] == "started"
    target = json.loads(registry.list_runs(kind="filesystem_press_run")[0]["target"])
    assert [s["id"] for s in target["steps"]] == ["egeria-survey", "await-egeria", "layout-compare"]
    assert target["stop_on_fail"] is True and {s["profile_id"] for s in target["steps"]} == {"cae-sweep"}


@pytest.mark.usefixtures("signed_in_caller")
def test_no_missing_survey_no_prerequisite_on_the_read(api, egeria_leads):
    _, client, _ = api
    egeria_leads["report"] = {"at": "2026-12-20T03:31:44+00:00", "report_guid": "r-new", "published": True}
    (row,) = client.get(f"/api/filesystems/{SLUG}/layout-compare").json()["profiles"]
    assert "prerequisite" not in row


@pytest.mark.usefixtures("signed_in_caller")
def test_a_prerequisite_that_cannot_be_read_is_said_on_the_row_never_taken_for_none(api, egeria_leads, monkeypatch):
    """CI's silent-success ratchet: the read's broad except must leave something a caller can see."""
    from resource_explorer.web.routes import filesystems as fsr

    def boom(*a, **k):
        raise RuntimeError("registry gone")

    monkeypatch.setattr(sp, "missing", boom)
    _, client, _ = api
    (row,) = client.get(f"/api/filesystems/{SLUG}/layout-compare").json()["profiles"]
    assert "prerequisite" not in row and row["prerequisite_unread"] == fsr.PREREQUISITE_UNREAD_WORDS
