"""TR-107 D-107-9: `newest_narratives` without decoding every survey row (O1, the early-exit read).

- `ProjectRegistry.newest_narratives_survey` reads (id, surveyed_at) with `list_filesystem_surveys`' WHERE and ORDER BY,
  sorts them stably in Python on surveyed_at (descending), and decodes rows in that order until the first with a
  `folder_narratives` list. `SurveyMemo.newest_narratives_survey` picks from the request's rows by the same rule when it
  holds them, and otherwise delegates without filling the memo.
- `narrative_docs.newest_narratives` returns exactly what `_newest_narratives_reference` (the cfa09399 body) returns,
  for every case below and for every caller; when the selected row's key differs from its surveyed_at it falls back to
  the reference and warns once per slug.
- Stated difference (D-107-9, D1): an OLDER narrative row whose key was edited to be larger than its surveyed_at. No
  writer produces one; the reference picks it, the new read picks the newer row.

Offline: a temp SQLite registry and synthetic names.
"""
from __future__ import annotations

import logging

import pytest

import resource_explorer.registry as reg_mod
from resource_explorer import fs_review
from resource_explorer.registry import FileSystemEntity, ProjectRegistry
from resource_explorer.survey_memo import SURVEY_WRITERS, SurveyMemo
from resource_explorer.surveyors.filesystem import narrative_docs as nd

SLUG = "narr_fs"


@pytest.fixture
def registry(tmp_path):
    reg = ProjectRegistry(db_path=str(tmp_path / "d1079.db"))
    (tmp_path / "mount").mkdir()
    reg.register_filesystem(FileSystemEntity(slug=SLUG, display_name="narr", local_mount_point=str(tmp_path / "mount")))
    return reg


@pytest.fixture(autouse=True)
def _fresh_guard(monkeypatch):
    monkeypatch.setattr(nd, "_GUARD_WARNED", set())


@pytest.fixture
def decodes(monkeypatch):
    """Survey blobs decoded (one per outermost `_json_sanitize` call in registry.py)."""
    real, depth, n = reg_mod._json_sanitize, [0], [0]

    def counted(obj):
        if depth[0] == 0:
            n[0] += 1
        depth[0] += 1
        try:
            return real(obj)
        finally:
            depth[0] -= 1

    monkeypatch.setattr(reg_mod, "_json_sanitize", counted)
    return n


def _narr(file):
    return {"folder": file.rpartition("/")[0], "file": file, "title": f"T {file}", "description": "d", "status": "proposal"}


def _walk(registry, at, entries=None, *, run_id=None, sd_at=None, slug=SLUG):
    """A stored row as the writers store it: run_id = blob surveyed_at = column, unless overridden. `entries=None`: a
    row with no folder_narratives (e.g. an Egeria-led or published row)."""
    sd = {"surveyed_at": at if sd_at is None else sd_at, "total_files": 1}
    if entries is not None:
        sd["walk_extensions"] = {"run_id": at if run_id is None else run_id}
        sd["folder_narratives"] = entries
    registry.add_filesystem_survey(slug, at, sd)


# ── the cases (each seeds the registry) ────────────────────────────────────────────────────────────────────────────

def _no_rows(r):
    pass


def _no_narratives(r):
    _walk(r, "2026-11-01T00:00:00+00:00")
    _walk(r, "2026-11-02T00:00:00+00:00")


def _older_only(r):
    _walk(r, "2026-11-01T00:00:00+00:00", [_narr("a/README.md")])
    _walk(r, "2026-11-02T00:00:00+00:00")
    _walk(r, "2026-11-03T00:00:00+00:00")


def _found_none(r):
    _walk(r, "2026-11-01T00:00:00+00:00", [_narr("old/README.md")])
    _walk(r, "2026-11-02T00:00:00+00:00", [])


def _newest_has(r):
    _walk(r, "2026-11-01T00:00:00+00:00", [_narr("old/README.md")])
    _walk(r, "2026-11-02T00:00:00+00:00", [_narr("new/README.md")])


def _tie(r):
    _walk(r, "2026-11-01T00:00:00+00:00", [_narr("old/README.md")])
    _walk(r, "2026-11-02T00:00:00+00:00", [_narr("first/README.md")])
    _walk(r, "2026-11-02T00:00:00+00:00", [_narr("second/README.md")])
    _walk(r, "2026-11-02T00:00:00+00:00")                       # a tied row with no narratives


