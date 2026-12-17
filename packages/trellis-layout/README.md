# trellis-layout

A compatibility shim over **`pyegeria.layout`** (pyegeria 6.3.11 and later), plus trellis's own layout profiles (import
name `trellis_layout`).

- **The recognizer and its shipped profiles live in pyegeria.** Each `trellis_layout.recognizer.<module>` is pyegeria's own
  module (`layout_profile` is `pyegeria.layout.profiles`, `conformance` is `pyegeria.layout.findings`, `config_drift`
  keeps its old names over `pyegeria.layout.drift`, `listpaths` and `gitlist` wrap `pyegeria.layout.paths`), and
  `python -m trellis_layout.recognizer.<module>` still runs. `layout_profile.SHIPPED_DIR` is pyegeria's profiles folder.
  See pyegeria's `docs/layout-recognition.md`.
- **trellis's own profiles** are in `trellis_layout/trellis_profiles/` (`trellis_layout.TRELLIS_PROFILES_DIR`):
  - `trellis-worktree-copies` extends pyegeria's `worktree-copies` with this workspace's own worktree folder names
    (`ews-*`, `trellis-wt*`, `trellis-re-ui*`, `*-vocab<N>`); pyegeria ships only the generic `wt-*` and `ws-*`;
  - `trellis-workspace` is pyegeria's `egeria-workspace` with `trellis-worktree-copies` in its chain, in the same order.
  Pass the folder as an extra folder: `available_profiles(extra_dirs=[TRELLIS_PROFILES_DIR])`,
  `load_profile(id, search_dirs=[TRELLIS_PROFILES_DIR])`.
- **Still trellis code:** `recognizer/egeria_layout.py` (trellis's parity path, with `conformance-suite/`),
  `recognizer/egeria_translate.py` (finds a profile and what it extends for pyegeria's translator), `scoring/`, and the sample generators in `trellis_layout/samples/` (used by the
  workbook 7 notebooks until they move beside them).

## The names-only promise

The recognizer works from a list of file and folder **names and sizes**, never file contents, apart from the small,
bounded set of manifest and configuration files the profiles name. It needs no network, no Egeria and no database, and
never imports Resource Explorer.

## How Resource Explorer uses it

Resource Explorer lists pyegeria's shipped profiles, trellis's own (`source` trellis) and the install's own folder
(`LAYOUT_PROFILES_DIR`, `source` user, shown as "yours"); the fs_layout_conformance step is handed trellis's folder and
the install's folder through the `layout_profile_dirs` read.

## Tests

Two suites, both run in CI by `.github/workflows/trellis-layout.yml`:

- **The tests that stay in trellis,** from `trellis_layout/` (its `conftest.py` puts that folder on `sys.path`):

  ```
  cd packages/trellis-layout/trellis_layout
  pytest -q
  ```

  The recognizer's own tests run in pyegeria. What stays here: the tests that need path lists kept outside any repository
  (they skip unless an environment variable names the list), the parity suite and translator tests, the sample
  generators' tests, and scoring.
- **The package's own tests,** `tests_pkg/`: each old module is pyegeria's, the shipped profiles load through the shim,
  trellis's profiles load with no clash and hide this workspace's worktree copies, and the old command lines run.
