"""One Publish per database and per file system: one press sends every part of the page, each once, and a part that does
not go never stops the others. The confirmed data-class matches run through the real sender and the real rows; only the
Egeria clients are stand-ins."""
from __future__ import annotations

import json

import pytest
from fastapi import HTTPException

from resource_explorer import catalogue_commit as cc
from resource_explorer import db_review, file_reach, fs_review, single_publish
from resource_explorer.web.routes import filesystems as routes
from tests import test_catalogue_commit as commit
from tests import test_dva_db_data_value_assignment as dva
from tests import test_files1_register_attach_root as attach
from tests.test_catalogue_commit import (  # noqa: F401
    _curation_access_reads,
    _zones,
    registry,
    world,
)
from tests.test_files1_register_attach_root import _zone_access_open, fs, reg  # noqa: F401
from tests.test_publish_sends_saved_items import as_me, egeria  # noqa: F401

ME = commit.ME
ARCHIVE_KEY = dva.EMAIL_KEY.replace("sales.", "archive.", 1)


# ── a database ──────────────────────────────────────────────────────────────────────────────────────────────────

class Database:
    """The catalogue stand-in, with the confirmed matches written by the real surveyor over the review's own fakes."""

    def __init__(self, world, monkeypatch, run_published=True):  # noqa: F811
        self.world, self.registry = world, world["registry"]
        self.fake = commit.FakeEgeria(commit.SOURCE)
        self.fake.survey_behaviour = "annotated"     # the survey finishes, unless a test says otherwise
        self.fake.zone_lockout = False                # not about zones: this identity may write in the configured one
        self.expert = dva.FakeExpert()
        self.designer = dva.FakeDesigner(self.expert)
        self.columns = {}
        monkeypatch.setattr(dva, "REPORT_QN", dva.REPORT_QN.replace("::shop::", "::db::"))
        self.surveyor = dva._surveyor(monkeypatch, self.expert, self.designer, columns=self.columns)

        def send(db, *, registry=None, evidence=None):
            db.egeria_asset_guid = db.egeria_asset_guid or self.fake.db_guid
            return self.surveyor.publish_confirmed_data_classes(db, registry, evidence=evidence)

        self.fake.publish_data_values = send
        self.registry.write_detail_rows("database_column_matches", "db", dva.BATCH, rows=dva.ROWS)
        if run_published:
            dva._run_published(self.registry, "db", dva.BATCH)
        commit.choose(world, "sales", "catalogue")

    def verdict(self, key, word):
        db_review.save_verdict(self.registry, "db", key=key, verdict=word, author=ME)

    def press(self, **kw):
        out = cc.start_commit(self.registry, "db", ME, gateway=self.fake, **kw)
        return out["preview"], cc.execute_commit(self.registry, out["curation"]["id"], gateway=self.fake)

    def egeria_says(self, key):
        return next(i["egeria"] for i in db_review.build_review(self.registry, "db")["items"] if i["key"] == key)


@pytest.fixture
def database(world, monkeypatch, egeria, as_me):  # noqa: F811
    return Database(world, monkeypatch)


def test_a_confirmed_match_in_a_schema_nobody_chose_says_to_choose_it(database):
    db = database
    db.registry.write_detail_rows("database_column_matches", "db", dva.BATCH,
                                  rows=[{**r, "schema_name": "archive"} for r in dva.ROWS])
    db.verdict(ARCHIVE_KEY, "confirm")
    words = "goes once the schema archive is in Egeria · choose it on Contents, then Publish"
    assert db.egeria_says(ARCHIVE_KEY) == words, "before the first Publish too"
    _, rec = db.press()
    assert commit.step(rec, "data_values")["detail"] == f"1 {words}"
    assert db.egeria_says(ARCHIVE_KEY) == words
    commit.choose(db.world, "archive", "catalogue")
    assert db.egeria_says(ARCHIVE_KEY) == db_review.WAITING_WORDS, "chosen: now the next Publish does send it"


