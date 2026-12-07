# F1 step 2, stage A: the layout-conformance step and the owner's choice of layout profiles

Decisions: D-LS-3 (2) and (3), D-LP-0c. Stage A is the engine: no page shows it yet (stage B), and no suggester ranking (stage C).

## What it does

A file system's owner chooses which layout profiles describe it. The Analytic Library step `fs_layout_conformance` runs
those profiles over what RE already stored from its own walk (`filesystem_walk_files`: path and size) and stores what it
found with the run. It reads no file, re-walks nothing, writes nothing into the tree, and publishes nothing.

- **The step** (`packages/trellis-analytics/examples/steps/fs_layout_conformance/`): reads the chosen profile ids, the newest
  walk's rows, and runs `trellis_layout`'s `Recognizer` over a path list (names and sizes) for each chosen profile.
- **Four of the twelve shipped profiles declare conformance rules** (a closed set, a required path): `bids-dataset`,
  `cae-sweep`, `fea-sweep` and `lakehouse-partitions`. They are scored: checked items, conformant items, the rules that fired, and at most `FILE_CAP` example
  paths per rule, the rest counted. The other eight only recognise; they are reported as "declares no conformance rules"
  with their recognition shares, never as conformant and never with a score. When only those are chosen the result is
  "not measured · recognised only".
- **No profile chosen** says so and measures nothing. **No walk** says "walk first".
- **Where it is bounded:** examples per rule (`FILE_CAP`), rules per profile (50), profiles per run (5), files per run
  (`MAX_ROWS` = 1,000,000, above which the answer is "not measured" with the count). Timed on synthetic trees, names only:
  1,000,000 files took 14 s (bids-dataset) and 11 s (code-repo), about 300 MB above the rows; 2,000,000 took 29 s and 21 s, about
  600 MB above the rows. Linear. Time is not the limit; memory is (a walk's rows are all read in one go, as every file-system
  step does), so the limit is held at the largest size measured.
- **The path list** is written for the recognizer into a private (0700), per-run folder under the worker's temporary area
  (`RE_LAYOUT_WORK_DIR` overrides it), removed when the run ends; a folder a killed worker left is swept at the next start.

## The choice

Stored as signed, append-only `resource_scope_events` rows of kind `fs_layout_profile` (locator = the profile id; a clear
removes it). No DDL. `GET` and `PUT /api/filesystems/{slug}/layout-profiles`: a save replaces the set; signed out is 401,
without the file system's write permission 403, then every id is validated against the shipped list as it is at that
moment (an unknown or composed id is a 400 that lists every id, and nothing is stored). The profile list comes from
`trellis_layout`; each profile's one line of words is `configdata/layout_profile_words.yaml`, else a derived line.

## What the host adds (`layout_conformance_host.py`)

The step is pure. At store time RE stamps the recorded **reach** (mode, mount kind, copy time: never the host or the copy's
source), so a result about a copy or a mount says so, and withholds any **example path whose file name looks secret**
(the walk's own rule). Name and depth rules are unaffected by reach, and the result says so.

## Held off every page, never published

- `analysis_catalog_reader.HELD_UNTIL_STAGE_B` is the one marker. The entry stays in the catalog (so the step attaches and
  the run route runs it) but the listings pages are built from leave it out (`get_analyses`, the derived-steps card, the
  publish table, the declared context). Stage B removes the entry from that dict and nothing else.
- `walk_derived.NEVER_PUBLISHED` keeps the step out of the survey report for good (its examples are paths): it is listed in
  `not_sent` with the reason. This stays when the hold is removed.

## Hosts

Two workspace packages are added to a host's environment: `trellis-layout` and `trellis-step-fs-layout-conformance`. No
third-party package is added or moves. The Prefect worker role refuses to start when `library_steps_line()` reports a
catalogued step missing, so a host must have the new step installed before its worker restarts on this version.
