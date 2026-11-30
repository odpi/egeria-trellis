"""TR-107 S1: Curate lists only what is proposed (design DESIGN-TR107-CURATE-FS-PROPOSALS draft 3, §2 S1, §4).

- R1: a data-class proposal is a column whose verdict is matched or partial_match (`file_class_match.PROPOSED_VERDICTS`).
  no_match and unmatched_patterned are findings: never proposed; the review counts the patterned ones.
- R2: matches rank ahead of every non-match before privacy_relevant, so MAX_KEPT keeps the matches; when the matches
  alone pass the cap, the run says how many it did not keep.
- R2-counts: new runs write `columns_not_kept` and `matched_not_kept`; an old run's `matches_not_kept` is read as columns,
  never as matches.
- R4: a verdict on a key no longer proposed is listed as "no longer proposed".
- Unchanged: the data-class publish sends exactly the confirmed keys.

Offline: a temp SQLite registry, synthetic files and names, a fake matcher (no Egeria) and the fake Egeria for the publish.
"""
from __future__ import annotations

import pytest

from resource_explorer import fs_review
from resource_explorer.registry import FileSystemEntity
from resource_explorer.surveyors.database import column_matching
from resource_explorer.surveyors.database.column_matching import ColumnMatch
from resource_explorer.surveyors.database.egeria_reference_catalog import ReferenceCatalog
from resource_explorer.surveyors.filesystem import file_class_match as fcm
from tests.fs_egeria_fake import FakeEgeria, install
from tests.library_step_install import install_steps  # noqa: F401 - fixture
from tests.test_c3_fs_publish_and_curate import _walk_with_narratives
from tests.test_files_walk_extensions import api, registry  # noqa: F401 - fixtures reused

RAN = "2026-11-29T01:00:00"


def _row(file, column, verdict, cls="Email Address", guid="dc-1", *, privacy=False, confidence=90):
    """A stored match row as file_class_match keeps it (synthetic names)."""
    real = verdict in ("matched", "partial_match")
    return {"file_path": file, "column": column, "verdict": verdict,
            "established": verdict in ("matched", "partial_match", "no_match", "unmatched_patterned"),
            "matched_qualified_name": f"DataClass::{cls}" if real else "", "matched_display_name": cls if real else "",
            "matched_guid": guid if real else "", "confidence": confidence, "privacy_relevant": privacy,
            "detected_patterns": ["uuid"] if verdict == "unmatched_patterned" else []}


def _stored_run(registry, matches, *, ran_at=RAN, **metrics):
    verdicts: dict[str, int] = {}
    for d in matches:
        verdicts[d["verdict"]] = verdicts.get(d["verdict"], 0) + 1
    registry.record_step_run("walkme", fcm.STEP_KEY, ran_at, entity_type="filesystem", source="resource-explorer",
                             executor="local", metrics={"ran_at": ran_at, "matches": matches, "verdicts": verdicts, **metrics})


# ── R1 ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_r1_only_matched_and_partial_match_are_proposed(registry, tmp_path):
    _walk_with_narratives(registry, tmp_path, [])
    _stored_run(registry, [_row("d/a.csv", "email", "matched"), _row("d/a.csv", "mail2", "partial_match"),
                           _row("d/a.csv", "colour", "no_match", privacy=True, confidence=100),
                           _row("d/a.csv", "id", "unmatched_patterned", privacy=True),
                           _row("d/b.csv", "ref", "unmatched_patterned")],
                columns_not_kept=0, matched_not_kept=0)
    run, items, counts = fs_review.class_proposals(registry, "walkme")
    assert sorted(i["column"] for i in items) == ["email", "mail2"]
    assert counts["patterned"] == 2
    classes = fs_review.build_review(registry, "walkme")["classes"]
    assert classes["proposed"] == 2 and classes["patterned"] == 2
    assert fcm.PROPOSED_VERDICTS == frozenset({"matched", "partial_match"})


def test_r1_a_verdict_on_a_finding_is_refused_as_not_proposed(registry, tmp_path):
    _walk_with_narratives(registry, tmp_path, [])
    _stored_run(registry, [_row("d/a.csv", "email", "matched"), _row("d/a.csv", "colour", "no_match")])
    with pytest.raises(fs_review.ReviewRefused, match="not proposed now"):
        fs_review.save_verdict(registry, "walkme", kind=fs_review.KIND_CLASS, key="d/a.csv::colour::", verdict="confirm",
                               author="tester")