def test_the_words_name_every_schema_once():
    rows = [{"state": db_review.NOT_SENT, "waiting": True, "choose_schema": s} for s in ("b", "a", "b")]
    rows.append({"state": db_review.NOT_SENT, "waiting": True})
    assert db_review.step_outcome({"results": rows}) == ("skipped", (
        f"1 {db_review.WAITING_WORDS} · 3 go once the schemas a, b are in Egeria · choose them on Contents, then Publish"))


def test_a_confirmed_match_waits_for_its_column_then_goes_once_and_is_withdrawn_when_rejected(database):
    db = database
    db.verdict(dva.EMAIL_KEY, "confirm")
    preview, rec = db.press()
    assert next(ln for ln in preview["manifest"]["lines"] if ln["id"] == "data_values")["count"] == 1
    s = commit.step(rec, "data_values")
    assert (s["state"], s["detail"]) == ("skipped", f"1 {db_review.WAITING_WORDS}")
    assert rec["state"] == "done" and db.designer.links == []
    assert db.egeria_says(dva.EMAIL_KEY) == db_review.WAITING_WORDS

    db.columns.update(dva.COLUMN_GUIDS)
    _, rec = db.press()
    s = commit.step(rec, "data_values")
    assert (s["state"], s["detail"]) == ("done", "1 confirmed data-class match in Egeria")
    assert len(db.designer.links) == 1 and db_review.waiting(db.registry, "db") == 0

    preview, _ = db.press()
    assert len(db.designer.links) == 1, "a repeat press writes nothing new"
    assert not [ln for ln in preview["manifest"]["lines"] if ln["id"] == "data_values"]

    db.verdict(dva.EMAIL_KEY, "reject")
    assert db_review.waiting(db.registry, "db") == 1
    _, rec = db.press()
    assert commit.step(rec, "data_values")["detail"] == "1 withdrawn"
    assert db.egeria_says(dva.EMAIL_KEY) == "deprecated in Egeria"


@pytest.mark.parametrize("trouble", ["report not found", "report look-up fails", "column look-up fails", "column gone",
                                     "class look-up fails", "write fails"])
def test_a_match_in_egeria_can_still_be_withdrawn_after_a_publish_that_could_not_send_it(database, monkeypatch, trouble):
    from resource_explorer.surveyors.database import data_value_assignment
    from resource_explorer.surveyors.database.egeria_database_surveyor import EgeriaDatabaseSurveyorError

    db = database
    db.columns.update(dva.COLUMN_GUIDS)
    db.verdict(dva.EMAIL_KEY, "confirm")
    db.press()
    assert db.egeria_says(dva.EMAIL_KEY) == "assigned in Egeria (validated)"
    find = db.surveyor._find_element_guid

    def troubled(qn):
        report = qn.startswith("SurveyReport::")
        if (report and trouble == "report not found") or (not report and trouble == "column gone"):
            return ""
        if (report and trouble == "report look-up fails") or (not report and trouble == "column look-up fails"):
            raise EgeriaDatabaseSurveyorError("timed out")
        return find(qn)

    def fails(exc):
        return lambda *a, **k: (_ for _ in ()).throw(exc("timed out"))
    with monkeypatch.context() as m:
        m.setattr(db.surveyor, "_find_element_guid", troubled)
        if trouble == "class look-up fails":
            m.setattr(data_value_assignment, "class_state", fails(data_value_assignment.CouldNotCheck))
        if trouble == "write fails":
            m.setattr(data_value_assignment, "assign", fails(data_value_assignment.AssignmentFailed))
        for _ in range(2):
            _, rec = db.press()
        assert commit.step(rec, "data_values")["state"] != "done", "this Publish still says what it could not send"
    kept = trouble not in ("column gone", "write fails")
    assert (db.egeria_says(dva.EMAIL_KEY) == "assigned in Egeria (validated)") is kept
    db.verdict(dva.EMAIL_KEY, "reject")
    assert db_review.waiting(db.registry, "db") == 1 and db_review.has_work(db.registry, "db")
    assert db.egeria_says(dva.EMAIL_KEY) == "withdrawn in Egeria on the next Publish"
    _, rec = db.press()
    assert commit.step(rec, "data_values")["detail"] == "1 withdrawn"
    assert [r["props"]["assignmentStatus"] for r in db.expert.rels.values()] == ["DEPRECATED"]


