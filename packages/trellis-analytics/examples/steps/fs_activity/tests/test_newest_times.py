"""The newest modified and read times, and the bytes walked: the values Egeria's ResourcePhysicalStatusAnnotation takes
in its own fields (`resourceUpdateTime`, `resourceLastAccessedTime`) and in `resourceProperties`."""
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fs_activity.manifest import MANIFEST  # noqa: E402
from fs_activity.step import ACCESS, run  # noqa: E402
from test_own_read_caveat import Ods, row  # noqa: E402

WALK = "2026-11-19T02:13:07"
PREVIOUS = "2026-11-10T00:00:00"


def _run(rows, *, previous_rows=None):
    runs = [{"run_id": WALK, "hashed": 0}]
    files = {WALK: rows}
    if previous_rows is not None:
        runs.append({"run_id": PREVIOUS, "hashed": 1})
        files[PREVIOUS] = previous_rows
    out = run(SimpleNamespace(slug="tree", parameters={}, ods=Ods(runs, files)))
    return next(r for r in out if r.get("measure") != ACCESS), next(r for r in out if r.get("measure") == ACCESS)


def test_the_newest_modified_time_and_the_bytes_walked_are_values_of_both_measures():
    modified, read = _run([row("a", "2026-11-18T00:00:00", mtime="2026-11-17T00:00:00"),
                           row("b", "2026-11-18T01:00:00", mtime="2026-11-01T00:00:00")])
    assert modified["value"]["Newest Modified"] == "2026-11-17T00:00:00"
    assert modified["value"]["Bytes Walked"] == 20 and read["value"]["Bytes Walked"] == 20
    assert read["value"]["Newest Access"] == "2026-11-18T01:00:00"


def test_a_read_that_may_be_resource_explorers_own_is_not_the_newest_access():
    # b was hashed by the previous walk and read after it began: possibly Resource Explorer's own read, not counted.
    previous = [row("b", "2026-11-01T00:00:00", mtime="2026-10-01T00:00:00", hashed=True)]
    _, read = _run([row("a", "2026-11-12T00:00:00", mtime="2026-11-01T00:00:00"),
                    row("b", "2026-11-18T01:00:00", mtime="2026-10-01T00:00:00")], previous_rows=previous)
    assert read["value"]["Access Possibly Resource Explorer's Own Read"] == 1
    assert read["value"]["Newest Access"] == "2026-11-12T00:00:00"


def test_no_newest_access_is_said_when_every_read_may_be_resource_explorers_own():
    previous = [row("b", "2026-11-01T00:00:00", mtime="2026-10-01T00:00:00", hashed=True)]
    _, read = _run([row("b", "2026-11-18T01:00:00", mtime="2026-10-01T00:00:00")], previous_rows=previous)
    assert "Newest Access" not in read["value"]


def test_the_manifest_declares_the_physical_status_type_with_its_date_fields_and_no_size():
    maps = {m.name: (m.annotation.type, m.annotation.properties) for m in MANIFEST.declaration.measures}
    assert {t for t, _ in maps.values()} == {"ResourcePhysicalStatusAnnotation"}
    assert maps["fs_activity"][1]["Newest Modified"] == "resourceUpdateTime"
    assert maps[ACCESS][1]["Newest Access"] == "resourceLastAccessedTime"
    for _, props in maps.values():
        assert "size" not in props.values() and props["Bytes Walked"] == "Bytes Walked"
