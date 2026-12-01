"""D-107-13: on a tie in `surveyed_at`, a measurement row comes before an Egeria publish-proof row, then the later-written
row (`registry.FILESYSTEM_SURVEYS_NEWEST_FIRST`, built from `NOT_A_MEASUREMENT_SOURCES`).

A publish proof is stored at its walk's `surveyed_at` with `source = "egeria-published"` and a copy of the walk's
survey_data (`egeria_filesystem_surveyor.catalog/_publish_step_annotations`), so under D-107-12 alone ("later-written
wins") the proof became the newest row. Proof rows stay in every list; only the order among tied rows changes.

Offline: a temp SQLite registry and synthetic rows; the re-press route test fakes only the Egeria surveyor.
"""
from __future__ import annotations

import pytest

from resource_explorer import registry as registry_module
from resource_explorer.registry import FileSystemEntity, ProjectRegistry
from resource_explorer.survey_memo import SurveyMemo
from resource_explorer.surveyors.filesystem import narrative_docs as nd

SLUG = "proof_tie"
OLD, T = "2026-11-01T00:00:00+00:00", "2026-11-02T00:00:00+00:00"
PROOF = "egeria-published"


@pytest.fixture
def registry(tmp_path):
    reg = ProjectRegistry(db_path=str(tmp_path / "d10713.db"))
    (tmp_path / "mount").mkdir()
    reg.register_filesystem(FileSystemEntity(slug=SLUG, display_name="proof tie", local_mount_point=str(tmp_path / "mount"),
                                             canonical_mount_point="/x/proof_tie"))
    return reg


def _sd(at, tag, *, seconds=1.0, capped=False):
    return {"surveyed_at": at, "total_files": 3, "total_data_files": 1, "tag": tag,
            "surveyed_by": {"surveyor": "re", "reach": {}},
            "walk_limits": {"walk_seconds": seconds, "capped": capped, "machine": "test"},
            "walk_extensions": {"run_id": at},
            "folder_narratives": [{"folder": tag, "file": f"{tag}/README.md", "title": tag, "description": "d",
                                   "status": "proposal"}]}


def _walk(registry, at, tag, *, source="survey-definition", **kw):
    registry.add_filesystem_survey(SLUG, at, _sd(at, tag, **kw), source=source)
    return registry.list_filesystem_surveys(SLUG)


def _proof(registry, at, tag, *, of: dict):
    """A publish proof the way the surveyor stores it: the walk's survey_data plus `published_to_egeria`, same time."""
    registry.add_filesystem_survey(SLUG, at, {**of, "tag": tag, "published_to_egeria": {"at": at, "report_read_back": True}},
                                   egeria_report_guid="rep-1", source=PROOF)


def _id_of(registry, tag):
    return next(r["id"] for r in registry.list_filesystem_surveys(SLUG) if r["survey_data"]["tag"] == tag)


def _tags(registry):
    return [r["survey_data"]["tag"] for r in registry.list_filesystem_surveys(SLUG)]


def _all_newest(registry):
    """What every newest reader names, as tags."""
    from resource_explorer.surveyors.filesystem import walk_derived

    by_id = {r["id"]: r["survey_data"]["tag"] for r in registry.list_filesystem_surveys(SLUG)}
    memo = SurveyMemo(registry)
    memo_filled = SurveyMemo(registry)
    memo_filled.list_filesystem_surveys(SLUG)
    narr = registry.newest_narratives_survey(SLUG)
    return {
        "get_latest": registry.get_latest_filesystem_survey(SLUG)["survey_data"]["tag"],
        "latest_id": by_id[registry.latest_filesystem_survey_id(SLUG)],
        "list_first": _tags(registry)[0],
        "memo_latest": memo.get_latest_filesystem_survey(SLUG)["survey_data"]["tag"],
        "memo_filled_latest": memo_filled.get_latest_filesystem_survey(SLUG)["survey_data"]["tag"],
        "narratives_read": narr["survey_data"]["tag"],
        "narratives_reference": nd._newest_narratives_reference(registry, SLUG)[1][0]["folder"],
        "narratives_memo": nd.newest_narratives(memo_filled, SLUG)[1][0]["folder"],
        "walk_derived": walk_derived._newest_walk(registry, SLUG)["tag"],
    }


