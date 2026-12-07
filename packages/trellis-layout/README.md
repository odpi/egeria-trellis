# trellis-layout

The layout-semantics recognizer and its bundled layout profiles, as one small leaf package (import name `trellis_layout`).

- **What it does:** given the names and sizes of the files in a file system or repository, it recognises the layout
  (which profile fits, where the roots are, what role each folder plays), checks conformance to a chosen profile and
  reports drift between two runs. It also suggests profiles for a tree (`recognizer/suggest.py`).
- **Where it comes from:** `trellis_layout/` is a pinned copy of `layout-profiles/` in
  [odpi/egeria-workspaces](https://github.com/odpi/egeria-workspaces). `PROVENANCE.md` records the commit, every
  file's sha256, the licences, and any file changed in trellis. `scripts/verify_provenance.py` checks the tree
  against it.

## The names-only promise

The recognizer works from a list of file and folder **names and sizes**, never file contents, apart from the small,
bounded set of manifest and configuration files the profiles name (`trellis_layout/README.md` and `SOURCES.md`
describe each). It needs no network, no Egeria and no database. Its only dependency beyond the standard library is
PyYAML. It never imports Resource Explorer.

## How Resource Explorer uses it

Resource Explorer takes `trellis-layout` as a workspace dependency, and its survey step runs a file system's chosen
profiles through `trellis_layout.recognizer`. (That wiring is a later change; this package arrives first, unchanged
in behaviour.)

## How notebooks use it

A notebook pins a git tag of this repository:

```
pip install "trellis-layout @ git+https://github.com/dwolfson/trellis@<tag>#subdirectory=packages/trellis-layout"
```

## Tests

Two suites, both run in CI by `.github/workflows/trellis-layout.yml`:

- **The upstream suite,** unchanged, from `trellis_layout/` (its `conftest.py` puts that folder on `sys.path`):

  ```
  cd packages/trellis-layout/trellis_layout
  pytest -q --ignore=tests/test_notebook04a.py --ignore=tests/test_notebook05.py
  ```

  The two ignored files test notebooks that live upstream in egeria-workspaces, not here. Some tests skip unless an
  environment variable points at a path list kept outside the repository; those skips are expected.
- **The package's own tests,** `tests_pkg/`: the package imports by its installed name and finds its bundled profiles.

`python packages/trellis-layout/scripts/verify_provenance.py` exits 0 when the tree matches `PROVENANCE.md`.
