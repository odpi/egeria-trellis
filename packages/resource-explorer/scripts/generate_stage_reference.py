"""Generate the stage reference page, `docs/survey-stages.md`, from the analysis catalog (T71-3a).

    uv run python packages/resource-explorer/scripts/generate_stage_reference.py

`--check` writes nothing and exits 1 when the committed page differs from what would be generated. The page is the catalog
(`analysis_catalog.yaml` with the installed steps merged in) rendered by `resource_explorer.stage_reference.render`; the
steps' package must be installed where this runs, as for `generate_external_step_entries.py`.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
PAGE = REPO / "docs" / "survey-stages.md"


def render_page() -> str:
    from resource_explorer import stage_reference
    from resource_explorer.surveyors.analysis_catalog_reader import _load

    return stage_reference.render(_load()).rstrip("\n") + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true", help="write nothing; exit 1 when the committed page is stale")
    args = ap.parse_args(argv)
    want = render_page()
    stale = not PAGE.exists() or PAGE.read_text() != want
    if args.check:
        if stale:
            print(f"stale: {PAGE.relative_to(REPO)}")
        return 1 if stale else 0
    if stale:
        PAGE.write_text(want)
        print(f"wrote {PAGE.relative_to(REPO)}")
    else:
        print("nothing to write: the page is current")
    return 0


if __name__ == "__main__":
    sys.exit(main())