def test_a_failed_withdrawal_is_not_forgotten_when_the_match_is_confirmed_again_and_cannot_be_sent(database, monkeypatch):
    db = database
    db.columns.update(dva.COLUMN_GUIDS)
    db.verdict(dva.EMAIL_KEY, "confirm")
    db.press()
    db.verdict(dva.EMAIL_KEY, "reject")
    db.expert.update_mode = "ignore"
    db.press()
    assert db.egeria_says(dva.EMAIL_KEY).startswith("deprecate failed:")
    db.expert.update_mode = "merge"
    db.verdict(dva.EMAIL_KEY, "confirm")
    find = db.surveyor._find_element_guid
    with monkeypatch.context() as m:
        m.setattr(db.surveyor, "_find_element_guid", lambda qn: "" if qn.startswith("SurveyReport::") else find(qn))
        db.press()
    db.verdict(dva.EMAIL_KEY, "reject")
    _, rec = db.press()
    assert commit.step(rec, "data_values")["detail"] == "1 withdrawn"


def test_matches_found_before_the_database_was_in_egeria_say_so_before_and_after_the_press(world, monkeypatch, egeria, as_me):  # noqa: F811
    db = Database(world, monkeypatch, run_published=False)
    db.columns.update(dva.COLUMN_GUIDS)
    db.verdict(dva.EMAIL_KEY, "confirm")
    find = db.surveyor._find_element_guid
    monkeypatch.setattr(db.surveyor, "_find_element_guid", lambda qn: "" if qn == dva.REPORT_QN else find(qn))
    # Before: not promised, not counted, and what to do is said.
    assert db_review.waiting(db.registry, "db") == 0
    again = db_review.build_review(db.registry, "db")["match_again"]
    assert again["count"] == 1 and db_review.MATCH_AGAIN in again["words"]
    assert db.egeria_says(dva.EMAIL_KEY) == again["words"]
    goes = single_publish.goes_out(db.registry, "database", "db", ME)
    assert goes["data_values"]["count"] == 0 and goes["match_again"] == again
    # After: the result says the same, and nothing was written.
    _, rec = db.press()
    s = commit.step(rec, "data_values")
    assert s["state"] == single_publish.PARTLY_SENT and db_review.MATCH_AGAIN in s["detail"] and db.designer.links == []
    # The match is run again, now that the database is in Egeria: the choice is kept, the old reason is gone, and it goes.
    later = "2026-12-20T09:00:00"
    db.registry.write_detail_rows("database_column_matches", "db", later, rows=dva.ROWS)
    dva._run_published(db.registry, "db", later)
    monkeypatch.setattr(db.surveyor, "_find_element_guid", lambda qn: "report-2" if qn.startswith("SurveyReport::") else find(qn))
    assert db.egeria_says(dva.EMAIL_KEY) == "goes with the next Publish"
    assert db_review.waiting(db.registry, "db") == 1 and db_review.match_again(db.registry, "db") is None
    _, rec = db.press()
    assert commit.step(rec, "data_values")["state"] == "done" and len(db.designer.links) == 1


REPORT = "SurveyReport::PostgreSQL::db::this-publish"


@pytest.fixture
def before_first(world, monkeypatch, egeria, as_me):  # noqa: F811
    """Matches found and confirmed before the database was in Egeria: their own run has no report there. Resource Explorer
    has a survey of its own, whose report each Publish sends with the stored matches in it."""
    from resource_explorer.surveyors.database import egeria_database_surveyor as eds
    from resource_explorer.surveyors.database.column_profile_step import verdict_annotations_from_rows

    db = Database(world, monkeypatch, run_published=False)
    commit._measured(world)
    find = db.surveyor._find_element_guid
    monkeypatch.setattr(db.surveyor, "_find_element_guid", lambda qn: "" if qn.startswith("SurveyReport::") else find(qn))
    db.lost, db.inventory, db.read, db.after_report = set(), None, True, lambda: None
    real = db.fake.publish_local_report

    def report(*a, **k):
        res = real(*a, **k)
        rows = db.registry.query_detail_rows("database_column_matches", "db")
        built = verdict_annotations_from_rows(rows, batch_surveyed_at=rows[0]["surveyed_at"], inventory=db.inventory)
        held = {i: f"ann-{i}" for i, path in enumerate(built["column_paths"]) if path not in db.lost}
        res["match_evidence"] = eds._match_evidence(built, 0, {"report_guid": "r", "read_back_guids": held if db.read else None}, REPORT)
        db.after_report()
        return res

    monkeypatch.setattr(db.fake, "publish_local_report", report)
    db.verdict(dva.EMAIL_KEY, "confirm")
    return db