def test_r1_the_count_and_the_rank_read_the_one_constant():
    assert fcm.matching({"matched": 3, "partial_match": 2, "no_match": 9, "unmatched_patterned": 4}) == 5
    assert "no_match" in column_matching.ESTABLISHED_VERDICTS, "the database path's set is unchanged"
    rows = [_row("d/a.csv", "x", "no_match", privacy=True, confidence=100), _row("d/a.csv", "y", "matched")]
    assert sorted(rows, key=fcm._rank)[0]["verdict"] == "matched", "a match ranks ahead before privacy_relevant"


# ── R2 and R2-counts: a real run, a fake matcher ────────────────────────────────────────────────────────────────

def _wide_fs(registry, tmp_path, n_columns: int):
    root = tmp_path / "wide"
    (root / "d").mkdir(parents=True)
    (root / "d" / "wide.csv").write_text("a,b\n" + "\n".join(f"v{i},w{i}" for i in range(24)) + "\n")
    registry.register_filesystem(FileSystemEntity(slug="wide", display_name="wide", local_mount_point=str(root)))
    registry.add_filesystem_file_columns("wide", RAN, [
        {"file_path": "d/wide.csv", "column_name": f"c{i:04d}", "ordinal": i, "declared_type": "", "inferred_general_type": "object",
         "record_ct": 24, "value_ct": 24, "null_ct": 0, "distinct_ct": 24, "sample_ratio": 1.0,
         "stats_source": "resource-explorer", "state": "measured"} for i in range(n_columns)])
    return registry.get_filesystem("wide")


def _fake_matcher(monkeypatch, verdict_of):
    """Every column's verdict from `verdict_of(column name)` -> (verdict, privacy_relevant, confidence)."""
    def fake(*, schema_name, table_name, column_name, column_type, known_classes, sampled_values, provenance):
        verdict, privacy, confidence = verdict_of(column_name)
        real = verdict in fcm.PROPOSED_VERDICTS
        return ColumnMatch(schema_name=schema_name, table_name=table_name, column_name=column_name,
                           question="data_class_match", verdict=verdict, confidence=confidence,
                           matched_guid="dc-s0" if real else "", matched_qualified_name="DataClass::S0 Class" if real else "",
                           matched_display_name="S0 Class" if real else "", privacy_relevant=privacy, provenance=provenance)
    monkeypatch.setattr(column_matching, "data_class_match", fake)


def _catalog():
    return ReferenceCatalog(data_classes=[])


def test_r2_counts_an_egeria_v6_shaped_run_keeps_all_12_matches(registry, tmp_path, monkeypatch):
    """12 matched (not privacy-relevant) and 494 privacy-relevant no_matches with confidence 100, which ranked ahead of
    the matches under the old rule and cut 6 of the 12."""
    fs = _wide_fs(registry, tmp_path, 506)
    _fake_matcher(monkeypatch, lambda c: ("matched", False, 90) if int(c[1:]) < 12 else ("no_match", True, 100))
    out = fcm.run_file_class_match(fs, registry, catalog_loader=_catalog)
    kept = [m for m in out["matches"] if m["verdict"] in fcm.PROPOSED_VERDICTS]
    assert len(out["matches"]) == fcm.MAX_KEPT and len(kept) == 12
    assert out["matched_not_kept"] == 0
    assert out["columns_not_kept"] == out["columns"] - len(out["matches"]) == 6
    assert "matches_not_kept" not in out, "the writer no longer writes the old name"


def test_r2_more_than_the_cap_of_matches_keeps_matches_and_says_how_many_were_not_kept(registry, tmp_path, monkeypatch):
    fs = _wide_fs(registry, tmp_path, 620)
    _fake_matcher(monkeypatch, lambda c: ("matched", False, 90) if int(c[1:]) < 520 else ("no_match", True, 100))
    out = fcm.run_file_class_match(fs, registry, catalog_loader=_catalog)
    assert all(m["verdict"] == "matched" for m in out["matches"]) and len(out["matches"]) == fcm.MAX_KEPT
    assert out["matched_not_kept"] == 20 and out["columns_not_kept"] == 120
    # Curate's review: the heading's "showing 500 of 520 matches" reads these
    _walk_with_narratives(registry, tmp_path, [])
    registry.record_step_run("walkme", fcm.STEP_KEY, out["ran_at"], entity_type="filesystem", source="resource-explorer",
                             executor="local", metrics={**out})
    classes = fs_review.build_review(registry, "walkme")["classes"]
    assert classes["matched_not_kept"] == 20 and classes["not_kept"] == 120
    assert classes["proposed"] == fcm.MAX_KEPT