# ── the constant ────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_order_is_one_constant_built_from_the_set():
    assert registry_module.FILESYSTEM_SURVEYS_NEWEST_FIRST == (
        "surveyed_at DESC, CASE WHEN source IN ('egeria-published') THEN 1 ELSE 0 END ASC, id DESC")
    assert registry_module.NOT_A_MEASUREMENT_SOURCES == frozenset({PROOF})


def test_the_postgres_translation_passes_the_order_through():
    t = registry_module.PostgresCursorWrapper(None)._translate_sql
    sql = f"SELECT * FROM filesystem_surveys WHERE filesystem_slug = ? ORDER BY {registry_module.FILESYSTEM_SURVEYS_NEWEST_FIRST} LIMIT 1"
    assert t(sql) == ("SELECT * FROM filesystem_surveys WHERE filesystem_slug = %s ORDER BY surveyed_at DESC, "
                      "CASE WHEN source IN ('egeria-published') THEN 1 ELSE 0 END ASC, id DESC LIMIT 1")


def test_the_four_reads_use_the_constant():
    import inspect

    for name in ("get_latest_filesystem_survey", "latest_filesystem_survey_id", "list_filesystem_surveys",
                 "newest_narratives_survey"):
        src = inspect.getsource(getattr(ProjectRegistry, name))
        assert "ORDER BY {FILESYSTEM_SURVEYS_NEWEST_FIRST}" in src, name
        assert "ORDER BY surveyed_at DESC, id DESC" not in src, name


# ── the cases ───────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_walk_then_its_proof_at_the_same_time_the_walk_is_newest(registry):
    _walk(registry, OLD, "old")
    rows = _walk(registry, T, "walk")
    walk = next(r for r in rows if r["survey_data"]["tag"] == "walk")["survey_data"]
    _proof(registry, T, "proof", of=walk)
    assert _id_of(registry, "proof") > _id_of(registry, "walk"), "the proof is written later"
    assert _tags(registry) == ["walk", "proof", "old"]                    # the proof stays in the list, after the walk
    assert set(_all_newest(registry).values()) == {"walk"}, _all_newest(registry)


def test_two_measurement_rows_tied_the_later_written_first(registry):
    _walk(registry, T, "first")
    _walk(registry, T, "second")
    assert _tags(registry) == ["second", "first"]
    assert set(_all_newest(registry).values()) == {"second"}


def test_a_proof_alone_at_the_newest_time_is_still_returned(registry):
    rows = _walk(registry, OLD, "old")
    _proof(registry, T, "proof", of=rows[0]["survey_data"])
    assert _tags(registry) == ["proof", "old"]
    assert registry.get_latest_filesystem_survey(SLUG)["survey_data"]["tag"] == "proof"
    assert registry.latest_filesystem_survey_id(SLUG) == _id_of(registry, "proof")


def test_a_null_source_row_tied_with_a_proof_comes_first(registry):
    rows = _walk(registry, T, "nullsrc")
    with registry._conn() as conn:
        conn.execute("UPDATE filesystem_surveys SET source = NULL WHERE id = ?", (_id_of(registry, "nullsrc"),))
    _proof(registry, T, "proof", of=rows[0]["survey_data"])
    assert [r["source"] for r in registry.list_filesystem_surveys(SLUG)] == [None, PROOF]
    assert set(_all_newest(registry).values()) == {"nullsrc"}


def test_a_proof_written_first_and_a_walk_later_at_the_same_time(registry):
    """The walk wins whichever was written first: the proof is ordered after it, not by id alone."""
    rows = _walk(registry, OLD, "old")
    _proof(registry, T, "proof", of=_sd(T, "proof"))
    _walk(registry, T, "walk")
    assert _tags(registry) == ["walk", "proof", "old"]
    assert set(_all_newest(registry).values()) == {"walk"}