def sources(db):
    return [str(link) for link in db.designer.links]


def test_matches_confirmed_before_the_first_publish_go_with_it_and_name_its_report(before_first):
    db = before_first
    db.columns.update(dva.COLUMN_GUIDS)
    assert db_review.match_again(db.registry, "db") is None and db.egeria_says(dva.EMAIL_KEY) == "goes with the next Publish"
    _, rec = db.press()
    assert commit.step(rec, "data_values")["state"] == "done", commit.step(rec, "data_values")
    assert len(sources(db)) == 1 and REPORT in sources(db)[0]
    db.press()
    assert len(sources(db)) == 1, "a second press writes nothing new"


def test_columns_that_come_late_go_with_the_next_publish_though_egerias_survey_is_not_repeated(before_first):
    db = before_first
    _, rec = db.press()
    assert commit.step(rec, "data_values")["detail"] == f"1 {db_review.WAITING_WORDS}" and sources(db) == []
    db.columns.update(dva.COLUMN_GUIDS)
    _, rec = db.press(refresh_now=True)
    assert commit.step(rec, "survey")["state"] == "skipped" and surveys(db) == 1
    assert commit.step(rec, "refresh")["detail"] != commit.step(rec, "survey")["detail"]
    assert len(db.fake.ops("publish_local_report")) == 2, "RE's own report is sent and read again"
    assert commit.step(rec, "data_values")["state"] == "done" and REPORT in sources(db)[0]


@pytest.mark.parametrize("case,words", [
    ("lost", "did not reach Egeria in this Publish's survey report"),
    ("dropped", "its column is not in the survey that was sent"),
    ("unread", "couldn't check whether this Publish's survey report holds it")])
def test_a_match_the_report_was_not_read_back_holding_is_not_sent(before_first, case, words):
    db = before_first
    db.columns.update(dva.COLUMN_GUIDS)
    path = dva.EMAIL_KEY.split(db_review.SEP)[0]
    if case == "lost":
        db.lost = {path}
    elif case == "dropped":
        db.inventory = {"sales.customers.phone"}
    else:
        db.read = False
    _, rec = db.press()
    s = commit.step(rec, "data_values")
    assert s["state"] == single_publish.PARTLY_SENT and words in s["detail"] and sources(db) == []


def test_a_report_that_fails_is_never_named(before_first, monkeypatch):
    db = before_first
    db.columns.update(dva.COLUMN_GUIDS)
    monkeypatch.setattr(db.fake, "publish_local_report", lambda *a, **k: (_ for _ in ()).throw(commit.gw.GatewayError("500 down")))
    _, rec = db.press()
    s = commit.step(rec, "data_values")
    assert "survey report did not arrive" in s["detail"] and "500 down" in s["detail"] and sources(db) == []


def test_a_match_run_that_ends_during_the_publish_waits_for_the_next_one(before_first):
    db = before_first
    db.columns.update(dva.COLUMN_GUIDS)
    db.after_report = lambda: db.registry.write_detail_rows("database_column_matches", "db", "2026-12-20T09:00:00", rows=dva.ROWS)
    _, rec = db.press()
    assert commit.step(rec, "data_values")["detail"] == f"1 {db_review.NEWER_RUN_WORDS}" and sources(db) == []
    assert db.egeria_says(dva.EMAIL_KEY) == db_review.NEWER_RUN_WORDS
    db.after_report = lambda: None
    _, rec = db.press()
    assert commit.step(rec, "data_values")["state"] == "done" and len(sources(db)) == 1


