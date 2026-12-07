"""List the files under a directory as `repo-relative-path<TAB>size`, sorted. Names and sizes ONLY: no file is ever opened or read.

Symlinked files and symlinked directories are neither followed nor listed (the same walk the Phase 0 census used), so the count
equals the census's. For a git tree prefer `git ls-files` / `git archive --format=tar HEAD | tar -t` (never a dirty working tree);
this walker is for trees that are not git (egeria-v6, tr131-sample).

    python listpaths.py ROOT OUT.tsv
    python listpaths.py --entries ROOT OUT.tsv

`--entries` writes the parity path's input instead (recognizer/egeria_layout.py, as Egeria's layout check sees a folder): every entry,
dot entries included (the check skips them), a directory with a trailing `/` when nothing is listed below it, and a symbolic link as an
entry of its own, marked `<TAB>symlink`, typed by its target (a link to a directory ends in `/`) and never followed.
"""
import os
import sys


def walk(root):
    root = os.path.abspath(root)
    for dp, dn, fn in os.walk(root, followlinks=False):
        dn[:] = sorted(d for d in dn if not os.path.islink(os.path.join(dp, d)))
        rel = os.path.relpath(dp, root)
        prefix = "" if rel == "." else rel.replace(os.sep, "/") + "/"
        for n in fn:
            p = os.path.join(dp, n)
            try:
                if os.path.islink(p):
                    continue
                size = os.stat(p).st_size
            except OSError:
                continue
            yield prefix + n, size


def walk_entries(root):
    """Lines of the parity path's input, sorted. Names only: no file is opened."""
    root = os.path.abspath(root)
    out = []
    for dp, dn, fn in os.walk(root, followlinks=False):
        rel = os.path.relpath(dp, root)
        prefix = "" if rel == "." else rel.replace(os.sep, "/") + "/"
        empty = not dn and not fn
        real_dirs = []
        for d in dn:
            if os.path.islink(os.path.join(dp, d)):
                out.append(f"{prefix}{d}/\tsymlink")
            else:
                real_dirs.append(d)
        dn[:] = sorted(real_dirs)
        for n in fn:
            p = os.path.join(dp, n)
            if os.path.islink(p):
                out.append(f"{prefix}{n}{'/' if os.path.isdir(p) else ''}\tsymlink")
            else:
                out.append(prefix + n)
        if prefix and empty:
            out.append(prefix)                            # an empty directory
    return sorted(out)


def main(argv):
    if len(argv) == 4 and argv[1] == "--entries":
        lines = walk_entries(argv[2])
        with open(argv[3], "w", encoding="utf-8", newline="\n") as out:
            out.writelines(line + "\n" for line in lines)
        print(f"{len(lines)} entries listed to {argv[3]}")
        return
    if len(argv) != 3:
        sys.exit(__doc__)
    rows = sorted(walk(argv[1]))
    with open(argv[2], "w", encoding="utf-8", newline="\n") as out:
        for path, size in rows:
            out.write(f"{path}\t{size}\n")
    print(f"{len(rows)} files listed to {argv[2]}")


if __name__ == "__main__":
    main(sys.argv)
