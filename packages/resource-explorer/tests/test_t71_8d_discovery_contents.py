"""T71-8d: Discovery answers "what is in here?" from the walk's names only (SYNTHETIC data only).

Pinned here:
  * Discovery has the step, a press, with its cost said from the code's own limits (it opens no file);
  * kinds of content are counted by extension, with the heaviest folders;
  * the notable sub-folders are the big top-level ones, and each is ranked as if it were the root;
  * the listing reads "3 sub-folders look like x; 1 like y", and a ranking that cannot run here says so;
  * the answer is kept and read back as Discovery's lines, and no walk is a refusal, never a zero;
  * the press queues like the other slow presses.
"""
from __future__ import annotations

import pytest

from resource_explorer import discovery_contents as dc
from resource_explorer.registry import FileSystemEntity, ProjectRegistry

pytestmark = pytest.mark.usefixtures("signed_in_caller")


def _row(path: str, size: int = 10) -> dict:
    folder = path.rsplit("/", 1)[0] if "/" in path else ""
    return {"file_path": path, "folder_path": folder, "folder_depth": folder.count("/") + (1 if folder else 0),
            "size_bytes": size, "modified_at": "2026-12-01T00:00:00", "accessed_at": "", "owner_name": "", "group_name": "",
            "mode_octal": "", "world_readable": 0, "content_hash": "", "hash_state": "not_hashed"}


def _tree() -> list[dict]:
    rows = []
    for repo in ("alpha", "beta", "gamma"):
        rows += [_row(f"{repo}/pyproject.toml"), *[_row(f"{repo}/src/m{i}.py") for i in range(24)]]
    rows += [_row("pipe/conf/base/catalog.yml"), *[_row(f"pipe/data/d{i}.csv", 1000) for i in range(24)]]
    rows += [_row("README.md"), _row("small/a.png")]
    return rows


def _fake_ranker():
    """Ranks a listing by the names in it: a pyproject.toml is a python-package, a conf/base is a kedro project."""
    from fs_layout_conformance.step import _pathlist

    def rank(listing, dirs):
        names = listing.read_text()
        if names.count("pyproject.toml") > 1:            # several packages side by side: no one layout
            return {"suggestions": []}
        if "conf/base/" in names:
            return {"suggestions": [{"profile_id": "kedro", "fit": "strong", "kind": "profile"}]}
        if "pyproject.toml\t" in names and names.count("pyproject.toml") == 1:
            return {"suggestions": [{"profile_id": "python-package", "fit": "strong", "kind": "profile"}]}
        return {"suggestions": []}

    return rank, _pathlist


@pytest.fixture
def reg(tmp_path):
    r = ProjectRegistry(db_path=str(tmp_path / "s8d.db"))
    r.register_filesystem(FileSystemEntity(slug="box", display_name="Box", local_mount_point=str(tmp_path)))
    return r


def test_discovery_has_the_step_and_says_its_cost_from_its_limits():
    from resource_explorer import filesystem_stage_surveys as st

    step = next(s for s in st.STEPS["discovery"] if s.id == "contents")
    assert (step.kind, step.press) == ("press", "discovery-contents")
    assert st._caps_words(step) == "reads the names and sizes in the newest file detail; opens no file"
    from resource_explorer.filesystem_press import WHAT

    assert WHAT["discovery-contents"] == "Kinds of content and layouts"


def test_kinds_of_content_by_extension_and_the_heaviest_folders():
    got = dc.kinds_of_content(_tree())
    kinds = {k["kind"]: k["files"] for k in got["kinds"]}
    assert kinds == {"data files": 24, "code": 75, "documents": 1, "media": 1, "other": 1}
    assert got["heaviest"][0]["folder"] == "pipe"


def test_notable_subfolders_are_the_big_top_level_ones():
    assert [f for f, _ in dc.notable_subfolders(_tree())] == ["alpha", "beta", "gamma", "pipe"]


def test_each_subfolder_is_ranked_as_its_own_root_and_said_as_a_listing():
    got = dc.recognise(_tree(), [], _fake_ranker())
    assert got["top"] is None, "three pyproject.toml files: the whole tree is no one package"
    assert {s["folder"]: (s["best"] or {}).get("profile_id") for s in got["subfolders"]} == {
        "alpha": "python-package", "beta": "python-package", "gamma": "python-package", "pipe": "kedro"}
    assert got["words"] == ("the top folder: no layout recognised; 3 sub-folders match the layout \"python-package\"; "
                            "1 matches \"kedro\"")


def test_small_subfolders_are_named_with_the_limit_that_left_them_out():
    rows = [{"file_path": f"{f}/n{i}.csv", "size_bytes": 1} for f in ("a", "b", "c", "d") for i in range(12)]
    got = dc.recognise(rows, [], _fake_ranker())
    assert got["subfolders"] == []
    assert got["words"].endswith("4 sub-folders not compared here, each under 20 files (a, b, c and 1 more)")
    one = dc.recognise(rows[:12], [], _fake_ranker())
    assert one["words"].endswith("1 sub-folder not compared here, under 20 files (a)")
    assert dc.recognise([{"file_path": "n.csv", "size_bytes": 1}], [], _fake_ranker())["words"].endswith("; no sub-folders")