def _collation_edge(r):
    # isoformat() drops ".ffffff" when microseconds are 0: "+" (0x2B) < "." (0x2E), so the .5 row is the larger string
    _walk(r, "2026-11-10T10:00:00.500000+00:00", [_narr("half/README.md")])
    _walk(r, "2026-11-10T10:00:00+00:00", [_narr("whole/README.md")])


CASES = {"no rows": _no_rows, "no narratives": _no_narratives, "older row only": _older_only,
         "found none": _found_none, "newest has them": _newest_has, "tie": _tie, "collation edge": _collation_edge}


@pytest.mark.parametrize("case", list(CASES))
def test_the_new_read_returns_the_reference_result(registry, case):
    CASES[case](registry)
    ref = nd._newest_narratives_reference(registry, SLUG)
    assert nd.newest_narratives(registry, SLUG) == ref
    assert nd.newest_narratives(SurveyMemo(registry), SLUG) == ref         # memo, empty: delegates
    memo = SurveyMemo(registry)
    memo.list_filesystem_surveys(SLUG)
    assert nd.newest_narratives(memo, SLUG) == ref                         # memo, filled: picks in memory


def test_the_expected_rows_are_the_ones_chosen(registry):
    _older_only(registry)
    assert nd.newest_narratives(registry, SLUG) == ("2026-11-01T00:00:00+00:00", [_narr("a/README.md")])


def test_the_collation_edge_picks_the_larger_python_string(registry):
    _collation_edge(registry)
    run, entries = nd.newest_narratives(registry, SLUG)
    assert run == "2026-11-10T10:00:00.500000+00:00" and entries == [_narr("half/README.md")]


def test_a_tie_goes_to_the_first_row_in_sql_order_as_max_does(registry):
    _tie(registry)
    ordered = [r for r in registry.list_filesystem_surveys(SLUG) if r["surveyed_at"] == "2026-11-02T00:00:00+00:00"
               and isinstance(r["survey_data"].get("folder_narratives"), list)]
    assert nd.newest_narratives(registry, SLUG)[1] == ordered[0]["survey_data"]["folder_narratives"]


def test_the_slug_is_normalised(registry):
    _newest_has(registry)
    assert registry.newest_narratives_survey("Narr-FS") == registry.newest_narratives_survey(SLUG) is not None


def test_the_row_has_the_list_rows_shape(registry):
    _newest_has(registry)
    row = registry.newest_narratives_survey(SLUG)
    assert row == next(r for r in registry.list_filesystem_surveys(SLUG) if r["id"] == row["id"])


# ── decodes ────────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("newer_without", [0, 1, 3])
def test_the_read_decodes_up_to_the_first_narrative_row(registry, decodes, newer_without):
    _walk(registry, "2026-11-01T00:00:00+00:00", [_narr("old/README.md")])
    _walk(registry, "2026-11-02T00:00:00+00:00", [_narr("new/README.md")])
    for k in range(newer_without):
        _walk(registry, f"2026-11-1{k}T00:00:00+00:00")
    decodes[0] = 0
    assert registry.newest_narratives_survey(SLUG)["survey_data"]["folder_narratives"] == [_narr("new/README.md")]
    assert decodes[0] == newer_without + 1


def test_a_folder_verdict_decodes_one_row_when_the_newest_has_narratives(registry, decodes, monkeypatch):
    _older_only(registry)
    _walk(registry, "2026-11-04T00:00:00+00:00", [_narr("f/README.md")])
    listed = []
    monkeypatch.setattr(ProjectRegistry, "list_filesystem_surveys",
                        lambda self, *a, real=ProjectRegistry.list_filesystem_surveys, **k: listed.append(1) or real(self, *a, **k))
    decodes[0] = 0
    out = fs_review.save_verdict(registry, SLUG, kind=fs_review.KIND_FOLDER, key="f/README.md", verdict="confirm",
                                 author="tester")
    assert out["kind"] == fs_review.KIND_FOLDER
    assert decodes[0] == 1 and listed == []


# ── the memo (D2, D3) ──────────────────────────────────────────────────────────────────────────────────────────────

def test_the_memo_answers_from_its_rows_without_a_read(registry, decodes, monkeypatch):
    _tie(registry)
    memo = SurveyMemo(registry)
    memo.list_filesystem_surveys(SLUG)
    monkeypatch.setattr(ProjectRegistry, "newest_narratives_survey", lambda *a, **k: pytest.fail("read the registry"))
    decodes[0] = 0
    # D-107-12: among rows tied on surveyed_at the later-written (larger id) row is newest, in the list and so in the memo
    assert memo.newest_narratives_survey(SLUG)["survey_data"]["folder_narratives"] == [_narr("second/README.md")]
    assert decodes[0] == 0