@pytest.mark.parametrize("trouble", ["newer run", "not read back", "report failed"])
def test_a_match_in_egeria_stays_known_when_a_later_publish_cannot_send_it_again(before_first, monkeypatch, trouble):
    db = before_first
    db.columns.update(dva.COLUMN_GUIDS)
    db.press()
    with monkeypatch.context() as m:
        if trouble == "newer run":
            db.after_report = lambda: db.registry.write_detail_rows("database_column_matches", "db", "2026-12-20T09:00:00", rows=dva.ROWS)
        elif trouble == "not read back":
            db.read = False
        else:
            m.setattr(db.fake, "publish_local_report", lambda *a, **k: (_ for _ in ()).throw(commit.gw.GatewayError("500 down")))
        db.press()
    db.after_report, db.read = lambda: None, True
    assert db.egeria_says(dva.EMAIL_KEY) == "assigned in Egeria (validated)"
    db.verdict(dva.EMAIL_KEY, "reject")
    _, rec = db.press()
    assert commit.step(rec, "data_values")["detail"] == "1 withdrawn"


def test_the_match_runs_own_report_stays_the_source_when_egeria_has_it(before_first, monkeypatch):
    db = before_first
    find = db.surveyor._find_element_guid
    monkeypatch.setattr(db.surveyor, "_find_element_guid", lambda qn: "own" if qn == dva.REPORT_QN else find(qn))
    db.columns.update(dva.COLUMN_GUIDS)
    db.press()
    assert dva.REPORT_QN in sources(db)[0] and REPORT not in sources(db)[0]


def test_when_the_match_runs_own_report_cannot_be_looked_up_nothing_is_sent(before_first, monkeypatch):
    from resource_explorer.surveyors.database.egeria_database_surveyor import EgeriaDatabaseSurveyorError

    db = before_first
    db.columns.update(dva.COLUMN_GUIDS)
    find = db.surveyor._find_element_guid

    def broken(qn):
        if qn == dva.REPORT_QN:
            raise EgeriaDatabaseSurveyorError("timed out")
        return find(qn)
    monkeypatch.setattr(db.surveyor, "_find_element_guid", broken)
    _, rec = db.press()
    assert "couldn't check the match run's SurveyReport" in commit.step(rec, "data_values")["detail"] and sources(db) == []


def test_a_match_that_cannot_go_is_named_and_the_rest_of_the_publish_still_goes(database):
    db = database
    db.columns.update(dva.COLUMN_GUIDS)
    db.verdict(dva.EMAIL_KEY, "confirm")
    db.verdict(dva.DRAFT_KEY, "confirm")
    _, rec = db.press()
    s = commit.step(rec, "data_values")
    assert s["state"] == single_publish.PARTLY_SENT
    assert "1 not published: the class is a DRAFT" in s["detail"] and "1 confirmed data-class match in Egeria" in s["detail"]
    db.fake.publish_data_values = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("500 down"))
    _, rec = db.press()
    assert "500 down" in commit.step(rec, "data_values")["detail"]
    assert rec["state"] == "done" and commit.step(rec, "zone_membership")["state"] == "done"


def test_with_no_match_confirmed_egeria_is_not_asked(database):
    database.fake.publish_data_values = lambda *a, **k: pytest.fail("nothing to publish")
    _, rec = database.press()
    assert commit.step(rec, "data_values")["state"] == "skipped"


def surveys(db):
    return len(db.fake.ops("initiate_survey"))


def test_a_repeat_publish_leaves_out_a_survey_that_finished_unless_asked(database):
    db = database
    preview, _ = db.press()
    assert surveys(db) == 1 and preview["survey"]["finished_at"] == ""
    _, rec = db.press()
    s = commit.step(rec, "survey")
    assert surveys(db) == 1 and s["state"] == "skipped" and "has finished: not run again" in s["detail"]
    preview, rec = db.press(survey_again=True)
    assert preview["survey"]["finished_at"] and surveys(db) == 2 and commit.step(rec, "survey")["state"] != "skipped"


