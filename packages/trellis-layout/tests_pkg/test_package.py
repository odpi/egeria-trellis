"""trellis-layout as a package: it imports by its installed name, finds its bundled profiles, and matches PROVENANCE.md.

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
BUNDLED = sorted(p.stem for p in (TREE / "profiles").glob("*.yaml"))


def test_package_imports_no_submodule():
    code = ("import sys, trellis_layout; assert trellis_layout.__version__; "
            "print(sorted(m for m in sys.modules if m.startswith('trellis_layout.')))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "[]"


@pytest.mark.parametrize("module", ["recognize", "layout_profile", "grammar", "conformance", "drift", "config_drift",
                                    "configuration", "manifests"])
def test_recognizer_modules_import_by_package_name(module):
    m = importlib.import_module(f"trellis_layout.recognizer.{module}")
    assert m.__name__ == f"trellis_layout.recognizer.{module}"


def test_shipped_dir_is_the_bundled_profiles():
    from trellis_layout.recognizer import layout_profile
    assert layout_profile.SHIPPED_DIR == TREE / "profiles"
    assert layout_profile.SHIPPED_DIR.is_dir()


def test_twelve_profiles_are_bundled():
    # profiles/ holds the 12 built-in profiles (11 copied, lakehouse-partitions new in trellis, D-LP-3); profiles/samples/ holds an example
    # user overlay, which is not one.
    assert len(BUNDLED) == 12, BUNDLED


@pytest.mark.parametrize("profile_id", BUNDLED)
def test_every_bundled_profile_loads(profile_id):
    from trellis_layout.recognizer import layout_profile
    p = layout_profile.load_profile(profile_id, layout_profile.SHIPPED_DIR)
    assert p.profile_id == profile_id and p.version


def test_the_tree_matches_provenance():
    out = subprocess.run([sys.executable, "-I", "-B", str(PACKAGE_DIR / "scripts" / "verify_provenance.py"),
                          str(PACKAGE_DIR)], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stdout + out.stderr
