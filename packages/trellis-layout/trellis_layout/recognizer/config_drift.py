"""trellis-layout shim: configuration drift, folded into ``pyegeria.layout.drift`` (pyegeria 6.3.11 and later).

The old names stay: ``configuration`` (now ``configuration_record``), ``config_change``, ``compare`` (``config_compare``)
and ``headline`` (``config_headline``). ``python -m trellis_layout.recognizer.config_drift OLD NEW`` still works.
"""
import argparse
import json
import sys
from pathlib import Path

from pyegeria.layout.drift import config_change
from pyegeria.layout.drift import config_compare as compare
from pyegeria.layout.drift import config_headline as headline
from pyegeria.layout.drift import configuration_record as configuration

__all__ = ["compare", "config_change", "configuration", "headline", "main"]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Compare two surveys of the same tree: a configuration change, or finding drift.")
    ap.add_argument("old", type=Path)
    ap.add_argument("new", type=Path)
    a = ap.parse_args(argv)
    d = compare(a.old, a.new)
    print(headline(d))
    print(json.dumps(d, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
