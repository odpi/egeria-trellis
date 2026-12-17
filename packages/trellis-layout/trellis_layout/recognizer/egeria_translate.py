"""Translate a layout profile's conformance part into Egeria's directory-layout template, by the profile's name or path.

The translation is pyegeria's (`pyegeria.layout.translate`, 6.3.13 and later, which says what a template can and cannot
hold). This module finds the profile and what it extends, and keeps the command line:
`python -m trellis_layout.recognizer.egeria_translate <profile>`.

A profile with no conformance part translates to an empty template, which is not published: an empty Egeria layout
scores 100%, which would read as "conforms".
"""

from __future__ import annotations

from pathlib import Path

import yaml
from pyegeria.core.directory_layout import LayoutTemplateError
from pyegeria.layout.translate import Translation, profile_to_template

from .layout_profile import SHIPPED_DIR, load_profile

__all__ = ["Translation", "TranslationError", "main", "translate"]


class TranslationError(ValueError):
    """The profile cannot be translated as it stands (not a partial translation: nothing is produced)."""


def _read(path: Path) -> dict:
    if not path.is_file():
        raise TranslationError(f"profile file not found: {path}")
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def translate(profile: str, profiles_dir: Path | str | None = None) -> Translation:
    """Translate a profile (an id in `profiles_dir`, the shipped profiles by default, or a path to its .yaml). What it
    extends is looked up beside it, then among the shipped profiles."""
    path = Path(profile)
    if path.suffix not in (".yaml", ".yml"):
        path = Path(profiles_dir or SHIPPED_DIR) / f"{profile}.yaml"
    doc = _read(path)
    load_profile(str(path))                                  # validates it, and what it extends
    extended: dict = {}
    todo = list(doc.get("extends") or [])
    while todo:
        pid = todo.pop(0)
        if pid not in extended:
            beside = path.parent / f"{pid}.yaml"
            extended[pid] = _read(beside if beside.is_file() else SHIPPED_DIR / f"{pid}.yaml")
            todo += extended[pid].get("extends") or []
    try:
        return profile_to_template(doc, extended)
    except LayoutTemplateError as exc:
        raise TranslationError(f"{doc.get('profile_id')}: {exc}") from exc


def main(argv=None) -> int:
    import argparse
    import sys

    ap = argparse.ArgumentParser(description="Write a layout profile's conformance part as an Egeria directory-layout template.")
    ap.add_argument("profile", help="a profile id (the shipped profiles) or a path to a profile .yaml")
    ap.add_argument("--profiles-dir", default=None)
    args = ap.parse_args(argv)
    try:
        t = translate(args.profile, args.profiles_dir)
    except TranslationError as exc:
        print(f"not translated: {exc}", file=sys.stderr)
        return 2
    sys.stdout.write(t.template)
    print(t.description(), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
