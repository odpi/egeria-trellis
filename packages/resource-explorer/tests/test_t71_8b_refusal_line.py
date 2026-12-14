"""T71-8b: a refusal on a Start card is one plain line and its next action; the server's text is behind "Why?".

SYNTHETIC data only. The owner's gate walk (2026-12-13) found a whole refusal on a card: "Attach root folder · by
<owner> · refused · Publish failed: not published · this file system ('<slug>') is in <owner>'s creator-only
investigation, and creator-only publishing for file systems is not built yet; nothing was written". Pinned here:
  * the line says what did not happen in plain words, and the whole text is kept for "Why?";
  * the next action that exists, taking it out of the investigation, is offered to that investigation's owner only;
  * nobody else is told whose investigation it is, or offered the action;
  * once it is out, the line says to publish again;
  * any other failure names its step and offers the workbench.
"""
from __future__ import annotations

import pytest

from resource_explorer import start_summary as ss
from resource_explorer.private_publish import PrivateKindNotSupported
from resource_explorer.registry import FileSystemEntity, ProjectRegistry

OWNER, OTHER = "alice", "bob"


@pytest.fixture
def reg(tmp_path, monkeypatch):
    from resource_explorer.a2a_auth import current_caller
    from tests.zone_fakes import signed_in

    r = ProjectRegistry(db_path=str(tmp_path / "s8b.db"))
    r.register_filesystem(FileSystemEntity(slug="localgit", display_name="localGit", local_mount_point="/tmp/lg"))
    reset = signed_in(OWNER)
    try:
        inv = r.create_investigation("Alice private", project_classification="PersonalProject")
        ws = r.get_or_create_working_set(inv["slug"])["slug"]
        r.add_working_set_member(ws, "filesystem", "localgit")
    finally:
        current_caller.reset(reset)
    assert r.private_owner_for_entity("filesystem", "localgit") == OWNER
    monkeypatch.setattr(ss, "_published", lambda *a, **k: False)
    r._s8b_inv = inv["slug"]
    return r


def _refused(r, why):
    from resource_explorer.activity_logger import log_survey

    log_survey(r, entity_type="filesystem", entity_slug="localgit", entity_name="localGit", entity_location="",
               intent="curate", status="error", summary=f"Attach root folder · by {OWNER} · refused · {why}")


def test_the_owner_sees_one_plain_line_the_next_action_and_the_whole_text_behind_why(reg):
    why = f"Publish failed: {PrivateKindNotSupported('filesystem', 'localgit', OWNER)}"
    _refused(reg, why)
    p = ss.card(reg, "filesystem", "localgit", viewer_id=OWNER)["last_run_problem"]
    assert p["line"] == "Not published · publishing from your private investigation isn't supported for file systems yet"
    assert "creator-only publishing for file systems is not built yet" in p["why"]
    a = p["action"]
    assert a["kind"] == "take_out" and a["words"] == "Take it out of the investigation"
    assert (a["investigation"], a["entity_type"], a["entity_slug"]) == (reg._s8b_inv, "filesystem", "localgit")
    assert "Alice private" in a["confirm"]


@pytest.mark.parametrize("viewer", [OTHER, "", f" {OTHER} "])
def test_anyone_else_gets_the_line_but_not_the_action_or_the_investigation(reg, viewer):
    _refused(reg, f"Publish failed: {PrivateKindNotSupported('filesystem', 'localgit', OWNER)}")
    p = ss.card(reg, "filesystem", "localgit", viewer_id=viewer)["last_run_problem"]
    assert p["line"] == "Not published · publishing from a private investigation isn't supported for file systems yet"
    assert p["action"]["kind"] == "open"
    assert "Alice private" not in str(p["action"]) and "Alice private" not in p["line"]


def test_once_it_is_taken_out_the_line_says_to_publish_again(reg):
    _refused(reg, f"Publish failed: {PrivateKindNotSupported('filesystem', 'localgit', OWNER)}")
    ws = reg.investigation_working_set_slug(reg._s8b_inv)
    reg.remove_working_set_member(ws, "filesystem", "localgit")
    p = ss.card(reg, "filesystem", "localgit", viewer_id=OWNER)["last_run_problem"]
    assert p["line"] == "Not published · it is no longer in a private investigation: publish it again"


def test_any_other_failure_names_its_step_and_opens_where_it_ran(reg):
    _refused(reg, "the mount cannot be reached")
    p = ss.card(reg, "filesystem", "localgit", viewer_id=OWNER)["last_run_problem"]
    assert p["line"] == "Attach root folder did not finish"
    assert p["action"] == {"kind": "open", "words": "Open where it ran to see what to do",
                           "link": {"type": "filesystem", "resource": "localgit", "stage": "scouting",
                                    "section": "survey-card"}}
    assert "the mount cannot be reached" in p["why"]


def test_no_failure_no_problem_line(reg):
    assert ss.card(reg, "filesystem", "localgit", viewer_id=OWNER)["last_run_problem"] is None


def test_the_card_route_passes_the_signed_in_viewer(reg, monkeypatch):
    from fastapi.testclient import TestClient

    from resource_explorer.auth import create_access_token
    from resource_explorer.web.app import app

    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **k: setattr(self, "__dict__", reg.__dict__) or None)
    seen = {}
    real = ss.card

    def spy(*a, **k):
        seen["viewer_id"] = k.get("viewer_id")
        return real(*a, **k)

    monkeypatch.setattr(ss, "card", spy)
    headers = {"Authorization": "Bearer " + create_access_token(user_id=OWNER, egeria_token="tok-test-caller")}
    assert TestClient(app).get("/api/start/filesystem/localgit", headers=headers).status_code == 200
    assert seen["viewer_id"] == OWNER


# ── review of #1242, folded in here: the failure never pushes a real need out of view, and opens where it ran ──────

def test_a_failure_counts_in_needs_you_but_takes_none_of_the_three_needs_lines(reg, monkeypatch):
    _refused(reg, "the mount cannot be reached")
    real = [{"count": n, "words": f"{n} things", "link": {"type": "filesystem", "resource": "localgit"}} for n in (1, 2, 3)]
    reader = ss.READERS["filesystem"]

    def with_needs(registry, slug):
        got = reader(registry, slug)
        return {**got, "needs": real} if got else got

    monkeypatch.setitem(ss.READERS, "filesystem", with_needs)
    c = ss.card(reg, "filesystem", "localgit", viewer_id=OWNER)
    assert [n["words"] for n in c["needs_you"]] == ["1 things", "2 things", "3 things"]
    assert c["needs_attention"] is True and c["last_run_problem"]["line"] == "Attach root folder did not finish"


@pytest.mark.parametrize(("intent", "stage"), [("analysis", "analysis"), ("discovery", "discovery"), ("curate", "scouting")])
def test_the_failures_link_opens_the_survey_card_on_the_stage_it_ran(reg, intent, stage):
    from resource_explorer.activity_logger import log_survey

    log_survey(reg, entity_type="filesystem", entity_slug="localgit", entity_name="localGit", entity_location="",
               intent=intent, status="error", summary="Profile data files · by alice · failed · broke")
    link = ss.card(reg, "filesystem", "localgit", viewer_id=OWNER)["last_run_problem"]["action"]["link"]
    assert link == {"type": "filesystem", "resource": "localgit", "stage": stage, "section": "survey-card"}
    assert link.get("tab") != "curate_describe"