@pytest.mark.parametrize("ended", ["failed", "pending", "partial", "empty", "unread"])
def test_a_survey_not_known_to_have_finished_is_run_again(database, monkeypatch, ended):
    db = database
    if ended == "unread":
        monkeypatch.setattr(db.fake, "survey_outcome", lambda *a: (_ for _ in ()).throw(commit.gw.GatewayError("500 down")))
    else:
        db.fake.survey_behaviour = ended
    db.press()
    db.press()
    assert surveys(db) == 2


def test_other_schemas_another_element_or_an_egeria_reset_run_the_survey(database):
    db = database
    db.press()
    commit.choose(db.world, "archive", "catalogue")
    db.press()
    assert surveys(db) == 2, "another set of schemas"
    db.press()
    assert surveys(db) == 2, "the same set again"
    assert cc.finished_survey(db.registry, "db", ["archive", "sales"])
    db.registry.append_catalogue_commit_proof("db", proof=cc.P_DATABASE, node_kind="database", element_guid="another",
                                              curation_id="later")
    assert cc.finished_survey(db.registry, "db", ["archive", "sales"]) == {}


def test_a_survey_from_before_an_egeria_reset_does_not_count(database, monkeypatch):
    database.press()
    database.press()
    assert cc.finished_survey(database.registry, "db", ["sales"])
    monkeypatch.setattr(cc, "egeria_reset_at", lambda *a: "2999-01-01T00:00:00")
    assert cc.finished_survey(database.registry, "db", ["sales"]) == {}


# ── a file system ───────────────────────────────────────────────────────────────────────────────────────────────

PUBLISH = {"send_saved_items": True}


@pytest.fixture
def parts(fs, monkeypatch, _zone_access_open):  # noqa: F811
    """Every part of the press is a recorder; `answers` holds what each says (an exception is raised)."""
    attach._boundary(monkeypatch)
    calls: list = []
    answers = {"measures": {"published": True, "landed_words": "7 of 7 annotations in Egeria",
                            "declared_measures": {"words": "2 measures read back"}},
               "classes": {"added": 1, "not_sent": []}, "saved": {"findable": {"queued": 1, "sent": 1}},
               "run": {"survey_data": {"surveyed_by": "x"}}, "confirmed": [{"key": "k"}]}

    def part(name, answer=None):
        def call(*a, **k):
            calls.append(name)
            out = answers[answer or name]
            if isinstance(out, Exception):
                raise out
            return out
        return call

    monkeypatch.setattr(routes, "_stored_measures", lambda *a, **k: answers["run"])
    monkeypatch.setattr(routes, "_publish_walk", part("measures"))
    monkeypatch.setattr(routes, "_send_data_classes", part("classes"))
    monkeypatch.setattr(fs_review, "confirmed_classes", lambda *a: ("run-1", answers["confirmed"]))
    monkeypatch.setattr(single_publish, "send_with_publish", part("saved"))
    monkeypatch.setattr(file_reach, "ensure_checked", lambda *a, **k: file_reach.ForkState(surveyor=file_reach.SURVEYOR_RE))
    client, headers = attach._client(), attach._headers()

    def press(body=PUBLISH):
        calls.clear()
        r = client.post("/api/filesystems/nas/attach-root", json=body, headers=headers)
        assert r.status_code == 200, r.text
        return r.json()

    press.calls, press.answers = calls, answers
    return press


def test_one_press_sends_the_report_the_classes_then_the_saved_items(parts):
    j = parts()
    assert parts.calls == ["measures", "classes", "saved"]
    assert j["sent_state"] == "done" and j["sent_failures"] == []
    assert j["sent_words"] == ("survey report: published · 7 of 7 annotations in Egeria · 2 measures read back · "
                               "data classes: 1 confirmed match published · tags and group 1 sent")


def test_get_the_picture_still_attaches_the_folder_only(parts):
    assert "sent_state" not in parts(None) and parts.calls == []


@pytest.mark.parametrize("broken,what,word", [
    ("measures", "survey report", "500 down"), ("classes", "data classes", "500 down"), ("saved", "saved items", "500 down")])
