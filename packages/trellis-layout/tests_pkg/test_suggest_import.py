"""The profile suggester imports by the package name, as Resource Explorer and a pip-installed notebook import it.

Upstream's suggest.py imported `recognizer` as a top-level package, which works only with trellis_layout/ itself on
sys.path (upstream's conftest.py puts it there). trellis changes those two imports to relative ones with a script
fallback, as the other recognizer modules have (PROVENANCE.md, "modified in trellis").
"""
import subprocess
import sys
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent.parent
TREE = PACKAGE_DIR / "trellis_layout"


def test_suggest_imports_by_package_name_in_a_clean_interpreter():
    # A fresh interpreter, so no earlier test or conftest has put trellis_layout/ on sys.path.
    code = ("import sys\n"
            "from trellis_layout.recognizer import suggest\n"
            "assert suggest.__name__ == 'trellis_layout.recognizer.suggest'\n"
            "assert suggest.mf.__name__ == 'trellis_layout.recognizer.manifests'\n"
            "assert 'recognizer' not in sys.modules, 'loaded a second, top-level copy'\n")
    out = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr


def test_suggest_runs_from_the_package_on_a_path_list(tmp_path):
    from trellis_layout.recognizer import layout_profile, suggest
    paths = tmp_path / "paths.tsv"
    paths.write_text("mkdocs.yml\t10\ndocs/index.md\t10\ndocs/guide.md\t10\n", encoding="utf-8")
    res = suggest.suggest(paths, layout_profile.SHIPPED_DIR)
    assert res["suggestions"], res
    assert all("profile_id" in s for s in res["suggestions"])


def test_suggest_still_runs_as_a_script():
    out = subprocess.run([sys.executable, "-I", "-B", str(TREE / "recognizer" / "suggest.py"), "--help"],
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
