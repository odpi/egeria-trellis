"""T71-4 slice a: the Start page's summary reads (`resource_explorer.start_summary`, `GET /api/start`).

What the brief asks the tests to show: card state decides the button; each "needs you" count links to where it is
done; "not counted yet", 0 and "not surveyed" read differently; and the list is scoped to the investigation's
working set when one is named (as the caller may see it), else to everything the viewer may see.
"""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from resource_explorer import start_summary as ss
from resource_explorer.registry import (
    ActivityEntry,
    DatabaseEntity,
    FileSystemEntity,
    Project,
    ProjectRegistry,
)

MATCH = "file_data_class_match"


@pytest.fixture
def reg(tmp_path):
    r = ProjectRegistry(db_path=str(tmp_path / "start.db"))
    assert str(tmp_path) in str(getattr(r, "db_path", tmp_path))
    r.add(Project(slug="arepo", display_name="A repo", github_url="https://github.com/t/a"))
    r.add(Project(slug="gone", display_name="Gone", github_url="https://github.com/t/g"))
    r.set_disposition_for_entity("repo", "gone", "ignored")
    r.register_database(DatabaseEntity(slug="adb", display_name="A db", db_type="postgresql", host="localhost",
                                       port=5432, database_name="d"))
    r.register_filesystem(FileSystemEntity(slug="fresh", display_name="Fresh fs", local_mount_point="/tmp/x"))
    r.register_filesystem(FileSystemEntity(slug="walked", display_name="Walked fs", local_mount_point="/tmp/y",
                                           description="the sweep"))
    _walked(r, "walked", files=40, data_files=0)
    return r


def _walked(r, slug, *, files, data_files):
    """What a walk leaves on the file system's row (the survey writer's own UPDATE: counts and when)."""
    with r._conn() as conn:
        conn.execute("UPDATE file_systems SET file_count = ?, data_file_count = ?, last_surveyed_at = ? WHERE slug = ?",
                     (files, data_files, "2026-12-05T10:00:00", slug))


def _match_run(reg, slug="walked", matches=()):
    reg.record_step_run(slug, MATCH, "2026-12-06T09:00:00", entity_type="filesystem",
                        metrics={"ran_at": "2026-12-06T09:00:00", "matches": list(matches)})


def _m(file, col, cls, established=True):
    return {"file_path": file, "column": col, "matched_qualified_name": cls, "matched_display_name": cls,
            "matched_guid": f"g-{cls}", "verdict": "matched", "established": established}


def _verdict(reg, key, choice, slug="walked"):
    reg.append_resource_scope_event("filesystem", slug, locator=key, kind="fs_data_class", choice=choice,
                                    source="proposal", proposal_rule="2026-12-06T09:00:00", author="tester")


# ── numbers: absence is never a zero ──────────────────────────────────────────────────────────────────────────────

def test_the_absence_states_each_read_differently():
    words = {s: ss.number("x", state=s)["words"] for s in
             (ss.NOT_SURVEYED, ss.NOT_COUNTED_YET, ss.NOT_MATCHED, ss.COULD_NOT_READ, ss.NOT_REPORTED)}
    zero = ss.number("x", 0)
    assert zero["state"] == ss.NONE_FOUND and zero["words"] == "none found" and zero["value"] == 0
    assert len(set(words.values()) | {zero["words"]}) == 6
    assert ss.number("x", None)["state"] == ss.NOT_SURVEYED and ss.number("x", None)["value"] is None
    assert ss.number("x", 4847) == {"label": "x", "label_one": "x", "value": 4847, "state": ss.COUNTED, "words": "4,847"}
    assert "0" not in "".join(words.values())


def test_a_never_surveyed_file_system_says_not_surveyed_not_zero(reg):
    card = ss.card(reg, "filesystem", "fresh")
    assert [n["state"] for n in card["numbers"]] == [ss.NOT_SURVEYED] * 3
    assert card["status_words"] == "not surveyed yet"


def test_a_surveyed_file_system_with_no_data_files_says_none_found(reg):
    card = ss.card(reg, "filesystem", "walked")
    files, data, kinds = card["numbers"]
    assert (files["label"], files["words"]) == ("files", "40")
    assert (data["label"], data["state"]) == ("data files", ss.NONE_FOUND)
    assert (kinds["label"], kinds["state"]) == ("kinds of data found", ss.NOT_MATCHED)   # surveyed; the match never ran
    assert kinds["words"] == "data classes not matched yet"


def test_a_reader_that_fails_says_so_on_its_own_line(reg, monkeypatch):
    real = reg.query_step_runs

    def broken(*a, **kw):
        if kw.get("step_key") == MATCH:
            raise RuntimeError("boom")
        return real(*a, **kw)

    monkeypatch.setattr(reg, "query_step_runs", broken)
    card = ss.card(reg, "filesystem", "walked")
    assert card["numbers"][2]["state"] == ss.COULD_NOT_READ
    assert card["numbers"][0]["words"] == "40"           # the others still answer


# ── the button follows the card's state ───────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("kw, state", [
    ({"surveyed": False, "to_review": 0, "to_send": 0, "published": None}, ss.OVERVIEW),
    ({"surveyed": True, "to_review": 3, "to_send": 1, "published": False}, ss.REVIEW),
    ({"surveyed": True, "to_review": 0, "to_send": 2, "published": True}, ss.PUBLISH),
    ({"surveyed": True, "to_review": 0, "to_send": 0, "published": False}, ss.PUBLISH),
    ({"surveyed": True, "to_review": 0, "to_send": 0, "published": True}, ss.UP_TO_DATE),
])
def test_card_state_decides_the_button(kw, state):
    b = ss.button("filesystem", in_flight=False, **kw)
    assert b["state"] == state and b["words"] == ss.BUTTON_WORDS[state]
    assert b["enabled"] is (state != ss.UP_TO_DATE)


STALE = {"stale": True, "fix": "survey", "why": "surveyed 45 days ago, more than 30 days"}


@pytest.mark.parametrize("kind, kw", [
    ("filesystem", {"to_send": 0, "published": False}),              # the resource itself not published, taken on
    ("filesystem", {"to_send": 2, "published": True}),               # confirmed classes not sent
    ("db", {"to_send": 0, "published": False, "matched": False}),    # and never matched
    ("repo", {"to_send": 0, "published": False}),
])
def test_a_stale_resource_is_brought_up_to_date_before_it_is_published(kind, kw):
    """W2b H-5: a stale resource's press is its re-survey, never Publish of the stale results (nor Match from them)."""
    b = ss.button(kind, surveyed=True, to_review=0, in_flight=False, stale=STALE, **kw)
    assert b["state"] == ss.SURVEY_AGAIN and b["words"] == "Survey again"


def test_stale_open_data_re_imports_before_it_is_published():
    b = ss.button("open_data", surveyed=True, to_review=0, to_send=0, published=False, in_flight=False,
                  stale={**STALE, "fix": "import"})
    assert b["state"] == ss.REIMPORT


def test_a_review_waiting_still_comes_before_a_stale_re_survey():
    b = ss.button("filesystem", surveyed=True, to_review=3, to_send=0, published=False, in_flight=False, stale=STALE)
    assert b["state"] == ss.REVIEW


