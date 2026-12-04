"""The Delta Lake commit-log replay (delta_log.py): synthetic tables built in tmp_path, read from disk."""
from __future__ import annotations

import json
from pathlib import Path

from resource_explorer.surveyors.filesystem import delta_log as dl


def _commit(root: Path, table: str, version: int, *actions: dict | str) -> None:
    d = root / table / "_delta_log" if table else root / "_delta_log"
    d.mkdir(parents=True, exist_ok=True)
    lines = [a if isinstance(a, str) else json.dumps(a) for a in actions]
    (d / f"{version:020d}.json").write_text("\n".join(lines) + "\n")


def _part(root: Path, rel: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"PAR1")


def _add(path: str, **extra) -> dict:
    return {"add": {"path": path, "size": 4, "dataChange": True, **extra}}


def _remove(path: str) -> dict:
    return {"remove": {"path": path, "dataChange": True}}


def _walk(root: Path) -> list[str]:
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


def _reader(root: Path):
    def read(rel: str) -> bytes | None:
        try:
            return (root / rel).read_bytes()
        except OSError:
            return None
    return read


def _replay(root: Path) -> dict:
    return dl.replay_all(_walk(root), _reader(root))


def _three_commits(root: Path, table: str = "t") -> None:
    for name in "abcd":
        _part(root, f"{table}/{name}.parquet" if table else f"{name}.parquet")
    _commit(root, table, 0, {"protocol": {"minReaderVersion": 1}}, {"metaData": {"id": "x"}}, _add("a.parquet"),
            _add("b.parquet"))
    _commit(root, table, 1, _add("c.parquet"), _remove("a.parquet"), {"commitInfo": {"operation": "WRITE"}})
    _commit(root, table, 2, _add("d.parquet"))


def test_three_commits_give_three_live_and_one_retired(tmp_path: Path) -> None:
    _three_commits(tmp_path)
    r = _replay(tmp_path)["t"]
    assert r == {"read": True, "reason": "", "live": 3, "retired": 1, "outside": 0, "uncommitted": 0, "as_found": 4}


def test_a_malformed_line_keeps_the_old_count_and_says_which_commit(tmp_path: Path) -> None:
    _three_commits(tmp_path)
    (tmp_path / "t/_delta_log" / f"{1:020d}.json").write_text('{"add": {"path": "c.parquet"}}\nnot json\n')
    r = _replay(tmp_path)["t"]
    assert r["read"] is False and r["reason"] == "malformed commit 1"
    assert r["live"] == 4 and r["retired"] == 0          # the as-found count, as before


def test_an_action_without_a_path_is_malformed(tmp_path: Path) -> None:
    _part(tmp_path, "t/a.parquet")
    _commit(tmp_path, "t", 0, {"add": {"size": 4}})
    assert _replay(tmp_path)["t"]["reason"] == "malformed commit 0"


def test_a_path_that_leaves_the_table_is_malformed(tmp_path: Path) -> None:
    _part(tmp_path, "t/a.parquet")
    _commit(tmp_path, "t", 0, _add("../other/a.parquet"))
    assert _replay(tmp_path)["t"]["reason"] == "malformed commit 0"


def test_a_checkpoint_only_log_is_not_read(tmp_path: Path) -> None:
    _part(tmp_path, "t/a.parquet")
    _commit(tmp_path, "t", 11, _add("a.parquet"))
    (tmp_path / "t/_delta_log/_last_checkpoint").write_text('{"version": 10}')
    (tmp_path / "t/_delta_log" / f"{10:020d}.checkpoint.parquet").write_bytes(b"PAR1")
    r = _replay(tmp_path)["t"]
    assert r["read"] is False and r["reason"] == "needs a checkpoint" and r["live"] == 1


def test_missing_commits_are_said(tmp_path: Path) -> None:
    _three_commits(tmp_path)
    (tmp_path / "t/_delta_log" / f"{1:020d}.json").unlink()
    assert _replay(tmp_path)["t"]["reason"] == "commits missing"


def test_an_unreadable_commit_is_said(tmp_path: Path) -> None:
    _three_commits(tmp_path)
    paths = _walk(tmp_path)
    r = dl.replay_all(paths, lambda rel: None if rel.endswith("1.json") else (tmp_path / rel).read_bytes())["t"]
    assert r["reason"] == "unreadable"


def test_a_log_over_the_cap_is_too_large(tmp_path: Path) -> None:
    _three_commits(tmp_path)
    r = dl.replay_all(_walk(tmp_path), _reader(tmp_path), max_bytes=10)["t"]
    assert r["reason"] == "too large" and r["live"] == 4


def test_uri_encoded_and_partition_paths(tmp_path: Path) -> None:
    _part(tmp_path, "t/year=2024/month=01/part 0.parquet")
    _part(tmp_path, "t/year=2024/month=02/part-1.parquet")
    _commit(tmp_path, "t", 0, _add("year=2024/month=01/part%200.parquet", partitionValues={"year": "2024"}),
            _add("year=2024/month=02/part-1.parquet"))
    r = _replay(tmp_path)["t"]
    assert (r["live"], r["retired"], r["uncommitted"]) == (2, 0, 0)


