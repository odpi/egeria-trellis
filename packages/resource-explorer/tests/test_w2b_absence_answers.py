"""W2b part 4: absence is not an answer (F-9, G-4). SYNTHETIC data only.

- a walk that read narrative heads and found none says "found no narrative files" as "nothing found", never a green
  "0 narrative file heads read in 0 folders";
- Duplicate files on a walk whose hashing budget ran out before any file says how much it compared, then why;
- a Publish-table row from a partial comparison carries its coverage words, and so does what it publishes.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

#: The reference step's own source: a sync of this package does not install the workspace's reference steps.
STEP_SRC = Path(__file__).resolve().parents[2] / "trellis-analytics" / "examples" / "steps" / "fs_duplicates" / "src"


@pytest.fixture
def step(monkeypatch):
    monkeypatch.syspath_prepend(str(STEP_SRC))
    from fs_duplicates import step as module

    return module


# ── F-9: the narrative heads reading ──────────────────────────────────────────────────────────────────────────────────

def test_a_walk_that_found_no_narrative_files_says_so_as_nothing_found(monkeypatch):
    from resource_explorer.surveyors.filesystem import narrative_docs
    from resource_explorer.surveyors.filesystem import survey_definition_adapter as sda

    monkeypatch.setattr(narrative_docs, "newest_narratives", lambda registry, slug: ("2026-12-14T10:00:00", []))
    assert sda._narrative_heads_results(None, "tree")["state"] == "nothing_found"
    assert sda._narrative_heads_headline(None, "tree") == {
        "label": "the walk of 2026-12-14 found no narrative files", "status": "nothing_found"}


def test_a_walk_that_found_narrative_files_still_counts_them(monkeypatch):
    from resource_explorer.surveyors.filesystem import narrative_docs
    from resource_explorer.surveyors.filesystem import survey_definition_adapter as sda

    entries = [{"folder": "a", "file": "a/README.md"}, {"folder": "b", "file": "b/README.md"}]
    monkeypatch.setattr(narrative_docs, "newest_narratives", lambda registry, slug: ("2026-12-14T10:00:00", entries))
    assert "state" not in sda._narrative_heads_results(None, "tree")
    head = sda._narrative_heads_headline(None, "tree")
    assert head["status"] == "measured" and head["label"].startswith("2 narrative file heads read in 2 folders")


# ── G-4: Duplicate files says what it compared ────────────────────────────────────────────────────────────────────────

def _inputs(rows):
    ods = SimpleNamespace(filesystem_walk_runs=lambda slug, limit=1: [{"run_id": "2026-12-14T10:00:00"}],
                          filesystem_walk_files=lambda slug, run_id: rows,
                          filesystem_hash_matches=lambda slug, run_id: {"peers": [], "matches": []})
    return SimpleNamespace(slug="share", ods=ods)


def test_a_walk_whose_budget_ran_out_before_any_hash_says_compared_0_of_n(step):
    rows = [{"path": f"f{i}", "size_bytes": 100, "hash_state": "over_budget"} for i in range(18_795)]
    here, elsewhere = step.run(_inputs(rows))
    assert here["state"] == "not_established" and elsewhere["state"] == "not_established"
    assert here["summary"] == ("not compared: compared 0 of 18,795 files (0% of bytes) · "
                               "18,795 not hashed: the run's hashing budget ran out")
    assert not here["summary"].startswith("18,795")


def test_a_walk_with_hashing_off_still_says_no_hashes_yet(step):
    here, _ = step.run(_inputs([{"path": "a", "size_bytes": 1, "hash_state": "hashing_off"}]))
    assert here["summary"] == step.NO_HASHES_YET


def test_a_capped_comparison_that_found_nothing_is_not_a_plain_zero(step):
    rows = ([{"path": f"h{i}", "size_bytes": 10 + i, "hash_state": "hashed", "content_hash": f"x{i}"} for i in range(3)]
            + [{"path": f"o{i}", "size_bytes": 1000, "hash_state": "over_budget"} for i in range(97)])
    here, _ = step.run(_inputs(rows))
    assert here["state"] == "nothing_found"
    assert "compared 3 of 100 files" in here["summary"] and here["value"]["Coverage"].startswith("compared 3 of 100 files")


# ── G-4: the Publish table carries the coverage words ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("coverage, said", [
    ("compared 3 of 100 files (under 1% of bytes)", "compared 3 of 100 files (under 1% of bytes)"),
    ("compared 100 of 100 files (100% of bytes)", ""),      # it compared all: nothing to add
    ("", ""),
])
def test_partial_coverage(coverage, said):
    from resource_explorer.publish_table import partial_coverage

    assert partial_coverage({"Coverage": coverage} if coverage else {}) == said
    assert partial_coverage(None) == ""
