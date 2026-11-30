"""TR-107 S3 P1 + P1b: one survey read per request (survey_memo.SurveyMemo) and an id-only newest-row query.

Named as in the brief and RULING-TR107-S3-P1-STOP1 (R4, M1–M4, F4):
- t1 (P1): per request, survey_data decodes = the rows, read in 1 list call, and get_latest adds 0, on both routes and
  both shapes: the S0-5 fixture shape (no walk_limits) and mix (d)'s real shape (walk_limits on the newest row, a
  narrative_docs run, a publish row tied on surveyed_at with its walk).
- t2 (P1b): `latest_filesystem_survey_id` names the row `get_latest_filesystem_survey` returns, the tie included.
- F4: two sequential requests read once EACH; a third, after a new survey row, sees it.
- M1: a write to filesystem_surveys through the wrapper drops the memo.
- M3: both routes twice on one memo leave the rows unchanged.

Offline: a temp SQLite registry, synthetic slugs and blobs, the route handlers called directly. No Egeria.
"""
from __future__ import annotations

import copy
import socket

import pytest

from resource_explorer import fs_review
from resource_explorer.folder_survey_view import folder_survey_view
from resource_explorer.registry import FileSystemEntity, ProjectRegistry
from resource_explorer.survey_memo import SURVEY_WRITERS, SurveyMemo

SLUG = "memo_fs"
WALK_AT = "2026-11-03T02:00:02+00:00"          # the newest row's time; the publish row ties with it


@pytest.fixture
def registry(tmp_path):
    return ProjectRegistry(db_path=str(tmp_path / "s3p1.db"))


def _seed(registry, tmp_path, shape: str) -> int:
    """Three survey rows (the S0-5 fixture shape). 'real' adds walk_limits on the newest, a publish row with the same
    surveyed_at (a tie), and a narrative_docs step run. Returns the number of survey rows."""
    mount = tmp_path / "mount"
    mount.mkdir(exist_ok=True)
    registry.register_filesystem(FileSystemEntity(slug=SLUG, display_name="memo", local_mount_point=str(mount)))
    times = ["2026-11-01T00:00:00+00:00", "2026-11-02T01:00:01+00:00", WALK_AT]
    for at in times:
        sd = {"total_files": 7, "total_data_files": 7, "surveyed_at": at, "pad": "x" * 64}
        if shape == "real" and at == WALK_AT:
            sd["walk_limits"] = {"walk_seconds": 1.0, "capped": False, "machine": socket.gethostname()}
        registry.add_filesystem_survey(SLUG, at, sd)
    if shape != "real":
        return len(times)
    registry.add_filesystem_survey(SLUG, WALK_AT, {"total_files": 7, "surveyed_at": WALK_AT, "pad": "x" * 64,
                                                   "published_to_egeria": {"at": WALK_AT, "report_guid": "rg-1"}},
                                   egeria_report_guid="rg-1", source="egeria-published")
    registry.record_step_run(SLUG, "narrative_docs", WALK_AT, entity_type="filesystem", source="resource-explorer",
                             executor="local", metrics={"walk_run": "", "ran_at": WALK_AT, "outcomes": {}, "sections": 0,
                                                        "stored": 0})
    return len(times) + 1


@pytest.fixture
def counts(monkeypatch):
    """Real reads and decodes of filesystem_surveys in this process: rows per list call, 1 per get_latest row."""
    c = {"list": 0, "latest": 0, "narr": 0, "decodes": 0}
    real_list, real_latest = ProjectRegistry.list_filesystem_surveys, ProjectRegistry.get_latest_filesystem_survey
    real_narr = ProjectRegistry.newest_narratives_survey
    import resource_explorer.registry as reg_mod
    real_sanitize, depth, blobs = reg_mod._json_sanitize, [0], [0]

    def sanitize(obj):                       # D-107-9: one count per decoded blob (the outermost call only)
        if depth[0] == 0:
            blobs[0] += 1
        depth[0] += 1
        try:
            return real_sanitize(obj)
        finally:
            depth[0] -= 1

    def narr(self, *a, **k):                 # D-107-9: the cheap read decodes rows until the first narrative row
        before = blobs[0]
        row = real_narr(self, *a, **k)
        c["narr"] += 1
        c["decodes"] += blobs[0] - before
        return row

    def listing(self, *a, **k):
        rows = real_list(self, *a, **k)
        c["list"] += 1
        c["decodes"] += len(rows)
        return rows

    def latest(self, *a, **k):
        row = real_latest(self, *a, **k)
        c["latest"] += 1
        c["decodes"] += 1 if row else 0
        return row

    monkeypatch.setattr(ProjectRegistry, "list_filesystem_surveys", listing)
    monkeypatch.setattr(ProjectRegistry, "get_latest_filesystem_survey", latest)
    monkeypatch.setattr(ProjectRegistry, "newest_narratives_survey", narr)
    monkeypatch.setattr(reg_mod, "_json_sanitize", sanitize)
    return c


