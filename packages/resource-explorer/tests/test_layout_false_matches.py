"""P0 item 5 (2026-12-14): no false layout matches.

On a personal archive the ranking said "1 sub-folder looks like lakehouse-partitions"; the project owner ruled it a false
match. A layout now counts only at fit "some" or better AND, for a profile with defining names
(configdata/layout_defining_names.yaml), only when one of them is among the folder's paths. Below that the line says
"no layout recognised", never the closest profile. The same rule serves Discovery's layout lines (S8d) and the possible
sub-resources (P0): one function, `discovery_contents.recognised`.

The archive here is synthetic: documents and media in dated folders, several levels deep, and no key=value folder.
The fake ranking scores it as lakehouse-partitions "some", the shape of the false match.
"""

from __future__ import annotations

import pytest

from resource_explorer import discovery_contents as dc
from resource_explorer import sub_resource_candidates as sc

pytestmark = pytest.mark.usefixtures("signed_in_caller")

LAKE = "lakehouse-partitions"


def _row(path: str, size: int = 10) -> dict:
    folder = path.rsplit("/", 1)[0] if "/" in path else ""
    return {"file_path": path, "folder_path": folder, "folder_depth": folder.count("/") + (1 if folder else 0),
            "size_bytes": size, "modified_at": "2026-12-01T00:00:00"}


def personal_archive() -> list[dict]:
    """Photos, scans and papers in year and dated folders; nothing key=value, no table logs."""
    rows = []
    for y in range(2015, 2023):
        for m in ("01", "04", "07", "10"):
            rows += [_row(f"Photos/{y}/{y}-{m}-14 Trip/IMG_{i:04d}.jpg", 3_000_000) for i in range(4)]
        rows += [_row(f"Documents/{y}/Taxes/return-{y}.pdf"), _row(f"Documents/{y}/Letters/note-{y}.docx")]
        rows += [_row(f"Scans/{y}-06/scan-{i}.tif", 900_000) for i in range(12)]
    rows += [_row(f"Music/Album {i}/track{j}.mp3", 5_000_000) for i in range(3) for j in range(12)]
    return rows


def lakehouse_table() -> list[dict]:
    return [_row(f"sales/year={y}/month={m:02d}/part-{i}.parquet", 50_000) for y in (2023, 2024) for m in range(1, 7)
            for i in range(2)]


def loose_ranker(fit: str = "some"):
    """Says lakehouse-partitions for any listing with dated folder names (a four-digit year), the loose likeness the
    real ranking scored on the archive."""
    import re

    from fs_layout_conformance.step import _pathlist

    def rank(listing, dirs):
        if re.search(r"(^|/)(19|20)\d\d", listing.read_text(), re.MULTILINE) or "year=" in listing.read_text():
            return {"suggestions": [{"profile_id": LAKE, "fit": fit, "kind": "profile"}]}
        return {"suggestions": []}

    return rank, _pathlist


def test_the_personal_archive_has_no_lakehouse_partitions_on_discovery():
    got = dc.recognise(personal_archive(), [], loose_ranker())
    assert got["top"] is None
    assert all(s["best"] is None for s in got["subfolders"]), got["subfolders"]
    assert LAKE not in got["words"]
    assert got["words"].startswith("the top folder: no layout recognised")
    assert "sub-folders: no layout recognised" in got["words"]


def test_the_personal_archive_has_no_lakehouse_partitions_candidate():
    out = sc.listing(personal_archive(), ranker=loose_ranker())
    assert all((c["evidence"] or {}).get("profile_id") != LAKE for c in out["clusters"]), out["clusters"]


def test_a_real_partitioned_table_is_still_recognised_by_both():
    rows = lakehouse_table() + personal_archive()
    got = dc.recognise(rows, [], loose_ranker())
    assert {s["folder"]: (s["best"] or {}).get("profile_id") for s in got["subfolders"]}["sales"] == LAKE
    out = sc.listing(rows, ranker=loose_ranker())
    assert [c for c in out["clusters"] if (c["evidence"] or {}).get("profile_id") == LAKE], out["clusters"]


def test_below_the_floor_is_never_the_closest_profile():
    got = dc.recognise(lakehouse_table(), [], loose_ranker(fit="weak"))
    assert got["top"] is None and LAKE not in got["words"]
    assert dc.recognised({"profile_id": "anything", "fit": "weak"}, ["a/b.txt"]) is None


@pytest.mark.parametrize("path, hit", [
    ("t/year=2024/p.parquet", True),
    ("t/_delta_log/00000.json", True),
    ("t/metadata/v1.metadata.json", True),
    ("t/metadata/notes.txt", False),               # a folder called metadata is not an Iceberg table
    ("Photos/2019/2019-07-14 Trip/IMG_0001.jpg", False),
    ("Docs/a=b.txt", False),                       # key=value in a FILE name is not a partition folder
])
def test_the_defining_names_of_lakehouse_partitions(path, hit):
    assert (dc.recognised({"profile_id": LAKE, "fit": "strong"}, [path]) is not None) is hit


def test_a_profile_with_no_defining_names_answers_to_the_floor_alone():
    assert dc.recognised({"profile_id": "python-package", "fit": "some"}, ["x.txt"]) == {
        "profile_id": "python-package", "fit": "some"}


def test_a_composition_needs_each_listed_parts_names():
    assert dc.recognised({"profile_id": f"python-package,{LAKE}", "fit": "strong"}, ["src/a.py"]) is None
    assert dc.recognised({"profile_id": f"python-package,{LAKE}", "fit": "strong"}, ["t/year=1/a"]) is not None