def test_the_overview_button_uses_the_scouting_press_words_and_run():
    fs = ss.button("filesystem", surveyed=False, to_review=0, to_send=0, published=None, in_flight=False)
    assert fs["words"] == "Get a quick overview" and fs["run"] == "filesystem_scouting_survey"
    repo = ss.button("repo", surveyed=False, to_review=0, to_send=0, published=None, in_flight=False)
    assert repo["run"] == "repo_scouting_scan"
    db = ss.button("db", surveyed=False, to_review=0, to_send=0, published=None, in_flight=False)
    assert db["run"] == "database_scouting_survey" and db["enabled"] is True


def test_a_run_in_flight_keeps_the_state_and_is_not_offered_twice(reg):
    reg.write_activity(ActivityEntry(id=None, ts="2026-12-07T23:00:00", operation="survey", intent="scouting",
                                     entity_type="filesystem",
                                     entity_slug="fresh", status="running", summary="Quick overview, step 1 of 2"))
    card = ss.card(reg, "filesystem", "fresh")
    assert card["in_flight"] is True and card["in_flight_words"] == "Quick overview, step 1 of 2"
    assert card["button"]["state"] == ss.OVERVIEW and card["button"]["enabled"] is False


# ── needs you: each count leads to where it is done ─────────────────────────────────────────────────────────────

def test_data_classes_to_review_link_to_curate_structure(reg):
    # T71-6 S6: the review, its confirm/reject and its Send are on Curate's Structure tab (T71-6 S1), so the line and
    # the Review button open that tab.
    _match_run(reg, matches=[_m("a.csv", "email", "Email"), _m("a.csv", "phone", "Phone"), _m("b.csv", "id", "Id")])
    _verdict(reg, "a.csv::email::Email", "reject")
    card = ss.card(reg, "filesystem", "walked")
    need = card["needs_you"][0]
    assert need["words"] == "2 data classes to review" and need["count"] == 2
    assert need["link"] == {"type": "filesystem", "resource": "walked", "stage": "curate", "tab": "curate_structure",
                            "section": "data-classes"}
    assert card["button"]["state"] == ss.REVIEW and card["button"]["link"]["resource"] == "walked"
    assert card["button"]["link"]["tab"] == "curate_structure"
    assert card["numbers"][2]["words"] == "3"            # kinds of data found: Email, Phone, Id


def test_confirmed_and_not_published_asks_for_publish(reg):
    _match_run(reg, matches=[_m("a.csv", "email", "Email")])
    _verdict(reg, "a.csv::email::Email", "confirm")
    card = ss.card(reg, "filesystem", "walked")
    words = [n["words"] for n in card["needs_you"]]
    assert "1 confirmed data class to publish" in words
    assert card["button"]["state"] == ss.PUBLISH
    reg.record_step_run("walked", "file_data_class_match_publish", "2026-12-06T10:00:00", entity_type="filesystem",
                        metrics={"annotations": [{"key": "a.csv::email::Email", "guid": "ann-1"}]})
    words = [n["words"] for n in ss.card(reg, "filesystem", "walked")["needs_you"]]
    assert "1 confirmed data class to publish" not in words


def test_description_missing_and_not_published_are_needs_with_links(reg):
    card = ss.card(reg, "filesystem", "fresh")
    assert [n["words"] for n in card["needs_you"]] == ["no description yet"]   # not surveyed: no "not published yet"
    assert card["needs_you"][0]["link"]["section"] == "description"
    walked = ss.card(reg, "filesystem", "walked")
    assert [n["words"] for n in walked["needs_you"]] == ["not published yet"]
    assert walked["needs_you"][0]["link"]["section"] == "publish"


def test_needs_you_is_at_most_three(reg):
    reg.register_filesystem(FileSystemEntity(slug="busy", display_name="Busy", local_mount_point="/tmp/z"))
    _walked(reg, "busy", files=2, data_files=1)
    _match_run(reg, "busy", [_m("a.csv", "email", "Email"), _m("a.csv", "x", "X")])
    _verdict(reg, "a.csv::x::X", "confirm", slug="busy")
    card = ss.card(reg, "filesystem", "busy")
    assert len(card["needs_you"]) == 3 and len(card["numbers"]) <= 3


def _cards(reg, **kw):
    got = ss.cards(reg, **kw)
    assert got["unread"] == []
    return got["cards"]


# ── the card list and its scope ──────────────────────────────────────────────────────────────────────────────────

def test_cards_list_every_kind_and_leave_out_hidden(reg):
    reg.set_working_set_hidden("filesystem", "fresh", True, user_id="u1")
    got = _cards(reg, user_id="u1")
    assert [(c["kind"], c["slug"]) for c in got] == [
        ("repo", "arepo"), ("repo", "gone"), ("db", "adb"), ("filesystem", "walked")]
    walked = got[-1]
    assert walked["workbench"] == {"type": "filesystem", "resource": "walked"}
    assert walked["owner"] is None and walked["owner_words"] == "no owner recorded"
    assert walked["last_looked_at"] == "2026-12-05T10:00:00" and walked["described"] is True
    assert [c["slug"] for c in _cards(reg, user_id="u2") if c["kind"] == "filesystem"] == ["fresh", "walked"]


def test_cards_in_an_investigation_are_its_working_set(reg):
    members = [{"entity_type": "filesystem", "entity_slug": "fresh"}, {"entity_type": "database", "entity_slug": "adb"}]
    assert [(c["kind"], c["slug"]) for c in _cards(reg, members=members)] == [("db", "adb"), ("filesystem", "fresh")]
    assert _cards(reg, members=[]) == []


def test_open_data_cards_carry_who_imported_them_and_no_description_question(reg):
    from resource_explorer.open_data.store import OpenDataStore

    store = OpenDataStore(reg)
    row = {"identifier": "od1", "identifier_kind": "dcat_identifier", "title": "Rainfall", "publisher": "x",
           "licence_id": "cc-by-4.0", "licence": {"attribution": True, "share_alike": False, "commercial": True},
           "modified": "2026-10-30", "formats": "not reported", "size": "not reported", "record": {}}
    store.add_dataset(slug="od1", row=row, portals=["p"], retrieved_at="2026-11-02T10:00:00+00:00",
                      imported_by="steward1", work_list_slug="wl", datacite=None)
    card_head = next(c for c in _cards(reg, open_data_store=store) if c["kind"] == "open_data")
    assert card_head["owner"] == "steward1" and card_head["owner_words"] == "imported by steward1"
    assert card_head["surveyed_at"] is None, "an import is not a survey"
    assert card_head["disposition"] == "undecided" and card_head["last_looked_at"]   # open data has dispositions now
    assert card_head["described"] is None
    card = ss.card(reg, "open_data", "od1", open_data_store=store)
    assert card["numbers"][0]["state"] in (ss.NOT_REPORTED, ss.COUNTED, ss.NONE_FOUND)
    assert "not published yet" in [n["words"] for n in card["needs_you"]]      # a plain line: undecided
    assert card["needs_attention"] is False and card["not_published"] is True
    assert card["needs_you"][-1]["link"] == {"type": "open_data", "resource": "od1", "stage": "curate",
                                             "section": "publish"}


