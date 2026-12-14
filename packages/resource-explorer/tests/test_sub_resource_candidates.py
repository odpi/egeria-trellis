"""P0: folders that may be resources of their own, listed as clusters from the walk's stored names (SYNTHETIC data).

Pinned here:
  * candidates come from the stored walk rows only: markers from the config, and layouts ranked per folder;
  * the root is never a candidate, and a repository inside a repository is one candidate (the outermost wins);
  * a CAE-like tree (300 look-alike runs, 3 embedded repositories, a kedro project) reads as 3 lines, not 300, and every
    line's count matches the walk rows;
  * look-alikes are ranked from a spread-out sample, and a capped ranking says how many folders it ranked;
  * no walk, an older walk, nothing found and a ranking that is not installed each say so (never a silent zero);
  * the listing is made when a walk keeps its rows, and Analysis's plan carries the section.
"""
from __future__ import annotations

import pytest

from resource_explorer import sub_resource_candidates as sc
from resource_explorer.registry import FileSystemEntity, ProjectRegistry

pytestmark = pytest.mark.usefixtures("signed_in_caller")


def _row(path: str, size: int = 10) -> dict:
    folder = path.rsplit("/", 1)[0] if "/" in path else ""
    return {"file_path": path, "folder_path": folder, "folder_depth": folder.count("/") + (1 if folder else 0),
            "size_bytes": size, "modified_at": "2026-12-01T00:00:00", "accessed_at": "", "owner_name": "", "group_name": "",
            "mode_octal": "", "world_readable": 0, "content_hash": "", "hash_state": "not_hashed"}


def _repo(at: str, n: int = 12) -> list[dict]:
    return [_row(f"{at}/pyproject.toml"), _row(f"{at}/README.md"), *[_row(f"{at}/src/m{i}.py") for i in range(n)]]


def cae_tree(runs: int = 300) -> list[dict]:
    """runs/run_0001..: the same layout each; tools/a, tools/b and vendor/c are code repositories (tools/a holds a nested
    one); pipe/ is a kedro project (it has a pyproject.toml too); plus loose documents."""
    rows = []
    for i in range(1, runs + 1):
        r = f"runs/run_{i:04d}"
        rows += [_row(f"{r}/input.inp"), *[_row(f"{r}/mesh/m{j}.vtk", 500) for j in range(6)],
                 *[_row(f"{r}/results/r{j}.h5", 2000) for j in range(4)]]
    rows += _repo("tools/a") + _repo("tools/a/third_party/nested") + _repo("tools/b") + _repo("vendor/c")
    rows += [_row("pipe/pyproject.toml"), _row("pipe/conf/base/catalog.yml"), _row("pipe/conf/base/parameters.yml"),
             *[_row(f"pipe/data/01_raw/d{i}.csv", 1000) for i in range(12)]]
    rows += [_row("README.md"), *[_row(f"docs/n{i}.md") for i in range(4)]]
    return rows


def fake_ranker(container_too: bool = False, calls: list | None = None):
    """A run's names (mesh/ and results/ side by side) look like "cae-run"; the folder of runs does too only when
    `container_too`. Everything else fits nothing."""
    from fs_layout_conformance.step import _pathlist

    def rank(listing, dirs):
        names = listing.read_text()
        if calls is not None:
            calls.append(names)
        if "mesh/" in names and "results/" in names and ("run_" not in names or container_too):
            return {"suggestions": [{"profile_id": "cae-run", "fit": "strong", "kind": "profile"}]}
        return {"suggestions": []}

    return rank, _pathlist


def by_signal(out: dict) -> dict[str, list[dict]]:
    got: dict[str, list[dict]] = {}
    for c in out["clusters"]:
        got.setdefault(c["evidence"].get("kind") or c["evidence"].get("profile_id"), []).append(c)
    return got


# ── the CAE-like tree ───────────────────────────────────────────────────────────────────────────────────────────────