def test_a_part_added_again_after_a_remove_is_live(tmp_path: Path) -> None:
    _part(tmp_path, "t/a.parquet")
    _commit(tmp_path, "t", 0, _add("a.parquet"))
    _commit(tmp_path, "t", 1, _remove("a.parquet"))
    _commit(tmp_path, "t", 2, _add("a.parquet", deletionVector={"storageType": "u"}))
    r = _replay(tmp_path)["t"]
    assert (r["live"], r["retired"]) == (1, 0)


def test_full_uri_parts_are_counted_apart(tmp_path: Path) -> None:
    _part(tmp_path, "t/a.parquet")
    _commit(tmp_path, "t", 0, _add("a.parquet"), _add("s3://elsewhere/t/b.parquet"))
    r = _replay(tmp_path)["t"]
    assert (r["live"], r["outside"]) == (1, 1)


def test_parquet_in_no_commit_is_counted(tmp_path: Path) -> None:
    _three_commits(tmp_path)
    _part(tmp_path, "t/stray.parquet")
    r = _replay(tmp_path)["t"]
    assert (r["live"], r["retired"], r["uncommitted"], r["as_found"]) == (3, 1, 1, 5)


def test_change_data_is_not_a_part(tmp_path: Path) -> None:
    _three_commits(tmp_path)
    _part(tmp_path, "t/_change_data/cdc-0.parquet")
    _commit(tmp_path, "t", 3, {"cdc": {"path": "_change_data/cdc-0.parquet"}})
    r = _replay(tmp_path)["t"]
    assert (r["live"], r["uncommitted"], r["as_found"]) == (3, 0, 4)
    assert dl.as_found_parts(_walk(tmp_path), {"t"}) == {"t": 4}   # the old count no longer counts change data


def test_a_nested_table_is_its_own(tmp_path: Path) -> None:
    _three_commits(tmp_path, "outer")
    _part(tmp_path, "outer/inner/x.parquet")
    _part(tmp_path, "outer/inner/y.parquet")
    _commit(tmp_path, "outer/inner", 0, _add("x.parquet"), _add("y.parquet"))
    _commit(tmp_path, "outer/inner", 1, _remove("y.parquet"))
    r = _replay(tmp_path)
    assert set(r) == {"outer", "outer/inner"}
    assert (r["outer"]["live"], r["outer"]["retired"], r["outer"]["uncommitted"], r["outer"]["as_found"]) == (3, 1, 0, 4)
    assert (r["outer/inner"]["live"], r["outer/inner"]["retired"]) == (1, 1)


def test_a_table_at_the_root(tmp_path: Path) -> None:
    _three_commits(tmp_path, "")
    r = _replay(tmp_path)[""]
    assert (r["live"], r["retired"]) == (3, 1)


# ── what the file-profile run keeps ─────────────────────────────────────────────────────────────────────────────────

class _WalkOnly:
    def __init__(self, paths: list[str]):
        self.paths = paths

    def list_filesystem_walk_files(self, slug: str, run_id: str) -> list[dict]:
        return [{"file_path": p} for p in self.paths]


def test_the_run_keeps_totals_reasons_and_each_table(tmp_path: Path) -> None:
    from resource_explorer.surveyors.filesystem import file_profiles as fp

    _three_commits(tmp_path, "a")
    _part(tmp_path, "b/x.parquet")
    _commit(tmp_path, "b", 3, _add("x.parquet"))                    # no version 0, no checkpoint
    out = fp.delta_logs(_WalkOnly(_walk(tmp_path)), "s", "w1", tmp_path, None, True)
    assert out["walk_run_id"] == "w1" and out["tables"] == 2 and out["tables_read"] == 1
    assert out["totals"] == {"live": 4, "retired": 1, "outside": 0, "uncommitted": 0, "as_found": 5}
    assert out["reasons"] == {"commits missing": 1} and set(out["per_table"]) == {"a", "b"}


def test_an_unreachable_mount_reads_no_log(tmp_path: Path) -> None:
    from resource_explorer.surveyors.filesystem import file_profiles as fp

    _three_commits(tmp_path)
    out = fp.delta_logs(_WalkOnly(_walk(tmp_path)), "s", "w1", tmp_path, None, False)
    assert out["tables_read"] == 0 and out["reasons"] == {"unreadable": 1} and out["totals"]["live"] == 4


def test_over_the_table_cap_only_totals_and_reasons_are_kept(tmp_path: Path, monkeypatch) -> None:
    from resource_explorer.surveyors.filesystem import file_profiles as fp

    monkeypatch.setattr(fp, "MAX_DELTA_TABLES_KEPT", 2)
    for t in ("a", "b", "c"):
        _three_commits(tmp_path, t)
    out = fp.delta_logs(_WalkOnly(_walk(tmp_path)), "s", "w1", tmp_path, None, True)
    assert out["tables"] == 3 and "per_table" not in out and out["per_table_kept"] is False
    assert out["totals"]["live"] == 9