def test_r2_counts_an_old_run_is_read_as_columns_never_as_matches(registry, tmp_path):
    _walk_with_narratives(registry, tmp_path, [])
    _stored_run(registry, [_row("d/a.csv", "email", "matched")], matches_not_kept=7)       # stored before TR-107
    classes = fs_review.build_review(registry, "walkme")["classes"]
    assert classes["not_kept"] == 7 and classes["matched_not_kept"] is None
    assert fcm.columns_not_kept({"matches_not_kept": 7}) == 7 and fcm.matched_not_kept({"matches_not_kept": 7}) is None


# ── R4 ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_r4_a_confirmed_key_that_drops_out_of_the_proposals_shows_as_no_longer_proposed(registry, tmp_path):
    _walk_with_narratives(registry, tmp_path, [])
    _stored_run(registry, [_row("d/a.csv", "email", "matched"), _row("d/a.csv", "phone", "matched", "Phone Number", "dc-2")])
    key = "d/a.csv::email::DataClass::Email Address"
    fs_review.save_verdict(registry, "walkme", kind=fs_review.KIND_CLASS, key=key, verdict="confirm", author="tester")
    # a later run: the email column now matches nothing
    _stored_run(registry, [_row("d/a.csv", "email", "no_match"), _row("d/a.csv", "phone", "matched", "Phone Number", "dc-2")],
                ran_at="2026-11-29T02:00:00")
    classes = fs_review.build_review(registry, "walkme")["classes"]
    assert [i["column"] for i in classes["items"]] == ["phone"]
    assert [g["key"] for g in classes["gone"]] == [key]
    assert classes["gone"][0]["words"] == fs_review.GONE_WORDS == "no longer proposed"
    assert classes["gone"][0]["verdict"]["verdict"] == "confirm" and classes["gone"][0]["verdict"]["by"] == "tester"


# ── Unchanged ───────────────────────────────────────────────────────────────────────────────────────────────────

def test_unchanged_the_publish_sends_exactly_the_confirmed_keys(registry, tmp_path, monkeypatch):
    _walk_with_narratives(registry, tmp_path, [])
    _stored_run(registry, [_row("d/a.csv", "email", "matched"), _row("d/a.csv", "phone", "matched", "Phone Number", "dc-2"),
                           _row("d/b.csv", "ssn", "partial_match", "National Id", "dc-3")])
    k = lambda f, c, n: f"{f}::{c}::DataClass::{n}"  # noqa: E731
    fs_review.save_verdict(registry, "walkme", kind=fs_review.KIND_CLASS, key=k("d/a.csv", "email", "Email Address"),
                           verdict="confirm", author="tester")
    fs_review.save_verdict(registry, "walkme", kind=fs_review.KIND_CLASS, key=k("d/b.csv", "ssn", "National Id"),
                           verdict="confirm", author="tester")
    fs_review.save_verdict(registry, "walkme", kind=fs_review.KIND_CLASS, key=k("d/a.csv", "phone", "Phone Number"),
                           verdict="reject", author="tester")
    # TR-107 S3 F1: later NON-verdict events on a confirmed key (a clear of its kind, a scope choice on the same locator)
    # never hide the verdict: the key is still sent
    registry.append_resource_scope_event("filesystem", "walkme", locator=k("d/a.csv", "email", "Email Address"),
                                         kind=fs_review.KIND_CLASS, action="clear", author="tester")
    registry.append_resource_scope_event("filesystem", "walkme", locator=k("d/b.csv", "ssn", "National Id"),
                                         kind="file", choice="leave_out", author="tester")
    egeria = install(monkeypatch, FakeEgeria())
    from resource_explorer.surveyors.filesystem.egeria_filesystem_surveyor import EgeriaFileSystemSurveyor

    run, confirmed = fs_review.confirmed_classes(registry, "walkme")
    assert sorted(c["key"] for c in confirmed) == [k("d/a.csv", "email", "Email Address"), k("d/b.csv", "ssn", "National Id")]
    proof = EgeriaFileSystemSurveyor().publish_confirmed_data_classes(registry.get_filesystem("walkme"), run, confirmed, registry)
    assert proof["sent"] == 2 and len(egeria.annotation_creates) == 2
    sent = sorted(a["body"]["properties"]["candidateDataClassGUIDs"][0] for a in egeria.annotations.values())
    assert sent == ["dc-1", "dc-3"]