def test_a_cae_like_tree_reads_as_three_lines_not_three_hundred():
    rows = cae_tree()
    out = sc.listing(rows, ranker=fake_ranker())
    assert [c["words"] for c in out["clusters"]] == [
        "300 sub-folders under runs/* share one layout (cae-run, strong, 5 of 300 ranked)",
        "3 sub-folders look like code repositories (pyproject.toml)",
        "pipe looks like a kedro project (conf/base, pyproject.toml)",
    ]
    g = by_signal(out)
    runs = g["cae-run"][0]
    assert runs["pattern"] == "runs/*" and runs["count"] == 300 and len(runs["examples"]) == 5
    assert runs["examples"][0] == "runs/run_0001" and runs["examples"][-1] == "runs/run_0300", "spread, not the first 5"
    assert g["code repositories"][0]["members"] == ["tools/a", "tools/b", "vendor/c"]
    assert out["candidates"] == 304 and out["words"] == "304 folders that may be resources of their own"


def test_every_count_matches_the_walk_rows():
    rows = cae_tree()
    out = sc.listing(rows, ranker=fake_ranker())
    folders_with_runs = {r["file_path"].split("/")[1] for r in rows if r["file_path"].startswith("runs/")}
    assert by_signal(out)["cae-run"][0]["count"] == len(folders_with_runs)
    pyprojects = {r["folder_path"] for r in rows if r["file_path"].endswith("/pyproject.toml")}
    # five pyproject.toml folders: tools/a, its nested one, tools/b, vendor/c, and pipe (called a kedro project)
    assert len(pyprojects) == 5 and by_signal(out)["code repositories"][0]["count"] == 3


def test_look_alikes_are_ranked_from_a_sample_and_the_folder_holding_them_is_not_a_candidate():
    calls: list = []
    out = sc.listing(cae_tree(), ranker=fake_ranker(container_too=True, calls=calls))
    assert by_signal(out)["cae-run"][0]["pattern"] == "runs/*", "runs/ holds look-alikes, it is not one itself"
    assert out["layouts"]["ranked"] < 20, out["layouts"]
    assert not out["layouts"]["capped"] and out["layouts"]["words"] == ""


def test_markers_never_make_the_root_a_candidate():
    rows = [_row("pyproject.toml"), _row("conf/base/catalog.yml"), *[_row(f"src/m{i}.py") for i in range(30)]]
    out = sc.listing(rows, ranker=fake_ranker())
    assert out["clusters"] == [] and out["words"] == sc.NOTHING


def test_a_repository_inside_a_repository_is_one_candidate():
    rows = _repo("lib") + _repo("lib/vendored/inner") + _repo("lib/packages/x")
    out = sc.listing(rows, ranker=fake_ranker())
    assert [c["words"] for c in out["clusters"]] == ["lib looks like a code repository (pyproject.toml)"]


def test_a_git_file_is_a_marker_and_the_kinds_come_from_the_config():
    rows = [_row("mod/.git"), _row("mod/main.go"), _row("pkg/datapackage.json"), _row("pkg/data.csv"),
            _row("scan/dataset_description.json"), _row("scan/sub-01/anat.nii")]
    words = sorted(c["words"] for c in sc.listing(rows, ranker=fake_ranker())["clusters"])
    assert words == ["mod looks like a code repository (.git)", "pkg looks like a data package (datapackage.json)",
                     "scan looks like a BIDS dataset (dataset_description.json)"]
    ms, _kinds = sc.markers()
    assert {m["name"] for m in ms} >= {".git", "pyproject.toml", "setup.py", "package.json", "pom.xml", "build.gradle",
                                       "go.mod", "Cargo.toml", "kedro.yml", "conf/base", "datapackage.json",
                                       "dataset_description.json"}


def test_a_capped_ranking_says_how_many_folders_it_ranked():
    rows = [r for i in range(30) for r in [*[_row(f"f{i:02d}/x{j}.txt") for j in range(12)]]]
    out = sc.listing(rows, ranker=fake_ranker(), cap=7)
    lay = out["layouts"]
    assert lay["capped"] and lay["ranked"] == 7 and lay["eligible"] == 30
    assert lay["words"] == "ranked 7 of 30 folders, largest first; the rest were not ranked"


def test_a_forty_folder_file_system_with_nothing_alike_lists_nothing():
    """Shaped like the 40-folder file system of the first-view gate: mixed folders, no markers, no one layout."""
    rows = [_row(f"area{i:02d}/{kind}{j}.{ext}") for i, (kind, ext) in enumerate([("doc", "md"), ("img", "png"),
            ("tab", "csv"), ("note", "txt")] * 10) for j in range(15)]
    out = sc.listing(rows, ranker=fake_ranker())
    assert out["clusters"] == [] and out["words"] == sc.NOTHING
    assert out["layouts"]["ranked"] == 40 + 5, "the 40 folders, and one sample of five as a group"