def test_the_folder_survey_card_reads_the_walk_of_a_tie(registry):
    from resource_explorer import folder_survey_view

    rows = _walk(registry, T, "walk", seconds=3.0)
    _proof(registry, T, "proof", of=rows[0]["survey_data"])
    assert folder_survey_view._re_candidate(registry, SLUG)["limits"]["walk_seconds"] == 3.0


# ── the re-press (the Architect's STOP-1 condition) ─────────────────────────────────────────────────────────────

class _Recorder:
    """Stands in for EgeriaFileSystemSurveyor: records the survey_data each publish was given; publishes nothing new on
    the first call kind, one new proof row on the other."""
    calls: list = []
    something_new = False

    def __init__(self, *a, **k):
        pass

    def publish_step_annotations(self, fs, sd, registry, declared_measures=None):
        _Recorder.calls.append(sd)
        if not _Recorder.something_new:
            return {"report_guid": "rep-1", "nothing_new": True, "report_reused": True, "annotation_count": 2,
                    "annotations_in_egeria": 2, "report_read_back": True}
        registry.add_filesystem_survey(SLUG, sd["surveyed_at"], {**sd, "published_to_egeria": {
            "at": "2026-11-02T01:00:00+00:00", "report_read_back": True, "annotations_in_egeria": 3,
            "annotation_count": 3}}, egeria_report_guid="rep-1", source=PROOF)
        return {"report_guid": "rep-1", "nothing_new": False, "report_reused": True, "added": 1, "annotation_count": 3,
                "annotations_in_egeria": 3, "report_read_back": True}


@pytest.fixture
def api(registry, monkeypatch):
    from fastapi.testclient import TestClient

    from resource_explorer.auth import create_access_token
    from resource_explorer.web.app import app
    from tests.zone_fakes import open_access

    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **k: setattr(self, "__dict__", registry.__dict__) or None)
    open_access(monkeypatch, caller_if_none="d10713-tester")
    monkeypatch.setattr("resource_explorer.surveyors.filesystem.egeria_filesystem_surveyor.EgeriaFileSystemSurveyor",
                        _Recorder)
    _Recorder.calls = []
    headers = {"Authorization": "Bearer " + create_access_token(user_id="d10713-tester", egeria_token="tok")}
    return TestClient(app), headers


def _tied_walk_and_proof(registry):
    import json

    registry.record_reachability_check(SLUG, probed_at="2026-11-02T00:00:00+00:00", outcome="re_only",
                                       error_detail=json.dumps({"path": "/x/proof_tie"}))
    rows = _walk(registry, T, "walk")
    _proof(registry, T, "proof", of=rows[0]["survey_data"])


def _proof_count(registry):
    return sum(1 for r in registry.list_filesystem_surveys(SLUG) if r["source"] == PROOF)


@pytest.mark.usefixtures("signed_in_caller")
def test_a_re_press_with_nothing_new_reads_the_walk_and_writes_no_proof(api, registry):
    """Base behaviour for comparison: the press handed the PROOF row's survey_data (with `published_to_egeria`) to the
    publish; now it hands the walk's. Nothing else changes: the same words, no new row."""
    client, headers = api
    _tied_walk_and_proof(registry)
    _Recorder.something_new = False
    r = client.post(f"/api/filesystems/{SLUG}/folder-survey/publish", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["words"] == "already published · nothing new to send"
    assert len(_Recorder.calls) == 1
    assert _Recorder.calls[0]["tag"] == "walk" and "published_to_egeria" not in _Recorder.calls[0]
    assert _proof_count(registry) == 1


@pytest.mark.usefixtures("signed_in_caller")
def test_a_re_press_with_something_new_writes_exactly_one_proof_row(api, registry):
    client, headers = api
    _tied_walk_and_proof(registry)
    _Recorder.something_new = True
    r = client.post(f"/api/filesystems/{SLUG}/folder-survey/publish", headers=headers)
    assert r.status_code == 200, r.text
    assert _Recorder.calls[0]["tag"] == "walk" and "published_to_egeria" not in _Recorder.calls[0]
    assert _proof_count(registry) == 2
    # the walk is still the newest of the tie, and every proof is still listed
    assert registry.get_latest_filesystem_survey(SLUG)["survey_data"]["tag"] == "walk"
    assert _tags(registry)[0] == "walk"