def test_a_part_that_fails_is_named_and_the_others_go(parts, broken, what, word):
    parts.answers[broken] = RuntimeError("500 down")
    j = parts()
    assert parts.calls == ["measures", "classes", "saved"] and j["state"] == "attached"
    assert j["sent_state"] == single_publish.PARTLY_SENT
    assert [f["what"] for f in j["sent_failures"]] == [what] and word in j["sent_failures"][0]["word"]


def test_a_refused_report_is_said_in_its_own_words(parts):
    parts.answers["measures"] = HTTPException(status_code=403, detail="you may not publish this")
    j = parts()
    assert j["sent_failures"] == [{"what": "survey report", "word": "not sent · you may not publish this"}]


def test_with_nothing_stored_or_confirmed_only_the_saved_items_are_tried(parts):
    parts.answers.update(run=None, confirmed=[])
    j = parts()
    assert parts.calls == ["saved"] and j["sent_words"] == "tags and group 1 sent"


def test_a_folder_that_is_not_confirmed_stops_the_rest_and_says_so(parts, monkeypatch):
    from resource_explorer.surveyors.filesystem.egeria_filesystem_surveyor import EgeriaFileSystemSurveyor

    monkeypatch.setattr(EgeriaFileSystemSurveyor, "attach_root_folder", lambda self, e, registry=None: {
        "guid": "g", "matched": False, "why": "read back another folder", "created": True, "type_name": "FileFolder"})
    j = parts()
    assert parts.calls == [] and j["sent_words"] == "the root folder was not confirmed, so nothing else was sent"


def test_a_confirmed_class_waits_until_a_publish_of_the_same_run_holds_it(fs, monkeypatch):  # noqa: F811
    monkeypatch.setattr(fs_review, "confirmed_classes", lambda *a: ("run-1", [{"key": "a"}, {"key": "b"}]))
    assert fs_review.waiting(fs, "nas") == 2
    fs.record_step_run("nas", "file_data_class_match_publish", "run-1", entity_type="filesystem",
                       source="egeria-published", executor="local", metrics={"annotations": [{"key": "a", "guid": "g"}, {"key": "b", "guid": ""}]})
    assert fs_review.waiting(fs, "nas") == 1
    monkeypatch.setattr(fs_review, "confirmed_classes", lambda *a: ("run-2", [{"key": "a"}]))
    assert fs_review.waiting(fs, "nas") == 1


def test_no_curate_section_has_its_own_button_to_egeria():
    from pathlib import Path

    stages = Path(routes.__file__).parents[1] / "static" / "next" / "stages"
    for name in ("curate-bands.js", "publish-table.js"):
        src = (stages / name).read_text(encoding="utf-8")
        for gone in ("Send confirmed", "Publish chosen measures", "send-data-classes", "publish-data-classes"):
            assert gone not in src, (name, gone)


# ── a file system's Publish as a queued run ─────────────────────────────────────────────────────────────────────

QUEUED = {"send_saved_items": True, "queued": True}


def _headers_as(role, user="files1-tester"):
    from resource_explorer.auth import create_access_token

    return {"Authorization": "Bearer " + create_access_token(user_id=user, egeria_token="tok", role=role,
                                                            role_claims={"role_source": "egeria"})}


@pytest.fixture
def queue(fs, monkeypatch):  # noqa: F811
    from resource_explorer import run_queue

    monkeypatch.setattr("resource_explorer.run_queue.consumes_kind_here", lambda kind: True)
    return lambda: run_queue.claim_and_execute_once(fs)


def test_a_queued_publish_is_one_run_however_often_its_person_presses_and_says_what_it_sent(parts, queue, fs):  # noqa: F811
    j = parts(QUEUED)
    assert (j["status"], j["press"]) == ("started", "publish") and parts.calls == [], "answered before anything is sent"
    row = fs.get_activity(j["activity_id"])
    assert row["operation"] == "publish" and row["status"] == "running" and row["summary"].startswith("Publish · by ")
    again = parts(QUEUED)
    assert (again["status"], again["activity_id"]) == ("running", j["activity_id"]) and "already queued" in again["words"]
    assert queue() is not None and queue() is None, "one run"
    assert parts.calls == ["measures", "classes", "saved"]
    row = fs.get_activity(j["activity_id"])
    detail = json.loads(row["detail"]) if isinstance(row["detail"], str) else row["detail"]
    assert row["status"] == "ok" and detail["sent_state"] == "done" and detail["sent_failures"] == []
    assert detail["sent_words"].endswith("tags and group 1 sent") and "tok" not in json.dumps(detail).split()
    assert fs.latest_filesystem_root_proof("nas")["recorded_by"] == "files1-tester"