def test_without_the_ranking_the_markers_are_still_listed_and_layouts_say_why_not(monkeypatch):
    monkeypatch.setattr(sc, "_ranker", lambda: None)
    out = sc.listing(cae_tree(runs=10))
    assert out["layouts"]["state"] == "not_here" and out["layouts"]["words"] == sc.NOT_HERE
    assert {c["signal"] for c in out["clusters"]} == {"marker"}


# ── kept, read back, and shown ──────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def reg(tmp_path):
    r = ProjectRegistry(db_path=str(tmp_path / "p0.db"))
    r.register_filesystem(FileSystemEntity(slug="cae", display_name="CAE", local_mount_point=str(tmp_path)))
    return r


def test_no_walk_is_said_and_never_a_zero(reg):
    assert sc.run(reg, "cae") is None
    s = sc.section(reg, "cae")
    assert s["state"] == "no_walk" and s["words"] == sc.NO_WALK and s["lines"] == []
    assert sc.hint(reg, "cae") is None


def test_a_walk_keeping_its_rows_lists_them_and_analysis_shows_five_then_more(reg, monkeypatch):
    from resource_explorer.surveyors.filesystem import walk_extensions as we

    monkeypatch.setattr(sc, "_ranker", lambda: fake_ranker())
    rows = cae_tree(runs=40)
    for i in range(6):                                         # six more kinds of place, so there are more than five lines
        rows += _repo(f"shelf{i}/repo")
        rows += [_row(f"shelf{i}/repo/package.json")] if i % 2 else []
    fs = reg.get_filesystem("cae")
    we.attach_extensions(fs, reg, {"surveyed_at": "2026-12-14T10:00:00", "walk_files": rows,
                                   "walk_content_work": {"hash": False, "heads": False}})
    s = sc.section(reg, "cae")
    assert s["state"] == "listed" and s["heading"] == "Folders that may be resources of their own"
    assert s["lines"][0]["words"].startswith("40 sub-folders under runs/* share one layout")
    assert len(s["lines"]) <= sc.SHOWN
    assert sc.hint(reg, "cae") == {"words": s["words"], "stage": "analysis"}
    plan_rows = __import__("resource_explorer.filesystem_stage_surveys", fromlist=["plan"]).plan(reg, "cae", None)
    analysis = next(r for r in plan_rows["stages"] if r["stage"] == "analysis")
    assert analysis["sub_resources"]["state"] == "listed"
    discovery = next(r for r in plan_rows["stages"] if r["stage"] == "discovery")
    assert discovery["sub_resources_hint"] == {"words": s["words"], "stage": "analysis"}, "Discovery's one line"


def test_an_older_walk_s_list_is_not_shown_as_the_newest(reg, monkeypatch):
    monkeypatch.setattr(sc, "_ranker", lambda: fake_ranker())
    reg.add_filesystem_walk_files("cae", "2026-12-13T09:00:00", _repo("old"), led_by="re")
    sc.run(reg, "cae")
    assert sc.section(reg, "cae")["state"] == "listed"
    reg.add_filesystem_walk_files("cae", "2026-12-14T09:00:00", _repo("new"), led_by="re")
    s = sc.section(reg, "cae")
    assert s["state"] == "not_yet" and s["words"] == sc.NOT_YET


def test_a_failed_listing_leaves_the_walk_standing(reg, monkeypatch):
    from resource_explorer.surveyors.filesystem import walk_extensions as we

    def boom(*a, **k):
        raise RuntimeError("ranking fell over")

    monkeypatch.setattr(sc, "run", boom)
    fs = reg.get_filesystem("cae")
    sd = we.attach_extensions(fs, reg, {"surveyed_at": "2026-12-14T11:00:00", "walk_files": _repo("x"),
                                        "walk_content_work": {"hash": False, "heads": False}})
    assert sd["walk_extensions"]["rows_kept"]["error"] == ""
    assert sc.section(reg, "cae")["state"] == "not_yet"
