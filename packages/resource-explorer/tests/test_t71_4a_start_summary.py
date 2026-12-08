"""T71-4 slice a: the Start page's summary reads (`resource_explorer.start_summary`, `GET /api/start`).

What the brief asks the tests to show: card state decides the button; each "needs you" count links to where it is
done; "not counted yet", 0 and "not surveyed" read differently; and the list is scoped to the investigation's
working set when one is named (as the caller may see it), else to everything the viewer may see.
"""
from __future__ import annotations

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


def test_the_overview_button_uses_the_scouting_press_words_and_run():
    fs = ss.button("filesystem", surveyed=False, to_review=0, to_send=0, published=None, in_flight=False)
    assert fs["words"] == "Get a quick overview" and fs["run"] == "filesystem_scouting_survey"
    repo = ss.button("repo", surveyed=False, to_review=0, to_send=0, published=None, in_flight=False)
    assert repo["run"] == "repo_scouting_scan"
    db = ss.button("db", surveyed=False, to_review=0, to_send=0, published=None, in_flight=False)
    assert db["run"] is None and db["enabled"] is False and "workbench" in db["why"]


def test_a_run_in_flight_keeps_the_state_and_is_not_offered_twice(reg):
    reg.write_activity(ActivityEntry(id=None, ts="2026-12-07T23:00:00", operation="survey", intent="scouting",
                                     entity_type="filesystem",
                                     entity_slug="fresh", status="running", summary="Quick overview, step 1 of 2"))
    card = ss.card(reg, "filesystem", "fresh")
    assert card["in_flight"] is True and card["in_flight_words"] == "Quick overview, step 1 of 2"
    assert card["button"]["state"] == ss.OVERVIEW and card["button"]["enabled"] is False


# ── needs you: each count leads to where it is done ─────────────────────────────────────────────────────────────

def test_data_classes_to_review_link_to_curate_describe_and_publish(reg):
    _match_run(reg, matches=[_m("a.csv", "email", "Email"), _m("a.csv", "phone", "Phone"), _m("b.csv", "id", "Id")])
    _verdict(reg, "a.csv::email::Email", "reject")
    card = ss.card(reg, "filesystem", "walked")
    need = card["needs_you"][0]
    assert need["words"] == "2 data classes to review" and need["count"] == 2
    assert need["link"] == {"type": "filesystem", "resource": "walked", "stage": "curate", "tab": "curate_describe",
                            "section": "data-classes"}
    assert card["button"]["state"] == ss.REVIEW and card["button"]["link"]["resource"] == "walked"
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
    assert card_head["disposition"] is None and card_head["last_looked_at"]
    assert card_head["described"] is None
    card = ss.card(reg, "open_data", "od1", open_data_store=store)
    assert card["numbers"][0]["state"] in (ss.NOT_REPORTED, ss.COUNTED, ss.NONE_FOUND)
    assert "not published yet" in [n["words"] for n in card["needs_you"]]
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
    assert card["button"]["words"] == "Get a quick overview"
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


def test_the_database_overview_reason_points_at_the_workbench():
    b = ss.button("db", surveyed=False, to_review=0, to_send=0, published=None, in_flight=False)
    assert b["enabled"] is False and b["why"] == ss.NO_OVERVIEW_WORDS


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