def test_a_layout_is_said_to_be_a_layout():
    assert dc.layout_words({"profile_id": "lab-runs", "fit": "strong"}, []).startswith(
        'the top folder matches the layout "lab-runs" (strong match)')
    assert dc.layout_name({"profile_id": "lab-runs", "fit": "some"}) == 'the layout "lab-runs" (partial match)'


def test_a_ranking_that_cannot_run_here_says_so(monkeypatch):
    monkeypatch.setattr(dc, "_ranker", lambda: None)
    got = dc.recognise(_tree(), [])
    assert got["state"] == "not_here" and got["words"] == dc.NOT_HERE


def test_the_answer_is_kept_and_read_back_as_discoverys_lines(reg):
    reg.add_filesystem_walk_files("box", "2026-12-13T10:00:00", _tree())
    out = dc.run(reg, "box", ranker=_fake_ranker())
    assert out["files"] == len(_tree())
    lines = dc.lines(reg, "box")
    assert lines[0].startswith("kinds of content: 102 files (24 data files, 75 code, 1 document, 1 media, 1 other)")
    assert lines[1].startswith("heaviest folders: pipe (")
    assert lines[2] == "layouts: " + out["layouts"]["words"]


def test_no_walk_is_a_refusal_and_the_line_says_what_is_needed(reg):
    with pytest.raises(dc.NothingToRead):
        dc.run(reg, "box", ranker=_fake_ranker())
    assert dc.lines(reg, "box")[0] == "kinds of content and layouts: not looked at yet: detail every file first"


def test_the_press_is_offered_only_when_the_server_would_run_it(reg):
    """#1245 review: the card's press and the server read the same thing (a walk that kept per-file rows), so the press
    is never offered and then refused. The view says so for the card; the plan gives the "not looked at yet" line its
    own press only while the step has not run and can run."""
    from resource_explorer import file_reach
    from resource_explorer import filesystem_stage_surveys as st
    from resource_explorer.folder_survey_view import folder_survey_view

    def disc():
        fork = file_reach.fork_for(reg, reg.get_filesystem("box"))
        return next(s for s in st.plan(reg, "box", fork)["stages"] if s["stage"] == "discovery")

    assert dc.ready(reg, "box") is False
    assert folder_survey_view(reg, "box")["discovery_contents"] == {"ready": False, "at": ""}
    assert disc()["contents_press"] == ""
    reg.add_filesystem_walk_files("box", "2026-12-13T10:00:00", _tree())
    assert dc.ready(reg, "box") is True
    assert folder_survey_view(reg, "box")["discovery_contents"] == {"ready": True, "at": ""}
    assert disc()["contents"] == ["kinds of content and layouts: not looked at yet"]
    assert disc()["contents_press"] == "discovery-contents"
    dc.run(reg, "box", ranker=_fake_ranker())
    assert folder_survey_view(reg, "box")["discovery_contents"]["at"], "the row says when it was looked at"
    assert disc()["contents_press"] == "", "once it has run, the card's own press runs it again"


def test_a_failed_read_of_the_kinds_of_content_is_one_row_not_the_whole_card(reg, monkeypatch):
    from resource_explorer.folder_survey_view import folder_survey_view

    monkeypatch.setattr(dc, "view", lambda *a: (_ for _ in ()).throw(OSError("gone")))
    got = folder_survey_view(reg, "box")
    assert got["discovery_contents"]["error"] == "could not read the kinds of content: OSError: gone"
    assert got["stage_surveys"]["stages"], "the rest of the card is there"


def test_the_discovery_plan_carries_the_lines(reg):
    from resource_explorer import file_reach
    from resource_explorer import filesystem_stage_surveys as st

    reg.add_filesystem_walk_files("box", "2026-12-13T10:00:00", _tree())
    dc.run(reg, "box", ranker=_fake_ranker())
    fork = file_reach.fork_for(reg, reg.get_filesystem("box"))
    disc = next(s for s in st.plan(reg, "box", fork)["stages"] if s["stage"] == "discovery")
    assert disc["contents"][0].startswith("kinds of content: ")
    assert "contents" in [s["id"] for s in disc["steps"]]


def test_the_press_queues_like_the_other_slow_presses(reg, monkeypatch):
    import json

    from fastapi.testclient import TestClient

    from resource_explorer.auth import create_access_token
    from resource_explorer.web.app import app
    from tests.zone_fakes import open_access

    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **k: setattr(self, "__dict__", reg.__dict__) or None)
    open_access(monkeypatch, caller_if_none="s8d-tester")
    monkeypatch.setattr("resource_explorer.run_queue.consumes_kind_here", lambda kind: True)
    headers = {"Authorization": "Bearer " + create_access_token(user_id="s8d-tester", egeria_token="tok-test-caller")}
    out = TestClient(app).post("/api/filesystems/box/discovery-contents", headers=headers, json={"queued": True}).json()
    assert out["status"] == "started"
    target = json.loads(reg.list_runs(kind="filesystem_press_run")[0]["target"])
    assert target["press"] == "discovery-contents"
