"""trellis-layout as a package: a shim over pyegeria.layout (pyegeria 6.3.11 and later), plus trellis's own profiles.

These run without the upstream conftest.py, so nothing here puts trellis_layout/ itself on sys.path: an import that
works below works for Resource Explorer and for a notebook that pip-installs the package.
"""
import importlib
import subprocess
import sys
from pathlib import Path

import pytest

PACKAGE_DIR = Path(__file__).resolve().parent.parent
TREE = PACKAGE_DIR / "trellis_layout"
SHIMS = {"recognize": "recognize", "layout_profile": "profiles", "grammar": "grammar", "conformance": "findings", "drift": "drift",
         "configuration": "configuration", "manifests": "manifests", "suggest": "suggest"}


def test_package_imports_no_submodule():
    code = ("import sys, trellis_layout; assert trellis_layout.__version__; "
            "print(sorted(m for m in sys.modules if m.startswith('trellis_layout.')))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, check=False)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "[]"


@pytest.mark.parametrize("module,target", sorted(SHIMS.items()))
def test_each_old_module_is_pyegerias_own(module, target):
    m = importlib.import_module(f"trellis_layout.recognizer.{module}")
    assert m is importlib.import_module(f"pyegeria.layout.{target}")


def test_the_folded_and_split_modules_keep_their_old_names():
    from pyegeria.layout import drift, paths
    from trellis_layout.recognizer import config_drift, gitlist, listpaths
    assert config_drift.compare is drift.config_compare and config_drift.headline is drift.config_headline
    assert config_drift.config_change is drift.config_change and config_drift.configuration is drift.configuration_record
    assert listpaths.walk is paths.walk and listpaths.walk_entries is paths.list_entries
    assert gitlist.list_commit is paths.list_commit


def test_shipped_dir_is_pyegerias_and_its_profiles_load():
    from pyegeria.layout.profiles import SHIPPED_DIR
    from trellis_layout.recognizer import layout_profile
    assert layout_profile.SHIPPED_DIR == SHIPPED_DIR and SHIPPED_DIR.is_dir()
    entries = layout_profile.shipped_profiles()
    assert entries and all(e.ok for e in entries), [(e.profile_id, e.error) for e in entries if not e.ok]
    ids = {e.profile_id for e in entries}
    # Every file is listed, however many pyegeria ships; ectd-submission came with 6.3.19, this package's floor.
    assert len(ids) == len(entries) == len(list(SHIPPED_DIR.glob("*.yaml"))) and "ectd-submission" in ids, sorted(ids)
    assert not list((TREE / "profiles").glob("*.yaml")), "no second copy of the shipped profiles in trellis"


def test_trellis_profiles_load_from_their_own_folder_with_no_clash():
    import trellis_layout
    from trellis_layout.recognizer import layout_profile
    assert trellis_layout.TRELLIS_PROFILES_DIR == TREE / "trellis_profiles"
    mine = [e for e in layout_profile.available_profiles([trellis_layout.TRELLIS_PROFILES_DIR]) if e.source == "user"]
    assert sorted(e.profile_id for e in mine) == ["trellis-workspace", "trellis-worktree-copies"]
    assert all(e.ok for e in mine), [(e.profile_id, e.error) for e in mine]
    ws = layout_profile.load_profile("trellis-workspace", search_dirs=[trellis_layout.TRELLIS_PROFILES_DIR])
    assert [pid for pid, _ in ws.composed_of] == ["trellis-workspace", "generic-relevance", "trellis-worktree-copies",
                                                  "worktree-copies", "workspace-runtime-data"]


def test_trellis_workspace_hides_this_workspaces_worktrees_and_egeria_workspace_does_not(tmp_path):
    import trellis_layout
    from trellis_layout.recognizer.layout_profile import load_profile
    from trellis_layout.recognizer.recognize import Recognizer

    rows = ["ews-a/.git", "ews-a/x.py", "trellis-wt1/.git", "trellis-wt1/y.py", "repo-vocab3/.git", "repo-vocab3/z.py",
            "wt-b/.git", "wt-b/w.py", "keep/k.py"]
    listing = tmp_path / "paths.tsv"
    listing.write_text("".join(f"{p}\t1\n" for p in sorted(rows)), encoding="utf-8")

    def hidden(profile, out):
        Recognizer(profile).run(listing, tmp_path / out)
        import json
        found = [json.loads(x) for x in (tmp_path / out / "findings.jsonl").read_text(encoding="utf-8").splitlines()]
        return {f["path"] for f in found if f.get("role") == "worktree-copy" and f.get("relevance") == "hidden"}

    trellis = load_profile("trellis-workspace", search_dirs=[trellis_layout.TRELLIS_PROFILES_DIR])
    assert hidden(trellis, "t") == {"ews-a", "trellis-wt1", "repo-vocab3", "wt-b"}
    assert hidden(load_profile("egeria-workspace"), "e") == {"wt-b"}


@pytest.mark.parametrize("module", ["recognize", "conformance", "drift", "config_drift"])
def test_the_old_command_lines_still_run(module):
    out = subprocess.run([sys.executable, "-m", f"trellis_layout.recognizer.{module}", "--help"], capture_output=True, text=True,
                         timeout=60, check=False)
    assert out.returncode == 0, out.stderr
    assert "usage" in out.stdout.lower()


def test_listpaths_still_runs(tmp_path):
    (tmp_path / "t").mkdir()
    (tmp_path / "t" / "a.txt").write_text("x")
    out = subprocess.run([sys.executable, "-m", "trellis_layout.recognizer.listpaths", str(tmp_path / "t"), str(tmp_path / "o.tsv")],
                         capture_output=True, text=True, timeout=60, check=False)
    assert out.returncode == 0, out.stderr
    assert (tmp_path / "o.tsv").read_text() == "a.txt\t1\n"
