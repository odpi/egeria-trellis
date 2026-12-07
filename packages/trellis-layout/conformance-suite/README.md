# Layout conformance suite

Folder trees with a published layout and the findings both engines must give for them. It is the parity contract between Resource
Explorer's parity path (`trellis_layout/recognizer/egeria_layout.py`) and Egeria's directory-layout check (`DirectoryLayout.validate`).

Each case is a folder:

- `tree.paths.tsv`: the entries, one relative path per line. A trailing `/` marks a directory (an empty one when nothing is listed
  below it). A second tab-separated field `symlink` marks a symbolic link. Files are created empty: only names are checked.
- `layout.template.txt`: the layout in Egeria's template form, one path per line with `[optional]`, `[multiple]` and `{token:regex}`.
- `expected.json`: `violations` (each `{violationType, relativePath, expectedPattern}`, sorted by path, type, pattern),
  `checkedCount` and `conformanceScore` (Egeria's: checks less violations, as a whole percentage rounded down).
- `README.md`: what the case shows, which gap rows it touches, and where its expected findings come from (a real Egeria survey, or
  read from Egeria's code and not yet run on a platform).

A case for an open gap is listed in `PENDING` in `trellis_layout/tests/test_conformance_suite.py` and skipped by name; it is never
passed. Its README gives the findings expected once the gap closes.

Regexes in a template must be in the subset Java and Python read the same way (character classes, `\d`, quantifiers, groups,
alternation, lookahead; no named groups, flags, possessive quantifiers, anchors or `\w`/`\s`/`\b`). The parity path refuses others.

RE's tests run every case on each change to trellis-layout. Egeria could run the same files through
`DirectoryLayout.fromTemplate(...).validate(...)` in a unit test.
