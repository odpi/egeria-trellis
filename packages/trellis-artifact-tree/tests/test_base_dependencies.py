"""A module-level import of another trellis package must be a base dependency: the package's __init__ imports its modules, so
a plain `pip install trellis-artifact-tree` (no extras) has to be able to import it. Names only: reads pyproject.toml and
this package's own source."""
import re
import tomllib
from pathlib import Path

PKG = Path(__file__).resolve().parents[1]
TOP_LEVEL = re.compile(r"^(?:from|import)\s+(trellis_[a-z_]+)", re.M)


def _base_dependencies():
    deps = tomllib.loads((PKG / "pyproject.toml").read_text(encoding="utf-8"))["project"]["dependencies"]
    return {re.split(r"[<>=!~;\[ ]", d, 1)[0].strip().lower().replace("_", "-") for d in deps}


def test_every_module_level_trellis_import_is_a_base_dependency():
    base = _base_dependencies()
    missing = {}
    for f in sorted((PKG / "trellis_artifact_tree").rglob("*.py")):
        for mod in TOP_LEVEL.findall(f.read_text(encoding="utf-8")):
            name = mod.replace("_", "-")
            if name != "trellis-artifact-tree" and name not in base:
                missing.setdefault(name, []).append(f.name)
    assert not missing, f"imported at module level but not a base dependency: {missing}"
