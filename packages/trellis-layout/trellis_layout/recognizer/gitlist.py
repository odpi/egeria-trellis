"""trellis-layout shim: the commit lister is ``pyegeria.layout.paths.list_commit`` (pyegeria 6.3.11 and later).

    python gitlist.py REPO COMMIT OUT.tsv
"""
import sys

from pyegeria.layout.paths import list_commit

__all__ = ["list_commit", "main"]


def main(argv):
    if len(argv) != 4:
        sys.exit(__doc__)
    rows = list_commit(argv[1], argv[2])
    with open(argv[3], "w", encoding="utf-8", newline="\n", errors="surrogateescape") as fh:
        fh.writelines(f"{p}\t{s}\n" for p, s in rows)
    print(f"{len(rows)} files at {argv[2]} listed to {argv[3]}")


if __name__ == "__main__":
    main(sys.argv)