def test_another_persons_publish_is_never_answered_with_the_one_running(parts, queue, fs, monkeypatch):  # noqa: F811
    from resource_explorer.a2a_auth import caller

    who = []
    monkeypatch.setattr(single_publish, "send_with_publish", lambda *a, **k: who.append(caller().user_id) or {})

    def press(user):
        return attach._client().post("/api/filesystems/nas/attach-root", json=QUEUED, headers=_headers_as("user", user))
    assert press("ann").json()["status"] == "started"
    r = press("ben")
    assert r.status_code == 409 and "ann's Publish is already going" in r.json()["detail"], r.text
    assert "Yours was not sent" in r.json()["detail"] and "activity_id" not in r.json()
    assert press("ann").json()["status"] == "running", "their own second press follows their run"
    assert queue() is not None and queue() is None and who == ["ann"]
    assert press("ben").json()["status"] == "started"
    queue()
    assert who == ["ann", "ben"], "and then theirs goes, as themselves"


def test_a_queued_publish_names_what_did_not_go_and_a_press_that_fails_is_an_error(parts, queue, fs, monkeypatch):  # noqa: F811
    parts.answers["classes"] = RuntimeError("500 down")
    j = parts(QUEUED)
    queue()
    detail = json.loads(fs.get_activity(j["activity_id"])["detail"])
    assert detail["sent_state"] == single_publish.PARTLY_SENT
    assert detail["sent_failures"][0]["what"] == "data classes" and "500 down" in detail["sent_failures"][0]["word"]
    j = parts(QUEUED)
    monkeypatch.setattr("resource_explorer.surveyors.filesystem.egeria_filesystem_surveyor.EgeriaFileSystemSurveyor.attach_root_folder",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("Egeria is unreachable")))
    queue()
    row = fs.get_activity(j["activity_id"])
    assert row["status"] == "error" and "Egeria is unreachable" in row["summary"]


def test_where_the_session_cannot_be_held_it_publishes_inside_the_request(parts, monkeypatch):
    monkeypatch.setattr("resource_explorer.run_queue.consumes_kind_here", lambda kind: False)
    assert parts(QUEUED)["sent_state"] == "done" and parts.calls == ["measures", "classes", "saved"]


@pytest.mark.parametrize("role,seen", [("curator", "curator"), ("user", "user")])
def test_a_queued_publish_keeps_the_role_of_the_person_who_pressed(parts, queue, monkeypatch, role, seen):
    from resource_explorer.a2a_auth import caller

    who = []
    monkeypatch.setattr(single_publish, "send_with_publish",
                        lambda *a, **k: who.append((caller().user_id, caller().role)) or {})
    r = attach._client().post("/api/filesystems/nas/attach-root", json=QUEUED, headers=_headers_as(role))
    assert r.json()["status"] == "started", r.text
    queue()
    assert who == [("files1-tester", seen)]


@pytest.mark.parametrize("override", [True, False])
def test_a_databases_saved_items_go_with_the_role_seen_at_the_press(database, monkeypatch, override):
    import dataclasses

    from resource_explorer.a2a_auth import caller, current_caller

    who = []
    monkeypatch.setattr(single_publish, "send_with_publish", lambda *a, **k: who.append(caller().role) or {})
    monkeypatch.setattr(cc, "_caller_overrides", lambda: override)
    reset = current_caller.set(dataclasses.replace(caller(), role="user"))
    try:
        database.press()
        assert who == ["curator" if override else "user"] and caller().role == "user"
    finally:
        current_caller.reset(reset)