@pytest.fixture
def routes(registry, monkeypatch):
    """The two GET handlers, called directly, on the test registry (no HTTP, no auth, no app start)."""
    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **k: setattr(self, "__dict__", registry.__dict__) or None)
    from resource_explorer.web.routes import filesystems as r
    return {"review": r.get_filesystem_review, "folder-survey": r.get_filesystem_folder_survey}


# ── t1 (P1) ──────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("shape", ["fixture", "real"])
@pytest.mark.parametrize("route", ["review", "folder-survey"])
def test_t1_one_list_read_per_request_and_get_latest_adds_no_decode(registry, tmp_path, counts, routes, shape, route):
    rows = _seed(registry, tmp_path, shape)
    counts.update(list=0, latest=0, narr=0, decodes=0)
    routes[route](SLUG)
    if route == "review":
        # D-107-9: /review's only survey read is newest_narratives, now the cheap read (no narrative row here: it
        # decodes every row and finds none); nothing lists the rows.
        assert counts == {"list": 0, "latest": 0, "narr": 1, "decodes": rows}
    else:
        # /folder-survey lists first; newest_narratives is then answered from the memo (no read, no decode).
        assert counts == {"list": 1, "latest": 0, "narr": 0, "decodes": rows}


# ── t2 (P1b) ─────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("shape", ["fixture", "real"])
def test_t2_the_id_only_query_names_the_row_get_latest_returns_the_tie_included(registry, tmp_path, shape):
    _seed(registry, tmp_path, shape)
    base = registry.get_latest_filesystem_survey(SLUG)
    assert registry.latest_filesystem_survey_id(SLUG) == base["id"]
    assert SurveyMemo(registry).get_latest_filesystem_survey(SLUG) == base
    if shape == "real":
        tied = [r for r in registry.list_filesystem_surveys(SLUG) if r["surveyed_at"] == WALK_AT]
        assert len(tied) == 2, "the fixture holds a real tie: the walk and its publish row"


def test_t2_a_file_system_with_no_survey_has_no_newest_row(registry, tmp_path):
    registry.register_filesystem(FileSystemEntity(slug="empty_fs", display_name="e", local_mount_point=str(tmp_path)))
    assert registry.latest_filesystem_survey_id("empty_fs") is None
    assert SurveyMemo(registry).get_latest_filesystem_survey("empty_fs") is None


# ── F4: the memo's scope is one request ──────────────────────────────────────────────────────────────────────────

def test_f4_each_request_reads_once_and_a_later_request_sees_a_new_row(registry, tmp_path, counts, routes):
    _seed(registry, tmp_path, "fixture")
    for _ in range(2):
        counts.update(list=0, latest=0, decodes=0)
        routes["folder-survey"](SLUG)
        assert counts["list"] == 1
    registry.add_filesystem_survey(SLUG, "2026-11-04T03:00:03+00:00", {
        "total_files": 4242, "surveyed_at": "2026-11-04T03:00:03+00:00",
        "walk_limits": {"walk_seconds": 1.0, "capped": False, "machine": socket.gethostname()}})
    counts.update(list=0, latest=0, decodes=0)
    view = routes["folder-survey"](SLUG)
    assert counts["list"] == 1 and "4,242 files" in view["price"]["words"]


# ── M1: a write drops the memo ───────────────────────────────────────────────────────────────────────────────────

def test_m1_a_write_through_the_wrapper_drops_the_memo(registry, tmp_path, counts):
    _seed(registry, tmp_path, "fixture")
    memo = SurveyMemo(registry)
    assert len(memo.list_filesystem_surveys(SLUG)) == 3
    memo.add_filesystem_survey(SLUG, "2026-11-05T00:00:00+00:00", {"surveyed_at": "2026-11-05T00:00:00+00:00"})
    assert len(memo.list_filesystem_surveys(SLUG)) == 4 and counts["list"] == 2
    memo.remove_filesystem(SLUG)
    assert memo.list_filesystem_surveys(SLUG) == [] and counts["list"] == 3
    assert SURVEY_WRITERS == {"add_filesystem_survey", "remove_filesystem"}


def test_m2_the_wrapper_is_not_a_project_registry_and_passes_everything_else_through(registry):
    memo = SurveyMemo(registry)
    assert not isinstance(memo, ProjectRegistry)
    assert memo.database_url == registry.database_url and memo.filesystem_exists("nope") is False


# ── M3: nothing mutates the memo's rows ──────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("shape", ["fixture", "real"])
def test_m3_both_routes_twice_on_one_memo_leave_the_rows_unchanged(registry, tmp_path, shape):
    _seed(registry, tmp_path, shape)
    memo = SurveyMemo(registry)
    before = copy.deepcopy(memo.list_filesystem_surveys(SLUG))
    first = (folder_survey_view(memo, SLUG), fs_review.build_review(memo, SLUG))
    second = (folder_survey_view(memo, SLUG), fs_review.build_review(memo, SLUG))
    assert memo.list_filesystem_surveys(SLUG) == before
    assert first == second