# ── the routes ───────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def client(reg, monkeypatch):
    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None: setattr(self, "__dict__", reg.__dict__) or None)
    from resource_explorer.web.app import app

    return TestClient(app)


def test_the_list_and_one_card_over_http(client):
    body = client.get("/api/start").json()
    assert body["investigation"] is None and body["scope_words"] == "every resource you can see"
    assert {c["slug"] for c in body["cards"]} >= {"arepo", "adb", "fresh", "walked"}
    card = client.get("/api/start/filesystem/fresh").json()
    # Never checked and no root folder in Egeria: the one press attaches first, and says so (test_start_fs_first_overview).
    assert card["button"]["words"] == "Attach to Egeria, then get a quick overview" and card["button"]["attach_first"] is True
    assert client.get("/api/start/nonsense/x").status_code == 404
    assert client.get("/api/start/filesystem/nope").status_code == 404


@pytest.mark.usefixtures("mock_egeria_client_connections")
def test_an_investigation_the_caller_may_not_see_is_a_404(client, reg):
    from resource_explorer.a2a_auth import CallerIdentity, current_caller
    from resource_explorer.auth import create_access_token

    token = current_caller.set(CallerIdentity(user_id="owner1", egeria_token=None, auth_source="app-jwt"))
    try:
        inv = reg.create_investigation("Private one", visibility="creator-only")
    finally:
        current_caller.reset(token)
    bearer = {u: {"Authorization": "Bearer " + create_access_token(user_id=u, egeria_token="tok")}
              for u in ("owner1", "someone-else")}
    hidden = client.get(f"/api/start?investigation={inv['slug']}", headers=bearer["someone-else"])
    missing = client.get("/api/start?investigation=no-such-one", headers=bearer["someone-else"])
    assert hidden.status_code == missing.status_code == 404
    mine = client.get(f"/api/start?investigation={inv['slug']}", headers=bearer["owner1"])
    assert mine.status_code == 200 and mine.json()["scope_words"] == "this investigation's resources"


def test_a_kind_whose_list_fails_is_named_not_shown_as_none(reg, monkeypatch):
    def down(*a, **k):
        raise RuntimeError("down")

    monkeypatch.setattr(reg, "list_filesystems", down)
    got = ss.cards(reg)
    assert got["unread"] == ["filesystem"]
    assert {c["kind"] for c in got["cards"]} == {"repo", "db"}


# ── slice c: wording ─────────────────────────────────────────────────────────────────────────────────────────────

def test_a_count_of_one_has_a_singular_label():
    for label, one in (("files", "file"), ("data files", "data file"), ("kinds of data found", "kind of data found"),
                       ("tables", "table"), ("columns", "column"), ("files written here", "file written here"),
                       ("formats offered", "format offered")):
        assert ss.number(label, 1)["label_one"] == one


def test_a_surveyed_file_system_without_a_number_says_not_counted_yet(reg):
    _walked(reg, "walked", files=40, data_files=None)     # surveyed, but data files were not counted
    data = ss.card(reg, "filesystem", "walked")["numbers"][1]
    assert data["state"] == ss.NOT_COUNTED_YET and data["words"] == "not counted yet"


def test_the_survey_line_carries_its_times_for_the_page(reg):
    card = ss.card(reg, "filesystem", "walked")
    first = card["status"][0]
    assert first["words"] == "surveyed" and first["at"]
    assert card["status_words"].startswith("surveyed 20")      # the plain line keeps the date
    fresh = ss.card(reg, "filesystem", "fresh")
    assert fresh["status"] == [{"words": "not surveyed yet", "at": None}]


def test_a_database_gets_its_quick_overview_its_six_scouting_analyses():
    b = ss.button("db", surveyed=False, to_review=0, to_send=0, published=None, in_flight=False)
    assert b["enabled"] is True and b["run"] == "database_scouting_survey" and "why" not in b
    assert [s["analysis_id"] for s in b["steps"]] == ["db_server_profile", "schema_inventory", "row_count_snapshot",
                                                      "db_activity_signals", "credential_capability", "db_resilience"]
    assert all(s["kind"] == "analysis" and s["label"] for s in b["steps"])


def test_each_database_scouting_step_runs_on_the_workbench_route():
    from resource_explorer.surveyors.database.database_surveyor import database_analysis_has_runner

    for analysis_id, _label in ss.DATABASE_SCOUTING_STEPS:
        assert database_analysis_has_runner(analysis_id), analysis_id


def test_a_kind_with_no_quick_overview_still_says_why(monkeypatch):
    monkeypatch.setitem(ss.OVERVIEW_RUNS, "db", None)
    b = ss.button("db", surveyed=False, to_review=0, to_send=0, published=None, in_flight=False)
    assert b["enabled"] is False and b["why"] == ss.NO_OVERVIEW_WORDS and "workbench" in b["why"]


# ── slice d: what Start filters and orders on ───────────────────────────────────────────────────────────────────

def test_every_card_carries_its_disposition_and_an_ignored_one_is_listed(reg):
    """Start's disposition chips hide abandoned and ignored by default, so the list carries them."""
    reg.set_disposition_for_entity("database", "adb", "investigating")
    got = {(c["kind"], c["slug"]): c for c in _cards(reg)}
    assert got[("repo", "gone")]["disposition"] == "ignored"
    assert got[("repo", "arepo")]["disposition"] == "undecided"      # no row is undecided, as the sidebar says
    assert got[("db", "adb")]["disposition"] == "investigating"
    assert got[("filesystem", "walked")]["disposition"] == "undecided"
    assert ss.HIDDEN_BY_DEFAULT_DISPOSITIONS == ("abandoned", "ignored")


