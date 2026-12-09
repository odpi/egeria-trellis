"""D-LP-3: the lakehouse-partitions profile against a CAE testbed's ground truth (the oracle). Data-dependent: skipped unless
LAYOUT_CAE_TESTBED_DIR names a folder made by `samples/cae_testbed_lists.py --lakehouse` from a generated testbed store (<name>.lakehouse.paths.tsv
beside ground_truth_<name>.json, for tier2 and for tier3 and tier4 at t0, t1 and t2). No testbed data is committed; the testbed's generator is the
source, and every path prefix is read from the ground truth (its lakehouse.root), not written here.

The testbed's own checker reads the tables' logs, manifests and parquet footers and reports five finding kinds. A names-only profile can see one of
them: the alias partition key folder (MIXED_PARTITION_KEY), reported here as the non-canonical key spelling (naming/misnamed under a PG-*-alias
rule). It cannot see ORPHAN_DATA_FILE, UNCOMMITTED_PARTITION, SCHEMA_DRIFT or SMALL_FILE_SPRAWL, so those are not compared. Each list must give
exactly the ground truth's MIXED_PARTITION_KEY paths and no other finding: tier 4 has one at t2, tiers 2 and 3 have none."""
import json
import os
from pathlib import Path

import pytest

from recognizer.layout_profile import load_profile
from recognizer.recognize import Recognizer

DATA = os.environ.get("LAYOUT_CAE_TESTBED_DIR")
NAMES = ("tier2", "tier3_t0", "tier3_t1", "tier3_t2", "tier4_t0", "tier4_t1", "tier4_t2")
VISIBLE = "MIXED_PARTITION_KEY"
PROF = load_profile("lakehouse-partitions", __import__("recognizer.layout_profile", fromlist=["SHIPPED_DIR"]).SHIPPED_DIR)

pytestmark = pytest.mark.skipif(not DATA or not Path(DATA).is_dir(), reason="LAYOUT_CAE_TESTBED_DIR (lists from samples/cae_testbed_lists.py --lakehouse) not set")


def inputs(name):
    """(path list, ground truth's lakehouse key); skips when either was not made."""
    lst, gt = Path(DATA) / f"{name}.lakehouse.paths.tsv", Path(DATA) / f"ground_truth_{name}.json"
    if not (lst.is_file() and gt.is_file()):
        pytest.skip(f"{lst.name} not made")
    return lst, json.loads(gt.read_text(encoding="utf-8"))["lakehouse"]


def to_testbed(findings, prefix):
    """(path, testbed rule) pairs; any finding other than the alias spelling has no testbed equivalent and fails the test."""
    out = set()
    for f in findings:
        if (f["kind"], f["status"]) != ("naming", "misnamed") or not f["rule_id"].endswith("-alias"):
            raise AssertionError(f"finding with no testbed equivalent: {f['kind']}/{f['status']} {f['rule_id']} at {f['path']}")
        out.add((prefix + f["path"], VISIBLE))
    return out


@pytest.mark.parametrize("name", NAMES)
def test_findings_equal_the_ground_truths_visible_set(tmp_path, name):
    lst, lake = inputs(name)
    Recognizer(PROF).run(lst, tmp_path / "o")
    fs = [json.loads(x) for x in (tmp_path / "o" / "findings.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    got = to_testbed([f for f in fs if f.get("grain") == "conformance"], lake["root"] + "/")
    want = {(e["path"], e["rule"]) for e in lake["expected_findings"] if e["rule"] == VISIBLE}
    if name == "tier4_t2":
        assert len(want) == 1
    elif not name.startswith("tier4"):
        assert want == set()
    assert got == want, {"missing": sorted(want - got), "extra": sorted(got - want)}
