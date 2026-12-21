"""W2c: an answer is worked out from what is stored when it is asked for, and says what it can (SYNTHETIC data only).

  * a file system's By analysis card is never an older version's stored sentence;
  * Duplicate files with no content hashes asks for them first, and runs both as one chain;
  * owners and modes on a network share are said once, in plain words, with no advice to run it again.
"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.usefixtures("signed_in_caller")

RUN = "2026-12-14T15:23:00"
LATER = "2026-12-14T22:15:00"


@pytest.fixture
def registry(tmp_path):
    from resource_explorer.registry import FileSystemEntity, ProjectRegistry

    reg = ProjectRegistry(db_path=str(tmp_path / "w2c.db"))
    root = tmp_path / "tree"
    root.mkdir()
    for slug, fstype in (("disk", "apfs"), ("share", "smbfs")):
        reg.register_filesystem(FileSystemEntity(
            slug=slug, display_name=slug.title(), local_mount_point=str(root), canonical_mount_point=f"/x/{slug}",
            registered_at="2026-12-01T09:00:00", mount_fstype=fstype))
    return reg


def _row(path, *, state="hashing_off", digest="", size=10):
    return {"file_path": path, "folder_path": "", "folder_depth": 0, "size_bytes": size, "modified_at": "2026-12-01T00:00:00",
            "accessed_at": None, "owner_name": "a", "group_name": "g", "mode_octal": "0644", "world_readable": 1,
            "content_hash": digest, "hash_state": state}


def _walk(reg, slug, run, rows, **extra):
    reg.add_filesystem_walk_files(slug, run, rows)
    reg.add_filesystem_survey(slug, run, {"surveyed_at": run, "total_files": len(rows), "walk_limits": {"capped": False}, **extra})


# ── a stored board from an older version ──

def _board(reg, analysis_id, slug="disk"):
    from resource_explorer.workflows.analysis import build_survey_results

    return build_survey_results(reg, "filesystem", slug, stage="", include_empty=True, board_id=analysis_id)["dashboards"][0]


def test_a_sentence_an_older_version_stored_does_not_come_back(registry):
    _walk(registry, "disk", RUN, [_row("a.csv")], folder_narratives=[])
    old = _board(registry, "narrative_heads")
    old["analyses"][0]["headline"] = {"label": "0 narrative file heads read in 0 folders", "status": "measured"}
    registry.write_board_summary("filesystem", "disk", "narrative_heads", old, source_run_at="")
    said = _board(registry, "narrative_heads")["analyses"][0]["headline"]
    assert said == {"label": "the walk of 2026-12-14 found no narrative files", "status": "nothing_found"}


def test_a_later_walk_changes_the_card_with_no_run_of_the_analysis(registry):
    _walk(registry, "disk", RUN, [_row("a.csv")], folder_narratives=[])
    assert _board(registry, "narrative_heads")["analyses"][0]["headline"]["status"] == "nothing_found"
    _walk(registry, "disk", LATER, [_row("README.md")], folder_narratives=[{"folder": "", "file": "README.md", "title": "T"}])
    now = _board(registry, "narrative_heads")["analyses"][0]["headline"]
    assert now["status"] == "measured" and now["label"].startswith("1 narrative file head read in 1 folder")


def test_a_databases_board_is_still_served_from_its_stored_row():
    from resource_explorer.workflows import analysis

    assert "database" not in analysis.READ_LIVE and "repo" not in analysis.READ_LIVE


# ── Duplicate files needs hashes ──

def _re_leads(monkeypatch):
    from types import SimpleNamespace

    from resource_explorer import file_reach

    fork = SimpleNamespace(surveyor=file_reach.SURVEYOR_RE, state="re", sentence="", why="")
    monkeypatch.setattr(file_reach, "fork_for", lambda *a, **k: fork)
    return fork


def _step(reg, slug, fork, step):
    from resource_explorer import filesystem_stage_surveys as stage

    got = next(s for s in stage.plan(reg, slug, fork, files=2)["stages"] if s["stage"] == "assessment")
    return next(s for s in got["steps"] if s["id"] == step)


def test_duplicate_files_asks_for_content_hashes_first(registry, monkeypatch):
    from resource_explorer import step_prerequisites as sp

    fork = _re_leads(monkeypatch)
    _walk(registry, "disk", RUN, [_row("a"), _row("b")])
    need = _step(registry, "disk", fork, "duplicates")["needs_first"]
    assert need["for"] == "duplicates" and need["label"] == "Content hashes"
    assert need["words"] == "Content hashes, then Duplicate files · 2 steps"
    assert "reads file contents: " in need["reads"] and "about" not in need["reads"]      # no time that was not measured here
    assert [s["id"] for s in sp.chain_steps(registry, "disk", "duplicates")] == ["hashes", "duplicates"]


def test_with_hashes_from_an_earlier_walk_it_needs_nothing(registry, monkeypatch):
    fork = _re_leads(monkeypatch)
    _walk(registry, "disk", RUN, [_row("a", state="hashed", digest="h1"), _row("b", state="hashed", digest="h1")])
    _walk(registry, "disk", LATER, [_row("a"), _row("b")])
    assert "needs_first" not in _step(registry, "disk", fork, "duplicates")


def test_when_every_hashed_file_changed_it_asks_for_content_hashes_again(registry, monkeypatch):
    fork = _re_leads(monkeypatch)
    _walk(registry, "disk", RUN, [_row("a", state="hashed", digest="h1"), _row("b", state="hashed", digest="h1")])
    _walk(registry, "disk", LATER, [_row("a", size=11), _row("b", size=11)])
    assert _step(registry, "disk", fork, "duplicates")["needs_first"]["label"] == "Content hashes"


# ── owners and modes on a network share ──

def _stored(reg, slug, version, summary, reason, state="not_established"):
    from resource_explorer.walk_mount import checked

    return checked("filesystem", "fs_permissions", [{"producer_version": version, "summary": summary, "explanation": reason,
                   "detail": {"additionalProperties": {"resultState": state, "resultStateReason": reason}}}])[0]


@pytest.mark.parametrize("family, says", [
    ("SMB", "the owners and modes shown on this SMB share are set by this computer, not by the share"),
    ("NFS", "the owners and modes shown on this NFS share are this computer's copy of the server's, and may be out of date")])
def test_a_shares_reason_is_said_once_and_not_run_again(registry, family, says):
    from resource_explorer.walk_mount import FAKED_WHY, SAME_AGAIN

    why = FAKED_WHY[family].format(what="owners and modes")
    row = _stored(registry, "share", "0.2.0", f"not measured on an {family} mount: {why}", why)
    assert row["summary"] == f"{says}; {SAME_AGAIN}"
    assert row["detail"]["additionalProperties"]["resultStateReason"] == row["summary"]


def test_a_measured_result_is_not_reworded(registry):
    row = _stored(registry, "disk", "0.2.0", "2 owners, 1 group", "", state="measured")
    assert row["summary"] == "2 owners, 1 group"


def _keep_permissions(reg, slug, version, run, state):
    reg.record_step_annotations("filesystem", slug, "fs_permissions", run=run, measured_at=run, producer_version=version,
                                annotations=[{"annotationType": "ResourceMeasureAnnotation", "scope": slug, "summary": "x",
                                              "explanation": "x", "additionalProperties": {"resultState": state}}])


def test_the_press_goes_only_once_a_step_that_reads_the_mount_has_run_on_a_share(registry, monkeypatch):
    fork = _re_leads(monkeypatch)
    for slug in ("disk", "share"):
        _walk(registry, slug, RUN, [_row("a")])
    assert "no_run" not in _step(registry, "share", fork, "permissions")
    _keep_permissions(registry, "share", "0.1.1", RUN, "measured")                      # its row says "run again to check the mount"
    assert registry.query_step_annotations("filesystem", "share", "fs_permissions")[1][0]["summary"] == "run again to check the mount"
    assert "no_run" not in _step(registry, "share", fork, "permissions")
    for slug in ("disk", "share"):
        _keep_permissions(registry, slug, "0.2.0", LATER, "not_established")
    assert _step(registry, "share", fork, "permissions")["no_run"] == "running it again will not change this"
    assert "no_run" not in _step(registry, "disk", fork, "permissions")


# ── one state for one result, on every page (H1, A4, A5, C1, C3, D3) ──

def _rows(*states):
    return [{"state": s} for s in states]


@pytest.mark.parametrize("rows, summary, state", [
    (_rows("nothing_found"), None, "nothing_found"),
    (_rows("not_established", "nothing_found"), None, "not_established"),
    (_rows("not_applicable"), None, "not_applicable"),
    (_rows("measured", "not_established"), None, ""),                    # something was measured
    (_rows("not_established"), {"state": "measured"}, ""),
    (_rows(""), None, ""), ([], None, "")])                              # a row with no state is not judged
def test_what_a_result_with_nothing_measured_comes_to(rows, summary, state):
    from resource_explorer.surveyors.annotation_readers import _overall_state

    assert _overall_state(rows, summary) == state


def _library_step(registry, step, state, summary, reason=""):
    registry.record_step_annotations("filesystem", "disk", step, run=RUN, measured_at=RUN, annotations=[{
        "annotation_type": "ResourceMeasureAnnotation", "scope": "tree", "summary": summary, "resourceProperties": {},
        "additionalProperties": {"resultState": state, "resultStateReason": reason}}])


@pytest.mark.parametrize("state, reason", [("not_established", "no layout profile is chosen"), ("nothing_found", "")])
def test_the_stored_result_says_its_state_to_every_reader(registry, state, reason):
    from resource_explorer.facts import FactLayer
    from resource_explorer.surveyors import annotation_readers as ar

    _library_step(registry, "zz_step", state, "a sentence", reason)
    value = ar.results_reader("filesystem", "zz_step", "ResourceMeasureAnnotation")(registry, "disk")
    assert value["_status"] == {"state": state}
    assert FactLayer._state_for(value, {}) == state
    _library_step(registry, "zz_measured", "measured", "12 files")
    assert "_status" not in ar.results_reader("filesystem", "zz_measured", "ResourceMeasureAnnotation")(registry, "disk")


def _table(registry):
    from resource_explorer.publish_table import build_rows

    return {r["locator"]: r for r in build_rows(registry, "filesystem", "disk")["rows"]}


def test_a_row_with_no_value_claims_no_confidence_and_guesses_no_cause(registry):
    _walk(registry, "disk", RUN, [_row("a")])
    _walk(registry, "disk", LATER, [_row("a")])
    rows = _table(registry)
    assert all(not r["confidence"]["words"] for r in rows.values() if r["value"] is None)
    assert any(r["confidence"]["words"] for r in rows.values() if r["value"] is not None)
    # Two walks are kept: the declared sentence ("one walk ..., or none") was a guess, and an untrue one.
    assert rows["fs_change_rates/fs_change_rates"]["absence_words"] == "Not run: File System Change has not run on this file system yet."


def test_the_steps_own_reason_is_the_reason(registry):
    _walk(registry, "disk", RUN, [_row("a")])
    _library_step(registry, "fs_duplicates", "not_established", "not measured", "the walk's hashing budget ran out")
    row = _table(registry)["fs_duplicates/fs_duplicates"]
    assert row["absence_words"] == "Not measured: the walk's hashing budget ran out."


def _answer(registry, question_id):
    from resource_explorer.facts import FactLayer
    from resource_explorer.surveyors.question_catalog_reader import get_questions

    q = next(q for q in get_questions("filesystem") if q["id"] == question_id)
    return FactLayer(registry, resource_type="filesystem").answer("disk", q)


def test_questions_say_what_the_header_says_about_egeria_and_the_survey(registry):
    assert _answer(registry, "Q-0038").facts[0].headline == "Not surveyed yet."
    assert _answer(registry, "Q-0005").facts[0].headline == "Not yet published to Egeria."
    with registry._conn() as conn:
        conn.execute("UPDATE file_systems SET last_surveyed_at = ?, egeria_asset_guid = ? WHERE slug = ?", (RUN, "g-1", "disk"))
    surveyed, catalogued = _answer(registry, "Q-0038"), _answer(registry, "Q-0005")
    assert surveyed.answerable and surveyed.facts[0].headline == "Last surveyed 2026-12-14 15:23."
    assert catalogued.answerable and catalogued.facts[0].headline.startswith("Published to Egeria")


def test_a_walk_says_what_it_counted(registry):
    from resource_explorer.surveyors.filesystem.survey_definition_adapter import _filesystem_inventory_headline

    registry.add_filesystem_survey("disk", RUN, {"surveyed_at": RUN, "total_files": 1200, "total_directories": 30,
                                                 "total_size_bytes": 5_000_000, "walk_limits": {"capped": True}})
    label = _filesystem_inventory_headline(registry, "disk")["label"]
    assert label.startswith("at least 1,200 files in 30 folders · ") and label.endswith("the walk of 2026-12-14 15:23")


# ── Home: "Up to date" only when nothing is waiting (H1) ──

def test_a_card_with_something_waiting_offers_that_and_is_not_up_to_date():
    from resource_explorer import start_summary as ss

    b = {"state": ss.UP_TO_DATE, "words": "Up to date", "enabled": False, "in_flight": False}
    link = {"type": "db", "resource": "x", "stage": "curate", "section": "description"}
    got = ss._attend(b, [{"counts": False, "link": {}}, {"counts": True, "words": "no description yet",
                                                        "press": "Add a description", "link": link}], None)
    assert (got["state"], got["words"], got["link"], got["enabled"]) == ("attend", "Add a description", link, True)
    failed = ss._attend(b, [], {"action": {"kind": "open", "words": "Open where it ran", "link": link}})
    assert failed["words"] == "Open where it ran" and failed["from_problem"]


def test_a_surveyed_and_published_card_with_no_description_is_not_ticked(registry):
    from resource_explorer import start_summary as ss

    with registry._conn() as conn:
        conn.execute("UPDATE file_systems SET last_surveyed_at = ?, egeria_asset_guid = ? WHERE slug = ?", (RUN, "g-1", "disk"))
    for card in (ss.card(registry, "filesystem", slug) for slug in ("disk", "share")):
        assert not (card["needs_attention"] and card["button"]["state"] == ss.UP_TO_DATE), card["button"]


# ── a question counts either step that can answer it (project owner, 2026-12-21) ──

@pytest.mark.parametrize("ran", ["fs_layout_signals", "fs_layout_suggest"])
def test_the_folder_structure_question_is_answered_by_either_step(registry, ran):
    _walk(registry, "disk", RUN, [_row("a")])
    _library_step(registry, ran, "measured", "a structure was recognised")
    registry.record_step_run("disk", ran, RUN, entity_type="filesystem")
    env = _answer(registry, "Q-0104")
    assert env.answerable and [f.analysis_id for f in env.facts if f.is_known] == [ran]


def test_the_narrative_question_is_answered_by_the_first_lines_the_walk_read(registry):
    _walk(registry, "disk", RUN, [_row("README.md")], folder_narratives=[{"folder": "", "file": "README.md", "title": "T"}])
    env = _answer(registry, "Q-0105")
    assert env.answerable and [f.analysis_id for f in env.facts if f.is_known] == ["narrative_heads"]
