"""samples/lakehouse_gen.py (D-LP-3): determinism, integer-only sizes, the mutation's truth and the command line."""
import subprocess
import sys
from pathlib import Path

import pytest

SAMPLES = Path(__file__).resolve().parent.parent / "samples"
sys.path.insert(0, str(SAMPLES))
import lakehouse_gen as g  # noqa: E402


def run(*args):
    return subprocess.run([sys.executable, str(SAMPLES / "lakehouse_gen.py"), *args], capture_output=True, text=True)


def test_same_seed_gives_byte_identical_outputs(tmp_path):
    for d in ("a", "b"):
        assert run("--seed", "7", "--out", str(tmp_path / d), "--mutate", "date-alias").returncode == 0
    for name in ("paths.tsv", "truth.jsonl"):
        assert (tmp_path / "a" / name).read_bytes() == (tmp_path / "b" / name).read_bytes()


def test_another_seed_gives_another_list():
    assert g.generate(1)[0] != g.generate(2)[0]


def test_rows_are_sorted_unique_and_sizes_are_integers():
    rows, truth = g.generate(3)
    paths = [p for p, _ in rows]
    assert paths == sorted(set(paths)) and truth == []
    assert all(type(s) is int and s >= 0 for _, s in rows)
    assert {p.split("/")[0] for p in paths} == {"clickstream_hive", "inventory_delta", "meter_iceberg", "lookup_codes"}


def test_the_mutation_adds_one_folder_beside_the_dt_folders():
    clean, _ = g.generate(1)
    rows, truth = g.generate(1, ("date-alias",))
    added = sorted(set(rows) - set(clean))
    assert len(added) == 1 and len(truth) == 1
    folder = truth[0]["path"]
    assert added[0][0].startswith(folder + "/") and folder.rsplit("/", 1)[1].startswith("date=")
    assert any(p.startswith(folder.rsplit("/", 1)[0] + "/dt=") for p, _ in clean)


def test_unknown_mutation_is_refused():
    with pytest.raises(ValueError):
        g.generate(1, ("nope",))
    assert run("--seed", "1", "--out", "unused", "--mutate", "nope").returncode == 2


def test_a_non_empty_out_is_refused(tmp_path):
    (tmp_path / "x").write_text("keep", encoding="utf-8")
    r = run("--seed", "1", "--out", str(tmp_path))
    assert r.returncode == 2 and "must be empty or absent" in r.stderr
    assert sorted(p.name for p in tmp_path.iterdir()) == ["x"]
