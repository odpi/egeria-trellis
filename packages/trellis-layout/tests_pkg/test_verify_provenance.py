"""scripts/verify_provenance.py's row statuses on a small synthetic package (D-LP-3): "new in trellis" needs "—" in both upstream columns, and a
file that no row names fails, as before."""
import hashlib
import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "verify_provenance.py"
spec = importlib.util.spec_from_file_location("verify_provenance", SCRIPT)
vp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vp)

BLOB = "0" * 40


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def package(tmp_path, rows, files):
    """A package dir: trellis_layout/<name> for each file, and a PROVENANCE.md holding the given table rows."""
    tree = tmp_path / "trellis_layout"
    tree.mkdir()
    for name, data in files.items():
        (tree / name).write_bytes(data)
    (tmp_path / "PROVENANCE.md").write_text("# p\n\n| h |\n|---|\n" + "".join(r + "\n" for r in rows), encoding="utf-8")
    return tmp_path


def test_a_new_in_trellis_row_with_dashes_passes(tmp_path):
    a, n = b"copied\n", b"new\n"
    pkg = package(tmp_path, [f"| `a.txt` | `{BLOB}` | `{sha(a)}` | `{sha(a)}` | copied |",
                             f"| `n.txt` | — | — | `{sha(n)}` | new in trellis |"], {"a.txt": a, "n.txt": n})
    problems, counts = vp.check(pkg)
    assert problems == [] and (counts["copied"], counts["modified"], counts["new"]) == (1, 0, 1)


def test_a_new_in_trellis_row_with_an_upstream_sha_fails(tmp_path):
    n = b"new\n"
    pkg = package(tmp_path, [f"| `n.txt` | `{BLOB}` | `{sha(n)}` | `{sha(n)}` | new in trellis |"], {"n.txt": n})
    problems, _ = vp.check(pkg)
    assert problems == ["n.txt: marked new in trellis but has an upstream sha (both upstream columns must be —)"]


def test_a_copied_row_without_an_upstream_sha_fails(tmp_path):
    a = b"copied\n"
    pkg = package(tmp_path, [f"| `a.txt` | — | — | `{sha(a)}` | copied |"], {"a.txt": a})
    problems, _ = vp.check(pkg)
    assert "a.txt: marked copied but an upstream column is —" in problems


def test_a_file_no_row_names_fails(tmp_path):
    n = b"new\n"
    pkg = package(tmp_path, [f"| `n.txt` | — | — | `{sha(n)}` | new in trellis |"], {"n.txt": n, "stray.txt": b"x"})
    problems, _ = vp.check(pkg)
    assert problems == ["stray.txt: not in PROVENANCE.md"]


def test_a_new_file_whose_bytes_changed_fails(tmp_path):
    pkg = package(tmp_path, [f"| `n.txt` | — | — | `{sha(b'old')}` | new in trellis |"], {"n.txt": b"changed"})
    problems, _ = vp.check(pkg)
    assert problems == [f"n.txt: sha256 {sha(b'changed')} is not the recorded {sha(b'old')}"]
