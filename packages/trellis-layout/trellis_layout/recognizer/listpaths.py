"""trellis-layout shim: the path lister is ``pyegeria.layout.paths`` (pyegeria 6.3.11 and later).

    python -m trellis_layout.recognizer.listpaths ROOT OUT.tsv
    python -m trellis_layout.recognizer.listpaths --entries ROOT OUT.tsv
"""
import sys

from pyegeria.layout.paths import list_entries as walk_entries
from pyegeria.layout.paths import main, walk

__all__ = ["main", "walk", "walk_entries"]

if __name__ == "__main__":
    main(sys.argv)