def test_an_empty_memo_delegates_and_is_not_filled(registry):
    _older_only(registry)
    memo = SurveyMemo(registry)
    assert memo.newest_narratives_survey(SLUG) == registry.newest_narratives_survey(SLUG)
    assert memo._rows == {}


@pytest.mark.parametrize("case", list(CASES))
def test_the_memo_and_the_registry_return_the_same_row(registry, case):
    CASES[case](registry)
    memo = SurveyMemo(registry)
    memo.list_filesystem_surveys(SLUG)
    assert memo.newest_narratives_survey(SLUG) == registry.newest_narratives_survey(SLUG)


def test_the_new_read_is_not_a_survey_writer():
    assert "newest_narratives_survey" not in SURVEY_WRITERS
    assert SURVEY_WRITERS == {"add_filesystem_survey", "remove_filesystem"}


# ── every caller (narrative_docs :127 price, :229 run, :351 view; fs_review :56) ──────────────────────────────────

def _callers_fixture(registry):
    _tie(registry)
    _walk(registry, "2026-11-05T00:00:00+00:00")                 # a newer row with no narratives


def test_price_view_and_folder_proposals_are_unchanged(registry, monkeypatch):
    _callers_fixture(registry)
    new = (nd.price(registry, SLUG), nd.view(registry, SLUG), fs_review.folder_proposals(registry, SLUG),
           fs_review.build_review(SurveyMemo(registry), SLUG))
    monkeypatch.setattr(nd, "newest_narratives", nd._newest_narratives_reference)
    old = (nd.price(registry, SLUG), nd.view(registry, SLUG), fs_review.folder_proposals(registry, SLUG),
           fs_review.build_review(SurveyMemo(registry), SLUG))
    assert new == old
    assert new[2][1], "the fixture proposes folders"


def test_the_run_reads_the_same_walk(registry, monkeypatch):
    _callers_fixture(registry)
    expected = nd._newest_narratives_reference(registry, SLUG)
    seen = []
    real = nd.newest_narratives
    monkeypatch.setattr(nd, "newest_narratives", lambda reg, slug: seen.append(real(reg, slug)) or seen[-1])
    from tests.test_files_narrative_docs import FakeStore

    nd.run_narrative_docs(registry.get_filesystem(SLUG), registry, store_factory=FakeStore)
    assert seen and all(s == expected for s in seen)


# ── the guard (D1) and the stated difference ──────────────────────────────────────────────────────────────────────

def test_a_chosen_row_whose_key_differs_falls_back_and_warns_once(registry, caplog):
    _walk(registry, "2026-11-01T00:00:00+00:00", [_narr("old/README.md")])
    _walk(registry, "2026-11-02T00:00:00+00:00", [_narr("new/README.md")], run_id="2026-10-01T00:00:00+00:00")
    ref = nd._newest_narratives_reference(registry, SLUG)
    assert ref[1] == [_narr("old/README.md")], "the reference picks the larger key"
    with caplog.at_level(logging.WARNING, logger=nd.log.name):
        assert nd.newest_narratives(registry, SLUG) == ref
        assert nd.newest_narratives(registry, SLUG) == ref
    warned = [r for r in caplog.records if r.levelno == logging.WARNING and SLUG in r.getMessage()]
    assert len(warned) == 1
    assert "2026-10-01" not in warned[0].getMessage() and "lengths 25, 25" in warned[0].getMessage()


def test_stated_difference_an_older_row_with_a_larger_key_is_not_seen(registry):
    """D-107-9 D1: no writer stores this; the reference picks the hand-edited older row, the new read the newer one."""
    _walk(registry, "2026-11-01T00:00:00+00:00", [_narr("edited/README.md")], run_id="2026-12-31T00:00:00+00:00")
    _walk(registry, "2026-11-02T00:00:00+00:00", [_narr("new/README.md")])
    assert nd._newest_narratives_reference(registry, SLUG)[1] == [_narr("edited/README.md")]
    assert nd.newest_narratives(registry, SLUG)[1] == [_narr("new/README.md")]


def test_a_registry_without_the_read_gets_the_reference(registry):
    _older_only(registry)

    class Plain:
        def list_filesystem_surveys(self, slug):
            return registry.list_filesystem_surveys(slug)

    assert nd.newest_narratives(Plain(), SLUG) == nd._newest_narratives_reference(registry, SLUG)
