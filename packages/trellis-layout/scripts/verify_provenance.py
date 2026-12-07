"""Check packages/trellis-layout/trellis_layout/ against PROVENANCE.md. Standard library only.

For every row of PROVENANCE.md's file table:
  - the file exists and its sha256 equals the row's "sha256 in trellis";
  - a "copied" row has equal upstream and trellis sha256 (byte-identical to upstream);
  - a "modified in trellis" row has different upstream and trellis sha256;
  - a "new in trellis" row (a file trellis added, with no upstream) has "—" in both upstream columns, and the other rows have an upstream sha.
And no file exists under trellis_layout/ beyond the rows and __init__.py (caches excluded: __pycache__, .pytest_cache).

Prints one line per problem and a summary; exits 0 when there is none, 1 otherwise.
Usage: python scripts/verify_provenance.py [PACKAGE_DIR]   (default: this script's package)
"""
from __future__ import annotations

import hashlib
import re
import sys
from pathlib import Path

UP = r"(?:`([0-9a-f]{40})`|(—))"
ROW = re.compile(r"^\| `([^`]+)` \| " + UP + r" \| (?:`([0-9a-f]{64})`|(—)) \| `([0-9a-f]{64})` \| (copied|modified in trellis|new in trellis) \|$")
NEW_IN_TRELLIS = {"__init__.py"}
CACHE_PARTS = {"__pycache__", ".pytest_cache"}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check(package_dir: Path) -> tuple[list[str], dict]:
    tree = package_dir / "trellis_layout"
    rows = {}
    problems = []
    for line in (package_dir / "PROVENANCE.md").read_text(encoding="utf-8").splitlines():
        m = ROW.match(line)
        if m:
            rel, blob, no_blob, up, no_up, here, status = m.groups()
            if rel in rows:
                problems.append(f"{rel}: listed twice")
            if status == "new in trellis" and not (no_blob and no_up):
                problems.append(f"{rel}: marked new in trellis but has an upstream sha (both upstream columns must be —)")
            if status != "new in trellis" and not (blob and up):
                problems.append(f"{rel}: marked {status} but an upstream column is —")
            rows[rel] = (up, here, status)
    if not rows:
        return ["PROVENANCE.md has no file rows"], {}
    for rel, (up, here, status) in sorted(rows.items()):
        f = tree / rel
        if not f.is_file():
            problems.append(f"{rel}: missing")
            continue
        actual = sha256(f)
        if actual != here:
            problems.append(f"{rel}: sha256 {actual} is not the recorded {here}")
        if status == "copied" and up != here:
            problems.append(f"{rel}: marked copied but its upstream and trellis sha256 differ")
        if status == "modified in trellis" and up == here:
            problems.append(f"{rel}: marked modified but its upstream and trellis sha256 are equal")
    for f in sorted(tree.rglob("*")):
        rel = f.relative_to(tree).as_posix()
        if f.is_file() and not CACHE_PARTS.intersection(f.relative_to(tree).parts) \
                and rel not in rows and rel not in NEW_IN_TRELLIS:
            problems.append(f"{rel}: not in PROVENANCE.md")
    counts = {"rows": len(rows), "copied": sum(r[2] == "copied" for r in rows.values()),
              "modified": sum(r[2] == "modified in trellis" for r in rows.values()),
              "new": sum(r[2] == "new in trellis" for r in rows.values()),
              "modified_paths": sorted(rel for rel, r in rows.items() if r[2] == "modified in trellis")}
    return problems, counts


def main(argv: list[str]) -> int:
    package_dir = Path(argv[1]).resolve() if len(argv) > 1 else Path(__file__).resolve().parent.parent
    problems, counts = check(package_dir)
    for p in problems:
        print(f"FAIL {p}")
    for rel in counts.get("modified_paths", []):
        print(f"modified in trellis: {rel}")
    print(f"{counts.get('rows', 0)} rows: {counts.get('copied', 0)} copied byte-identical, "
          f"{counts.get('modified', 0)} modified in trellis, {counts.get('new', 0)} new in trellis; {len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
