"""RE layout L2: the `fs_layout_suggest` step (the names on the walk's rows, ranked by pyegeria.layout's suggest).

Synthetic trees only. The step reads its typed reads through a fake `inputs`; nothing here contacts Egeria and no file of
any tree is opened.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

# Workspace packages RE does not depend on (a host loads steps): their source roots go on sys.path, as for the
# conformance step's tests.
_STEPS = Path(__file__).resolve().parents[2] / "trellis-analytics" / "examples" / "steps"
for _pkg in ("fs_layout_conformance", "fs_layout_suggest"):
    _src = str(_STEPS / _pkg / "src")
    if _src not in sys.path:
        sys.path.insert(0, _src)

from fs_layout_suggest import step as S  # noqa: E402

SLUG = "lab"
CODE = ["pom.xml", "src/main/java/a/A.java", "src/main/java/a/B.java", "src/main/java/a/C.java", "README.md"]


class FakeOds:
    def __init__(self, paths=(), walk=True, capped=0, files=None, dirs=None):
        self.rows = [{"file_path": p, "size_bytes": 10} for p in paths]
        self.walk = walk
        self.capped = capped
        self.files = len(self.rows) if files is None else files
        self.read_rows = 0
        if dirs is not None:
            self.layout_profile_dirs = lambda: list(dirs)

    def filesystem_walk_runs(self, slug, limit=2):
        assert slug == SLUG
        return [{"run_id": "2026-12-01T10:00:00", "files": self.files, "capped": self.capped}] if self.walk else []

    def filesystem_walk_files(self, slug, run_id):
        self.read_rows += 1
        return list(self.rows)


def _run(ods):
    (r,) = S.run(SimpleNamespace(slug=SLUG, ods=ods))
    return r


def _sugg(r):
    return json.loads(r["value"]["Suggestions"])


@pytest.fixture(autouse=True)
def work_dir(tmp_path, monkeypatch):
    d = tmp_path / "work"
    d.mkdir()
    monkeypatch.setenv(S.WORK_DIR_ENV, str(d))
    return d


# ── the words of absence ───────────────────────────────────────────────────────────────────────────────────────

def test_no_walk_says_suggest_after_a_walk_and_reads_nothing():
    ods = FakeOds(walk=False)
    r = _run(ods)
    assert r["state"] == "not_established" and r["summary"] == "not measured · suggest after a walk: no walk yet"
    assert "value" not in r and ods.read_rows == 0


def test_a_walk_with_no_files_is_nothing_found():
    r = _run(FakeOds(paths=()))
    assert r["state"] == "nothing_found" and r["value"]["Files Walked"] == 0


def test_too_many_files_says_so_with_the_count_and_reads_no_rows():
    ods = FakeOds(paths=CODE, files=S.MAX_ROWS + 1)
    r = _run(ods)
    assert r["state"] == "not_established" and f"({S.MAX_ROWS + 1:,})" in r["summary"] and "too many files" in r["summary"]
    assert ods.read_rows == 0


def test_when_only_the_fallback_fits_it_says_no_profile_fits_and_never_calls_generic_a_fit():
    r = _run(FakeOds(paths=["notes.txt", "plan.txt", "x.dat"]))
    assert r["state"] == "nothing_found" and r["summary"] == S.NOTHING_FITS
    assert _sugg(r) == [] and r["value"]["Profiles Suggested"] == 0
    fb = json.loads(r["value"]["Fallback"])
    assert fb["profile_id"] == S.GENERIC and fb["words"] == S.NOTHING_FITS


# ── what is suggested ─────────────────────────────────────────────────────────────────────────────────────────────

def test_a_code_tree_is_suggested_with_reasons_a_fit_word_and_what_one_click_chooses():
    r = _run(FakeOds(paths=CODE))
    assert r["state"] == "measured" and r["summary"].startswith("suggested from names: ")
    s = _sugg(r)
    assert 1 <= len(s) <= S.TOP and r["value"]["Profiles Suggested"] == len(s)
    ids = [x["profile_id"] for x in s]
    assert "code-repo-conventions" in ids and S.GENERIC not in ids
    for x in s:
        assert x["reasons"] and x["fit"] in ("strong", "some", "weak") and x["choose"] == [x["profile_id"]]
        assert x["score"] > 0.05 and x["source"] == "shipped"
    assert r["value"]["Words"] == S.SUGGESTED_FROM_NAMES and "detected" not in json.dumps(r)


def test_a_composition_is_offered_as_suggest_gives_it_and_chooses_both_parts():
    r = _run(FakeOds(paths=CODE + ["docs/mkdocs.yml", "docs/index.md"]))
    s = _sugg(r)
    comp = [x for x in s if x["kind"] == "composition"]
    assert comp and comp[0]["profile_id"] == "code-repo-conventions,docs-site"
    assert comp[0]["choose"] == ["code-repo-conventions", "docs-site"] and comp[0]["reasons"]
    assert s[0]["kind"] == "composition", "suggest places the composition first"


def test_building_blocks_are_never_offered():
    from trellis_layout.recognizer.suggest import suggest

    r = _run(FakeOds(paths=CODE + ["docs/mkdocs.yml"]))
    listing = Path(os.environ[S.WORK_DIR_ENV]) / "x.tsv"
    listing.write_text("".join(f"{p}\t1\n" for p in sorted(CODE)), encoding="utf-8")
    blocks = {b["profile_id"] for b in suggest(listing)["building_blocks"]}
    assert blocks and not blocks & {x["profile_id"] for x in _sugg(r)}


def test_the_same_names_give_the_same_suggestions():
    a, b = _run(FakeOds(paths=CODE)), _run(FakeOds(paths=CODE))
    assert a["value"]["Suggestions"] == b["value"]["Suggestions"]


def test_fit_words():
    assert [S.fit_word(x) for x in (0.9, 0.6, 0.45, 0.3, 0.1)] == ["strong", "strong", "some", "some", "weak"]


def test_the_work_folder_is_removed_and_a_stale_one_swept(work_dir):
    stale = work_dir / f"{S.WORK_PREFIX}old"
    stale.mkdir()
    old = time.time() - S.STALE_AFTER_SECONDS - 10
    os.utime(stale, (old, old))
    keep = work_dir / "someone-elses"
    keep.mkdir()
    os.utime(keep, (old, old))
    _run(FakeOds(paths=CODE))
    assert sorted(p.name for p in work_dir.iterdir()) == ["someone-elses"]


# ── profiles that are not pyegeria's shipped ones ────────────────────────────────────────────────────────────────

SAMPLE_OWN = """profile_id: {pid}
version: 0.1.0
status: proposed
applies_to: code-repo
extends: [code-repo-conventions]
roles: [component]
relevance: {{primary: [component], supporting: [], hidden: []}}
rules: []
"""


@pytest.fixture
def own_dirs(tmp_path):
    import trellis_layout

    mine = tmp_path / "mine"
    mine.mkdir()
    (mine / "my-conventions.yaml").write_text(SAMPLE_OWN.format(pid="my-conventions"), encoding="utf-8")
    (mine / "broken.yaml").write_text("profile_id: broken\nversion: 0.1.0\n", encoding="utf-8")
    return [str(trellis_layout.TRELLIS_PROFILES_DIR), str(mine)]


def test_without_search_dirs_in_pyegeria_your_own_profiles_are_not_suggested_yet_and_named(own_dirs, monkeypatch):
    monkeypatch.setattr(S, "takes_search_dirs", lambda fn: False)
    r = _run(FakeOds(paths=CODE, dirs=own_dirs))
    assert r["value"]["Own Profiles Ranked"] == "no"
    not_yet = json.loads(r["value"]["Not Suggested Yet"])
    assert not_yet["yours"] == ["my-conventions"] and set(not_yet["trellis"]) >= {"trellis-workspace", "trellis-worktree-copies"}
    assert all(x["source"] == "shipped" for x in _sugg(r))
    gone = {x["profile_id"]: x for x in json.loads(r["value"]["Not Loaded"])}
    assert gone["broken"]["source"] == "yours" and gone["broken"]["reason"], "a file that does not load is named, not dropped"


def test_with_search_dirs_in_pyegeria_your_own_profile_is_ranked_and_marked_yours(own_dirs, monkeypatch):
    """pyegeria's own ranking of a user profile is odpi/egeria-python#669's (tested there). Here: when suggest takes
    search_dirs, the step passes the host's folders and marks what comes back."""
    import trellis_layout.recognizer.suggest as sg

    real = sg.suggest
    seen = {}

    def with_dirs(pathlist, profiles_dir=None, top=3, profiles=None, *, search_dirs=()):
        seen["dirs"] = list(search_dirs)
        res = real(pathlist, top=top)
        parent = next(r for r in res["suggestions"] if r["profile_id"] == "code-repo-conventions")
        res["suggestions"].insert(0, {**parent, "profile_id": "my-conventions", "source": "user"})
        res["top"] = ["my-conventions"] + res["top"]
        res["not_loaded"] = [{"profile_id": "broken", "source": "user", "path": "x", "error": "missing fields"}]
        return res

    monkeypatch.setattr(sg, "suggest", with_dirs)
    r = _run(FakeOds(paths=CODE, dirs=own_dirs))
    assert seen["dirs"] == own_dirs and r["value"]["Own Profiles Ranked"] == "yes"
    assert json.loads(r["value"]["Not Suggested Yet"]) == {}
    top = _sugg(r)[0]
    assert top["profile_id"] == "my-conventions" and top["source"] == "yours" and top["choose"] == ["my-conventions"]


def test_the_installed_pyegeria_is_detected_by_signature_not_version():
    def old(pathlist, profiles_dir=None, top=3, profiles=None):
        return None

    def new(pathlist, profiles_dir=None, top=3, profiles=None, *, search_dirs=()):
        return None

    assert not S.takes_search_dirs(old) and S.takes_search_dirs(new)