def test_a_disposition_read_that_fails_leaves_it_unknown_not_undecided(reg, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("down")

    monkeypatch.setattr(reg, "get_dispositions_for_entities", broken)
    got = _cards(reg)
    assert got and all(c["disposition"] is None for c in got if c["kind"] != "open_data")


def test_survey_time_is_the_survey_not_any_activity(reg):
    got = {(c["kind"], c["slug"]): c for c in _cards(reg)}
    assert got[("filesystem", "walked")]["surveyed_at"] == "2026-12-05T10:00:00"
    assert got[("filesystem", "fresh")]["surveyed_at"] is None          # never surveyed: None, never ""
    assert got[("repo", "arepo")]["surveyed_at"] is None


# ── walk 2 (2026-12-08): Needs you, Not published, stale, open data dispositions ────────────────────────────────────

def test_not_published_counts_toward_needs_you_only_for_a_resource_taken_on(reg):
    undecided = ss.card(reg, "filesystem", "walked")
    line = next(n for n in undecided["needs_you"] if n["words"] == "not published yet")
    assert line["counts"] is False and undecided["needs_attention"] is False      # a plain line on the card
    assert undecided["not_published"] is True                                        # the "Not published" chip's fact
    assert undecided["button"]["state"] != ss.PUBLISH
    for d in ss.TAKEN_ON_DISPOSITIONS:
        reg.set_disposition_for_entity("filesystem", "walked", d)
        taken = ss.card(reg, "filesystem", "walked")
        assert taken["needs_attention"] is True and taken["button"]["state"] == ss.PUBLISH, d
    for d in ("undecided", "recommended", "abandoned", "ignored"):
        reg.set_disposition_for_entity("filesystem", "walked", d)
        assert ss.card(reg, "filesystem", "walked")["needs_attention"] is False, d


def test_review_items_and_a_missing_description_count_whatever_the_disposition(reg):
    _match_run(reg, matches=[_m("a.csv", "email", "Email")])
    reg.set_disposition_for_entity("filesystem", "walked", "ignored")
    card = ss.card(reg, "filesystem", "walked")
    assert card["needs_attention"] is True and card["button"]["state"] == ss.REVIEW
    fresh = ss.card(reg, "filesystem", "fresh")                                      # undecided, no description
    assert fresh["needs_you"][0]["words"] == "no description yet" and fresh["needs_attention"] is True


def test_a_disposition_that_cannot_be_read_keeps_the_card_in_needs_you(reg, monkeypatch):
    """Unknown is not "not taken on": a failed read must not take a resource someone is investigating out of the
    default view, and the line says why it counts."""
    reg.set_disposition_for_entity("filesystem", "walked", "investigating")

    def broken(*a, **k):
        raise RuntimeError("down")

    monkeypatch.setattr(reg, "get_disposition_for_entity", broken)
    card = ss.card(reg, "filesystem", "walked")
    assert card["disposition"] is None and card["taken_on"] is None and card["needs_attention"] is True
    line = next(n for n in card["needs_you"] if n.get("not_published"))
    assert line["counts"] is True and line["words"] == "not published yet (disposition could not be read)"
    assert card["button"]["state"] == ss.PUBLISH


class Limits:
    def __init__(self, survey=30, imported=30):
        self.survey, self.imported = survey, imported

    def stale_days(self, fact, kind):
        return self.survey if fact == ss.SURVEY else self.imported


NOW = ss.parse_time("2026-12-08T12:00:00Z")


def test_stale_when_surveyed_before_the_data_was_imported():
    got = ss.staleness("open_data", surveyed_at="2026-12-01T00:00:00", imported_at="2026-12-05T00:00:00", now=NOW,
                       limits=Limits())
    assert got["stale"] and got["fix"] == ss.SURVEY and "before the data imported 2026-12-05" in got["why"]


def test_stale_when_imported_before_the_source_changed():
    got = ss.staleness("open_data", imported_at="2026-11-20T00:00:00+00:00", source_modified_at="2026-12-01",
                       now=NOW, limits=Limits())
    assert got["stale"] and got["fix"] == ss.IMPORT and "the source changed 2026-12-01" in got["why"]
    assert got["source_words"] == ""


def test_stale_past_the_limit_per_fact_and_not_before_it():
    old = ss.staleness("repo", surveyed_at="2026-10-01T00:00:00", now=NOW, limits=Limits(survey=30))
    assert old["stale"] and old["fix"] == ss.SURVEY and old["why"] == "surveyed 68 days ago" and old["limit_days"] == 30
    assert not ss.staleness("repo", surveyed_at="2026-10-01T00:00:00", now=NOW, limits=Limits(survey=90))["stale"]
    imp = ss.staleness("open_data", imported_at="2026-10-01T00:00:00", source_modified_at="2026-09-01", now=NOW,
                       limits=Limits(imported=30))
    assert imp["stale"] and imp["fix"] == ss.IMPORT


def test_no_source_date_is_said_never_guessed():
    for unknown in ("", None, "not_reported", "not reported", "junk"):
        got = ss.staleness("open_data", imported_at="2026-12-07T00:00:00", source_modified_at=unknown, now=NOW,
                           limits=Limits())
        assert got["stale"] is False and got["source_words"] == "the source gives no modified date", unknown


def test_never_surveyed_or_never_imported_is_not_stale():
    got = ss.staleness("filesystem", now=NOW, limits=Limits(survey=1))
    assert got == {"stale": False, "fix": None, "why": "", "source_words": ""}


def test_the_stale_limits_are_settings_with_environment_overrides(monkeypatch):
    from resource_explorer.config import StartSettings

    for name in ("START_STALE_DAYS_SURVEY_REPO", "START_STALE_DAYS_IMPORT_OPEN_DATA"):
        monkeypatch.delenv(name, raising=False)
    got = StartSettings(_env_file=None)
    assert [got.stale_days(ss.SURVEY, k) for k in ss.KINDS] == [30, 30, 30, 30]
    assert got.stale_days(ss.IMPORT, "open_data") == 30 and got.stale_days(ss.IMPORT, "repo") is None
    monkeypatch.setenv("START_STALE_DAYS_SURVEY_REPO", "7")
    monkeypatch.setenv("START_STALE_DAYS_IMPORT_OPEN_DATA", "14")
    got = StartSettings(_env_file=None)
    assert got.stale_days(ss.SURVEY, "repo") == 7 and got.stale_days(ss.IMPORT, "open_data") == 14


def test_a_stale_card_offers_its_fix_when_nothing_more_urgent_applies():
    stale_survey = {"stale": True, "fix": ss.SURVEY, "why": "w"}
    fs = ss.button("filesystem", surveyed=True, to_review=0, to_send=0, published=True, in_flight=False, stale=stale_survey)
    assert fs["state"] == ss.SURVEY_AGAIN and fs["words"] == "Survey again" and fs["run"] == "filesystem_scouting_survey"
    db = ss.button("db", surveyed=True, to_review=0, to_send=0, published=True, in_flight=False, stale=stale_survey)
    assert db["state"] == ss.SURVEY_AGAIN and db["enabled"] is True and db["run"] == "database_scouting_survey"
    review = ss.button("filesystem", surveyed=True, to_review=2, to_send=0, published=True, in_flight=False,
                       stale=stale_survey)
    assert review["state"] == ss.REVIEW                                                # more urgent wins
    stale_import = {"stale": True, "fix": ss.IMPORT, "why": "w"}
    od = ss.button("open_data", surveyed=True, to_review=0, to_send=0, published=False, in_flight=False,
                   taken_on=False, stale=stale_import)
    assert od["state"] == ss.REIMPORT and od["words"] == "Re-import" and od["run"] == ss.REIMPORT_RUN
    no_portal = ss.button("open_data", surveyed=True, to_review=0, to_send=0, published=True, in_flight=False,
                          stale=stale_import, can_reimport=False)
    assert no_portal["enabled"] is False and no_portal["why"] == ss.NO_REIMPORT_WORDS


def _dataset(reg, *, portals=("p",), retrieved="2026-11-02T10:00:00+00:00", modified="2026-10-30"):
    from resource_explorer.open_data.store import OpenDataStore

    store = OpenDataStore(reg)
    row = {"identifier": "od1", "identifier_kind": "dcat_identifier", "title": "Rainfall", "publisher": "x",
           "licence_id": "cc-by-4.0", "licence": {"attribution": True, "share_alike": False, "commercial": True},
           "modified": modified, "formats": "not reported", "size": "not reported", "record": {}}
    store.add_dataset(slug="od1", row=row, portals=list(portals), retrieved_at=retrieved, imported_by="steward1",
                      work_list_slug="wl", datacite=None)
    return store


def test_open_data_has_dispositions_and_both_dates_never_merged(reg):
    store = _dataset(reg)
    reg.set_disposition_for_entity("open_data", "od1", "tracking")
    head = next(c for c in _cards(reg, open_data_store=store) if c["kind"] == "open_data")
    assert head["disposition"] == "tracking" and head["disposition_state"] == ss.DISPOSITION_SET
    assert head["surveyed_at"] is None and head["imported_at"]                     # two facts, one missing
    assert head["source_modified_at"] == "2026-10-30"
    card = ss.card(reg, "open_data", "od1", open_data_store=store, now=NOW, limits=Limits())
    assert card["needs_attention"] is True                                          # tracking, not published
    assert [p["words"] for p in card["status"]] == ["imported", "not surveyed"]
    assert card["stale"]["stale"] is False                                          # imported today in the store


def test_a_stale_open_data_card_offers_re_import_and_a_portal_less_one_says_why(reg):
    store = _dataset(reg, modified="2099-01-01")                                    # the source changed since
    card = ss.card(reg, "open_data", "od1", open_data_store=store, now=NOW, limits=Limits())
    assert card["stale"]["fix"] == ss.IMPORT and card["button"]["state"] == ss.REIMPORT
    assert card["button"]["run"] == ss.REIMPORT_RUN and card["button"]["enabled"] is True
    with reg._conn() as conn:
        conn.execute("UPDATE open_data SET portals_json = '[]' WHERE slug = 'od1'")
    card = ss.card(reg, "open_data", "od1", open_data_store=store, now=NOW, limits=Limits())
    assert card["button"]["enabled"] is False and card["button"]["why"] == ss.NO_REIMPORT_WORDS


def test_the_import_time_is_the_import_or_the_last_re_import_never_a_refresh_look():
    d = {"imported_at": "2026-11-01T00:00:00+00:00", "retrieved_at": "2026-12-05T00:00:00+00:00"}
    assert ss.imported_at(d, "") == "2026-11-01T00:00:00+00:00"                # never re-imported: the look is no import
    assert ss.imported_at(d, "2026-12-01T00:00:00") == "2026-12-01T00:00:00"     # the last re-import
    assert ss.imported_at({"imported_at": "2026-12-03T00:00:00+00:00"}, "2026-12-01T00:00:00") == "2026-12-03T00:00:00+00:00"
    assert ss.imported_at(d, None) == "2026-11-01T00:00:00+00:00"              # read failed: the original import only
    assert ss.imported_at({}, "") == ""


def _reimport(reg, when):
    reg.record_step_annotations("open_data", "od1", ss.REIMPORT_STEP, run=f"run-{when}", measured_at=when,
                                annotations=[{"annotation_type": ss.REIMPORT_STEP, "scope": "dataset", "summary": "scouted",
                                              "additionalProperties": {"resultState": "measured"}}])


def test_a_refresh_look_finding_the_source_changed_makes_open_data_stale_until_re_imported(reg):
    store = _dataset(reg, retrieved="2026-12-07T10:00:00+00:00", modified="2026-12-06")
    with reg._conn() as conn:                    # imported before the source changed; a later look found the change
        conn.execute("UPDATE open_data SET imported_at = '2026-12-01T09:00:00+00:00' WHERE slug = 'od1'")
    card = ss.card(reg, "open_data", "od1", open_data_store=store, now=NOW, limits=Limits())
    assert card["imported_at"] == "2026-12-01T09:00:00+00:00"
    assert card["stale"]["stale"] is True and card["stale"]["fix"] == ss.IMPORT
    _reimport(reg, "2026-12-07T11:00:00")
    card = ss.card(reg, "open_data", "od1", open_data_store=store, now=NOW, limits=Limits())
    assert card["imported_at"] == "2026-12-07T11:00:00" and card["stale"]["stale"] is False
    head = next(c for c in _cards(reg, open_data_store=store) if c["kind"] == "open_data")
    assert head["imported_at"] == "2026-12-07T11:00:00"                         # the list reads it too, in one read


def test_a_failed_re_import_read_says_so_and_keeps_the_re_import_cue(reg, monkeypatch):
    """A failed read must not look like "up to date": the import time is said to be unreadable (not the last look's
    time), and Re-import stays offered where the source changed after the original import."""
    store = _dataset(reg, retrieved="2026-12-07T10:00:00+00:00", modified="2026-12-06")
    with reg._conn() as conn:
        conn.execute("UPDATE open_data SET imported_at = '2026-12-01T09:00:00+00:00' WHERE slug = 'od1'")

    def broken(*a, **k):
        raise RuntimeError("down")

    monkeypatch.setattr(reg, "latest_step_measured_at", broken)
    card = ss.card(reg, "open_data", "od1", open_data_store=store, now=NOW, limits=Limits())
    assert card["import_unread"] is True and card["imported_at"] is None
    assert card["status_words"].startswith(ss.IMPORT_UNREAD_WORDS)
    assert card["stale"]["stale"] is True and card["stale"]["fix"] == ss.IMPORT
    assert "the last re-import could not be read" in card["stale"]["why"]
    assert card["button"]["state"] == ss.REIMPORT
    head = next(c for c in _cards(reg, open_data_store=store) if c["kind"] == "open_data")
    assert head["import_unread"] is True and head["imported_at"] is None


def test_an_unread_re_import_is_never_called_stale_by_age_alone():
    old = ss.staleness("open_data", imported_at="2026-01-01T00:00:00Z", source_modified_at="2025-12-01", now=NOW,
                       limits=Limits(), import_unread=True)
    assert old["stale"] is False                     # the real import's age is not known
    known = ss.staleness("open_data", imported_at="2026-01-01T00:00:00Z", source_modified_at="2025-12-01", now=NOW,
                         limits=Limits())
    assert known["stale"] is True and known["fix"] == ss.IMPORT


def test_the_start_limits_are_not_in_explorer_yaml():
    """Project owner's decision, 2026-12-08: "Move start: to config.py". StartSettings' defaults are written in
    config.py, each set by its environment name; explorer.yaml has no start section to drift from them."""
    from pathlib import Path

    import yaml

    path = Path(ss.__file__).parent / "configdata" / "explorer.yaml"
    assert "start" not in (yaml.safe_load(path.read_text()) or {})


def test_a_failed_disposition_read_is_could_not_read_for_every_kind(reg, monkeypatch):
    store = _dataset(reg)

    def broken(*a, **k):
        raise RuntimeError("down")

    monkeypatch.setattr(reg, "get_dispositions_for_entities", broken)
    got = _cards(reg, open_data_store=store)
    assert got and all(c["disposition"] is None and c["disposition_state"] == ss.DISPOSITION_UNREAD for c in got)


def test_the_open_data_list_route_carries_each_disposition(reg, monkeypatch):
    from resource_explorer.web.routes import open_data as route

    store = _dataset(reg)
    monkeypatch.setattr(route, "_store", lambda: store)
    monkeypatch.setattr(route, "ProjectRegistry", lambda: reg)
    assert [r["disposition"] for r in route.list_datasets()] == ["undecided"]
    reg.set_disposition_for_entity("open_data", "od1", "using")
    assert [r["disposition"] for r in route.list_datasets()] == ["using"]

    def broken(*a, **k):
        raise RuntimeError("down")

    monkeypatch.setattr(reg, "get_dispositions_for_entities", broken)
    assert [r["disposition"] for r in route.list_datasets()] == ["could_not_read"]


def test_a_failed_last_run_stays_on_the_card_until_a_newer_run():
    rows = [{"status": "error", "summary": "x", "detail": json.dumps({"error": "the server refused the connection"}),
             "ts": "2026-12-08T10:00:00"}]

    class Reg:
        def list_activity(self, **_):
            return rows

    act = ss._activity(Reg(), "db", "aw")
    assert act["last_run_failed"] == "the server refused the connection" and act["in_flight"] is False
    rows.insert(0, {"status": "running", "summary": "Running 'schema_inventory'", "ts": "2026-12-08T11:00:00"})
    assert ss._activity(Reg(), "db", "aw")["last_run_failed"] == ""            # in flight: not said while it runs
    rows[0] = {"status": "ok", "summary": "done", "ts": "2026-12-08T11:05:00"}
    assert ss._activity(Reg(), "db", "aw")["last_run_failed"] == ""            # a newer run succeeded
    rows[0] = {"status": "failed", "summary": "the scan stopped", "detail": "not json", "ts": "2026-12-08T11:09:00"}
    assert ss._activity(Reg(), "db", "aw")["last_run_failed"] == "the scan stopped"


# ── read-back fixes (T71-4 Part 2) ────────────────────────────────────────────────────────────────────────────────

def test_a_failed_review_read_is_said_and_never_up_to_date(reg, monkeypatch):
    from resource_explorer import fs_review

    _match_run(reg, matches=[_m("/y/a.csv", "email", "Email")])

    def boom(*a, **k):
        raise RuntimeError("registry busy")

    monkeypatch.setattr(fs_review, "current_verdicts", boom)
    c = ss.card(reg, "filesystem", "walked")
    assert c["could_not_read"] == ["the data-class review"]
    assert c["needs_you"][0]["words"] == "the data-class review could not be read" and c["needs_you"][0]["could_not_read"]
    assert c["needs_attention"] is True and c["button"]["state"] != ss.UP_TO_DATE


def test_a_failed_publish_state_read_is_could_not_read_not_up_to_date(reg, monkeypatch):
    _match_run(reg, matches=[])

    def boom(*a, **k):
        raise RuntimeError("Egeria down")

    monkeypatch.setattr(ss, "_published", boom)
    c = ss.card(reg, "filesystem", "walked")
    assert "the publish state" in c["could_not_read"]
    assert c["button"]["state"] == ss.UNREAD and c["button"]["enabled"] is False
    assert c["button"]["why"] == ss.UNREAD_WORDS and "workbench" in c["button"]["why"]


def test_surveyed_but_never_matched_offers_the_match(reg, monkeypatch):
    monkeypatch.setattr(ss, "_published", lambda *a, **k: True)
    monkeypatch.setattr(reg, "list_filesystem_file_column_runs", lambda slug: ["p1"])   # profiled: Match alone (T71-8a)
    c = ss.card(reg, "filesystem", "walked")
    assert c["numbers"][2]["state"] == ss.NOT_MATCHED
    b = c["button"]
    assert b["state"] == ss.MATCH and b["words"] == "Match data classes" and b["enabled"] is True
    assert b["run"] == "filesystem_match" and b["steps"] == [{"kind": "press", "press": "match-classes",
                                                               "label": "Match data classes"}]
    db = ss.button("db", surveyed=True, to_review=0, to_send=0, published=True, in_flight=False, matched=False)
    assert db["run"] == "database_match" and db["steps"][0]["analysis_id"] == "data_class_match"
    assert ss.button("repo", surveyed=True, to_review=0, to_send=0, published=True, in_flight=False,
                     matched=False)["state"] == ss.UP_TO_DATE        # a kind with no match is not offered one


def test_a_repository_read_for_search_is_surveyed_on_its_line_too(reg):
    with reg._conn() as conn:
        conn.execute("UPDATE projects SET last_indexed_at = ? WHERE slug = ?", ("2026-12-04T10:00:00", "arepo"))
    c = ss.card(reg, "repo", "arepo")
    assert c["button"]["state"] != ss.OVERVIEW
    words = [p["words"] for p in c["status"]]
    assert "not surveyed yet" not in words and "made searchable" in words


def test_kinds_of_data_found_counts_proposed_classes_as_a_database_does(reg):
    _match_run(reg, matches=[_m("/y/a.csv", "email", "Email", established=False),
                             _m("/y/b.csv", "mail", "Email", established=False),
                             _m("/y/a.csv", "phone", "Phone")])
    c = ss.card(reg, "filesystem", "walked")
    assert c["numbers"][2]["value"] == 2            # two classes proposed, whether or not established


def test_a_count_no_survey_took_is_not_counted_yet_never_none_found(reg):
    reg.add_filesystem_survey("fresh", "2026-12-07T10:00:00", {"total_files": 12})          # files taken, data files not
    c = ss.card(reg, "filesystem", "fresh")
    assert c["numbers"][0]["value"] == 12
    assert c["numbers"][1]["state"] == ss.NOT_COUNTED_YET
    assert "as_of" not in c["numbers"][0]                                                       # taken by the newest survey
    reg.add_filesystem_survey("fresh", "2026-12-08T10:00:00", {})                             # a run that took neither
    c = ss.card(reg, "filesystem", "fresh")
    assert c["numbers"][0]["value"] == 12, "the last taken count stands"
    assert c["numbers"][0]["as_of"] == "2026-12-07T10:00:00", "and says which survey it came from"
    assert c["numbers"][1]["state"] == ss.NOT_COUNTED_YET


def test_a_failed_middle_step_of_a_database_overview_stays_on_the_card():
    """Review of #1205: the overview is one run per step; reading only the newest row lost a failed middle step once the last
    step succeeded."""
    def row(aid, status, why="", ts="2026-12-08T10:00:00"):
        d = {"analysis_id": aid, **({"error": why} if why else {})}
        return {"status": status, "summary": f"ran {aid}", "detail": json.dumps(d), "ts": ts}

    newest_first = [row("db_resilience", "ok"), row("credential_capability", "ok"), row("db_activity_signals", "ok"),
                     row("row_count_snapshot", "error", "permission denied for table orders"),
                     row("schema_inventory", "error", "timeout"), row("db_server_profile", "ok"),
                     row("db_resilience", "error", "an older overview's failure")]

    class Reg:
        def list_activity(self, **_):
            return newest_first

    got = ss._activity(Reg(), "db", "aw")["last_run_failed"]
    assert got == ("2 of 6 steps failed: Schema inventory: timeout; "
                   "Row counts: permission denied for table orders")
    assert "older overview" not in got                       # the newest overview only
    newest_first[3] = row("row_count_snapshot", "ok")
    newest_first[4] = row("schema_inventory", "ok")
    assert ss._activity(Reg(), "db", "aw")["last_run_failed"] == ""      # all six green: no failure


def test_a_newly_registered_file_system_has_no_counts_not_zero(reg):
    """Review of #1204: the file_systems counts defaulted to 0, which reads "none found"."""
    from resource_explorer.registry import FileSystemEntity

    reg.register_filesystem(FileSystemEntity(slug="brandnew", display_name="New", local_mount_point="/tmp/new"))
    got = reg.get_filesystem("brandnew")
    assert got.file_count is None and got.data_file_count is None


def test_the_database_scouting_steps_are_the_catalogs_scouting_analyses():
    """Review of #1205: the quick overview's steps are written in start_summary; they must be the database analyses
    the catalog files under Scouting, so neither drifts from the other."""
    from pathlib import Path

    import yaml

    cat = yaml.safe_load((Path(ss.__file__).parent / "configdata" / "analysis_catalog.yaml").read_text())
    scouting = {a["id"] for a in cat["database_analyses"] if a.get("intent") == "scouting"}
    assert {a for a, _ in ss.DATABASE_SCOUTING_STEPS} == scouting


def test_a_part_finished_overview_is_not_joined_to_an_older_ones_steps():
    """Review of #1209: the newest overview stopped after two steps; the older overview's later steps are not its own."""
    def row(aid, status, why=""):
        return {"status": status, "summary": aid, "ts": "2026-12-08T10:00:00",
                "detail": json.dumps({"analysis_id": aid, **({"error": why} if why else {})})}

    newest_first = [row("row_count_snapshot", "ok"), row("schema_inventory", "ok"),
                    row("db_resilience", "error", "an older overview's failure"), row("credential_capability", "ok")]

    class Reg:
        def list_activity(self, **_):
            return newest_first

    assert ss._activity(Reg(), "db", "aw")["last_run_failed"] == ""


# ── W2b H-6: a match older than the newest survey is not "none found", and not "Up to date" ───────────────────────────

def test_a_match_older_than_the_newest_survey_is_not_matched_since(reg):
    _match_run(reg)                                   # matched 2026-12-06, after the walk of 2026-12-05: none found
    assert ss.card(reg, "filesystem", "walked")["numbers"][2]["state"] == ss.NONE_FOUND
    _walked(reg, "walked", files=40, data_files=0)
    with reg._conn() as conn:                         # surveyed again after the match
        conn.execute("UPDATE file_systems SET last_surveyed_at = ? WHERE slug = ?", ("2026-12-07T10:00:00", "walked"))
    card = ss.card(reg, "filesystem", "walked")
    kinds = card["numbers"][2]
    assert kinds["state"] == ss.MATCH_OLDER and kinds["words"] == "not matched since the last survey" and kinds["value"] is None
    assert card["button"]["state"] != ss.UP_TO_DATE


def test_an_older_match_offers_match_rather_than_up_to_date():
    b = ss.button("filesystem", surveyed=True, to_review=0, to_send=0, published=True, in_flight=False, matched=False)
    assert b["state"] == ss.MATCH


@pytest.mark.parametrize("matched_at, surveyed_at, older", [
    ("2026-12-06T09:00:00", "2026-12-07T10:00:00", True),
    ("2026-12-08T09:00:00", "2026-12-07T10:00:00", False),
    ("2026-12-07T10:00:00", "2026-12-07T10:00:00.123456", False),   # the same second is not older
    ("", "2026-12-07T10:00:00", False), ("2026-12-06T09:00:00", "", False),
    # An Egeria survey time in Java's date form: the match of 12-06 is newer than the survey of 11-29, so not older.
    ("2026-12-06T09:00:00", "Sun Nov 29 15:25:54 GMT 2026", False),
    ("2026-11-28T09:00:00", "Sun Nov 29 15:25:54 GMT 2026", True),
    # A zone offset: 10:00+01:00 is 09:00Z, so a match at 09:30Z is newer than the survey, not older.
    ("2026-12-07T09:30:00+00:00", "2026-12-07T10:00:00+01:00", False),
    ("2026-12-07T08:30:00+00:00", "2026-12-07T10:00:00+01:00", True),
    ("2026-12-06T09:00:00", "not_reported", False),                  # a time that does not parse is not older
])
def test_match_predates_survey(matched_at, surveyed_at, older):
    assert ss.match_predates_survey(matched_at, surveyed_at) is older


# ── W2c H2 (project owner, 2026-12-21): out-of-date results need you only for a resource taken on ─────────────────
def _stale_card(reg, disposition):
    reg.set_disposition_for_entity("filesystem", "walked", disposition)
    return ss.card(reg, "filesystem", "walked", now=ss.parse_time("2028-01-01T00:00:00Z"), limits=Limits(survey=30))


def test_stale_needs_you_when_taken_on_and_its_press_is_survey_again(reg):
    for d in ss.TAKEN_ON_DISPOSITIONS:
        c = _stale_card(reg, d)
        assert c["stale"]["counts"] is True and c["needs_attention"] is True


def test_stale_on_an_undecided_resource_is_not_why_it_is_listed(reg, monkeypatch):
    c = _stale_card(reg, "undecided")
    assert c["stale"]["stale"] is True and c["stale"]["counts"] is False
    waiting = [n for n in c["needs_you"] if n["counts"]]
    if c["button"]["state"] != ss.REVIEW:
        assert c["needs_attention"] is bool(waiting)
        assert c["button"]["state"] == (ss.ATTEND if waiting else ss.SURVEY_AGAIN)
        if waiting:
            assert c["button"]["link"] == waiting[0]["link"] and "run" not in c["button"]


def test_a_stale_resource_with_nothing_else_waiting_is_out_of_needs_you_until_taken_on(reg, monkeypatch):
    real = ss.READERS["filesystem"]
    monkeypatch.setitem(ss.READERS, "filesystem", lambda r, s: {**real(r, s), "needs": [], "to_review": 0, "to_send": 0,
                                                                "description": "Said."})
    c = _stale_card(reg, "undecided")
    assert c["needs_attention"] is False and c["button"]["state"] == ss.SURVEY_AGAIN
    monkeypatch.setitem(ss.READERS, "filesystem", lambda r, s: {**real(r, s), "needs": [], "to_review": 0, "to_send": 0,
                                                                "description": ""})
    c = _stale_card(reg, "undecided")
    assert c["button"]["words"] == "Add a description" and c["button"]["state"] == ss.ATTEND
    # Classes waiting to be sent: old results are never what is published, so the press stays Survey again.
    monkeypatch.setitem(ss.READERS, "filesystem", lambda r, s: {**real(r, s), "needs": [], "to_review": 0, "to_send": 2,
                                                                "description": ""})
    assert _stale_card(reg, "undecided")["button"]["state"] == ss.SURVEY_AGAIN


# ── the group press on Home: what each would run, before anything starts ──────────────────────────────────────────

def _press(reg, kind, slug, refusal=lambda *_: "", **card):
    from resource_explorer import start_press

    got = {"in_flight": False, "button": {"state": ss.SURVEY_AGAIN, "enabled": True, "run": "r"}, **card}
    return start_press.press(reg, kind, slug, got, start_refusal=refusal)


def _finished(reg, kind, target, seconds):
    run = reg.enqueue_run(kind, target)
    with reg._conn() as conn:
        conn.execute("UPDATE runs SET state='succeeded', started_at='2026-12-01T10:00:00+00:00', finished_at=? WHERE id=?",
                     (f"2026-12-01T10:{seconds // 60:02d}:{seconds % 60:02d}+00:00", run))


def test_a_press_says_its_time_only_when_this_resource_was_timed(reg):
    _finished(reg, "scouting_scan", {"slug": "gone"}, 240)
    assert _press(reg, "repo", "arepo")["words"] == "how long it takes is not measured yet"
    _finished(reg, "scouting_scan", {"slug": "arepo"}, 120)
    got = _press(reg, "repo", "arepo")
    assert (got["may"], got["seconds"], got["words"]) == (True, 120.0, "about 2 minutes, as its last run here")


def test_a_databases_survey_and_match_are_timed_apart(reg):
    _finished(reg, "database_chain_run", {"slug": "adb", "chain": "scouting"}, 180)
    match = {"state": ss.MATCH, "enabled": True, "run": "database_match"}
    assert _press(reg, "db", "adb")["seconds"] == 180.0
    assert _press(reg, "db", "adb", button=match)["seconds"] is None


def test_a_press_the_person_may_not_start_says_why_for_every_kind(reg):
    asked = []

    def refuse(entity_type, slug):
        asked.append((entity_type, slug))
        return "you may not start an action on this resource"

    for kind, slug in (("repo", "arepo"), ("db", "adb"), ("filesystem", "walked")):
        got = _press(reg, kind, slug, refuse)
        assert got["may"] is False and got["why"] == "you may not start an action on this resource"
    assert asked == [("repo", "arepo"), ("database", "adb"), ("filesystem", "walked")]


def test_a_rights_check_that_fails_leaves_the_resource_out(reg):
    def broken(*_):
        raise RuntimeError("Egeria did not answer")

    got = _press(reg, "db", "adb", broken)
    assert got["may"] is False and "could not be checked" in got["why"]


def test_only_survey_again_and_match_can_be_pressed_for_a_group(reg):
    for state in (ss.PUBLISH, ss.REVIEW, ss.REIMPORT, ss.OVERVIEW, ss.UP_TO_DATE):
        assert _press(reg, "repo", "arepo", button={"state": state, "enabled": True, "run": "r"})["may"] is False, state
    assert _press(reg, "repo", "arepo", in_flight=True)["why"] == "A run is already going."


def test_a_press_that_takes_long_is_not_chosen_for_the_person(reg, monkeypatch):
    _finished(reg, "scouting_scan", {"slug": "arepo"}, 3000)
    assert _press(reg, "repo", "arepo")["ask"] is True
    monkeypatch.setattr("resource_explorer.start_press._cost", lambda *a: 1 / 0)
    got = _press(reg, "repo", "arepo")
    assert got["may"] is True and got["ask"] is True and got["words"] == "what it takes could not be read"


def test_a_file_systems_presses_say_their_cost(reg):
    survey = _press(reg, "filesystem", "walked")
    assert survey["may"] and survey["words"] and "could not be read" not in survey["words"]
    match = {"state": ss.MATCH, "enabled": True, "run": "filesystem_match"}
    assert "not measured yet" in _press(reg, "filesystem", "walked", button=match)["words"]
    first = {**match, "prerequisites": True, "words": "Profile, then match", "reads": "Reads 40 files."}
    got = _press(reg, "filesystem", "walked", button=first)
    assert got["prerequisites"] is True and got["words"] == "Profile, then match. Reads 40 files."


def test_the_press_over_http_is_the_cards_own(client):
    from resource_explorer.auth import create_access_token

    assert client.get("/api/start/filesystem/fresh/press").status_code == 401, "signed out: nothing can be started"
    headers = {"Authorization": "Bearer " + create_access_token(user_id="alice", egeria_token="t")}
    got = client.get("/api/start/filesystem/fresh/press", headers=headers).json()
    assert got["may"] is False and got["state"] == ss.OVERVIEW
    assert client.get("/api/start/filesystem/nope/press", headers=headers).status_code == 404


def test_nobody_signed_in_is_told_to_sign_in_in_plain_words(client, reg, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr("resource_explorer.workflows.curate.resource_access",
                        lambda *a, **k: SimpleNamespace(allowed=False, reason="sign in to curate (POST /api/auth/login)"))
    from resource_explorer.web.routes.start import _start_refusal

    assert _start_refusal("filesystem", "walked") == "Sign in to start a survey of it."


def _needs():
    """One of every waiting line, the ones a button answers last, so only the button's own order can put them first."""
    def line(words, **link):
        return {"count": None, "words": words, "counts": True, "link": ss._link("filesystem", "walked", **link)}
    return {"unread": {**line("the reach could not be read"), "could_not_read": True},
            "other": line("3 columns look like they need a new class", stage="analysis", tab="survey", section="patterned-columns"),
            "description": line("no description yet", section="description"),
            "unpublished": {**line("not published yet", section="publish"), "not_published": True},
            "review": line("2 data classes to review", tab=ss.DATA_CLASSES_TAB, section="data-classes"),
            "send": line("1 confirmed data class to publish", section="publish")}


@pytest.mark.parametrize("state,first", [
    (ss.REVIEW, "review"), (ss.PUBLISH, "send"), (ss.UNREAD, "unread"), (ss.ATTEND, "description"),
    (ss.OVERVIEW, None), (ss.SURVEY_AGAIN, None), (ss.REIMPORT, None), (ss.MATCH, None), (ss.UP_TO_DATE, None)])
def test_the_line_the_button_answers_is_first_for_every_button(state, first):
    needs = _needs()
    b = {"state": state}
    if state in (ss.REVIEW, ss.PUBLISH):
        b = ss.button("filesystem", surveyed=True, to_review=2 if state == ss.REVIEW else 0, to_send=1, published=False, in_flight=False)
        assert b["state"] == state
    elif state == ss.ATTEND:
        b["link"] = dict(needs["description"]["link"])
    got = ss._answered_first(b, list(needs.values()))
    assert sorted(n["words"] for n in got) == sorted(n["words"] for n in needs.values()), "no line is lost"
    assert [n["words"] for n in got if n.get("for_button")] == ([needs[first]["words"]] if first else [])
    if first:
        assert got[0]["words"] == needs[first]["words"]


def test_every_button_state_is_covered_and_publish_without_classes_says_not_published():
    assert set(ss.BUTTON_WORDS) | {ss.ATTEND} == {ss.REVIEW, ss.PUBLISH, ss.UNREAD, ss.ATTEND, ss.OVERVIEW, ss.SURVEY_AGAIN,
                                                 ss.REIMPORT, ss.MATCH, ss.UP_TO_DATE}
    needs = [n for k, n in _needs().items() if k != "send"]
    b = ss.button("filesystem", surveyed=True, to_review=0, to_send=0, published=False, in_flight=False)
    assert ss._answered_first(b, needs)[0]["words"] == "not published yet"


def test_the_cut_to_three_lines_never_drops_what_the_button_answers(reg, monkeypatch):
    real = ss.READERS["filesystem"]
    extra = [n for k, n in _needs().items() if k in ("other", "review")]
    extra = [{**extra[0], "words": f"other {i}"} for i in range(4)] + [extra[1]]
    monkeypatch.setitem(ss.READERS, "filesystem", lambda r, s: {**real(r, s), "needs": extra, "to_review": 2, "to_send": 0})
    c = ss.card(reg, "filesystem", "walked")
    assert c["button"]["state"] == ss.REVIEW and len(c["needs_you"]) == 3
    assert c["needs_you"][0]["words"] == "2 data classes to review"
