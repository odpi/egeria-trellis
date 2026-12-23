"""One Publish per database and per file system: one press sends every part of the page, each once, and a part that does
not go never stops the others. The confirmed data-class matches run through the real sender and the real rows; only the
Egeria clients are stand-ins."""
from __future__ import annotations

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

        def send(db, *, registry=None):
            db.egeria_asset_guid = db.egeria_asset_guid or self.fake.db_guid
            return self.surveyor.publish_confirmed_data_classes(db, registry)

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
