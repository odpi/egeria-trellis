# DDL record: `layout_comparisons` (layout-compare-l5)

**Status:** branch `layout-compare-l5`, not deployed. This is the deployment record for one new table in RE's shared
registry. The table keeps the newest comparison of Egeria's layout findings with Resource Explorer's, per file system
and profile (RE layout L5). The Planner and the Reviewer cleared the design on 2026-12-11.

Nothing in this branch has run against the shared registry (localhost:5442). The table is created only by RE's own
schema init, the first time a process running this code opens the shared registry. That happens only after the owner's
word for that restart. Merging is not enough.

## The exact DDL

`LAYOUT_COMPARISONS_DDL` in `resource_explorer/registry.py`, run by `_init_schema` right after
`LAYOUT_FINDINGS_RUNS_DDL`:

```sql
CREATE TABLE IF NOT EXISTS layout_comparisons (
        id                     INTEGER PRIMARY KEY AUTOINCREMENT,
        slug                   TEXT NOT NULL,
        profile_id             TEXT NOT NULL,
        profile_version        TEXT NOT NULL DEFAULT '',
        layout_qualified_name  TEXT NOT NULL DEFAULT '',
        compared_at            TEXT NOT NULL,
        report_guid            TEXT NOT NULL DEFAULT '',
        report_time            TEXT NOT NULL DEFAULT '',
        egeria_fingerprint     TEXT NOT NULL DEFAULT '',
        re_fingerprint         TEXT NOT NULL DEFAULT '',
        state                  TEXT NOT NULL,
        counts_json            TEXT NOT NULL DEFAULT '{}',
        result_json            TEXT NOT NULL DEFAULT '{}',
        UNIQUE (slug, profile_id)
    );
CREATE INDEX IF NOT EXISTS idx_layout_comparisons_slug ON layout_comparisons(slug);
```

The Postgres translator rewrites `AUTOINCREMENT` to `SERIAL`, as it does for the other tables that have an `id`.
- **No notes inside the SQL:** the translator also rewrites every question mark and colon-name token in the whole
  string, comments included. The column notes are therefore in the `#:` comment above the constant and in this record,
  never in the SQL.
- **Where it lands:** the table is unqualified, so it lands in the connection's `search_path` schema. For RE's registry
  URL that is `resource_explorer`.
- **Additive and idempotent:** `IF NOT EXISTS` only. There is no `ALTER` of an existing table, no data migration and no
  foreign key, so every later `_init_schema` run is a no-op.
- **The slug index** repeats the leading column of the unique key. It is kept to mirror `layout_findings_runs`.

### What the columns are

| Column | Holds |
|---|---|
| `slug` | the file system's normalized slug |
| `profile_id` | the chosen, published profile that was compared |
| `profile_version` | the profile's version when it was compared |
| `layout_qualified_name` | the bound layout's qualified name, the one Egeria's conformance annotation was read for |
| `compared_at` | when the press ran (UTC ISO). The row is a past result: the card says "as of" this time |
| `report_guid`, `report_time` | the Egeria folder survey report compared, and when that survey ran; `''` for an absence state reached before a report |
| `egeria_fingerprint` | the root change fingerprint, read from that same report (never from another report) |
| `re_fingerprint` | the root fingerprint Resource Explorer's walk computed; equal to Egeria's when `state` is `compared` |
| `state` | a `layout_compare` state: `compared`, `not_published`, `no_reach`, `mounts_unknown`, `no_survey`, `no_layout_check`, `other_layout`, `no_fingerprint`, `fingerprint_not_kept`, `changed`, `re_unreadable` or `two_layout_checks` |
| `counts_json` | the Agree, Known gap and Disagreement counts, for the card without the lists. Known gap is `null` when Resource Explorer's own layout check has not run for the profile (no kept run, or none for this profile): never `0` |
| `result_json` | `compare()`'s whole result: the paired lists, the known gaps with `re_check` (which kept run of RE's own check they come from, and whether it checked this profile), both scores with their formulas, and the notes |

**What it holds, and what it never publishes:**
- **Paths:** `result_json` holds paths. They stay in RE, like the walk's own rows, and nothing in this table is
  published. The comparison writes nothing to Egeria.
- **Retention:** the newest comparison only, one row per (file system, profile). Recording is one
  `INSERT ... ON CONFLICT (slug, profile_id) DO UPDATE`, which SQLite and Postgres both accept, so two overlapping
  presses leave the later one and never fail on the unique key. Revisit if the card needs "vs. the last comparison".

## Which processes would create it

The same as `ddl-layout-findings-runs.md`:
- **8813,** on its restart after it moves to a commit carrying this change. This is the intended creator.
- **8810,** if the main checkout is fast-forwarded past the merge (`--reload` restarts on the file change).
- **The Prefect worker,** on its next start.
- **Any CLI or probe** that constructs `ProjectRegistry` from a checkout carrying the change.

Test runs create it in their own throwaway schema.

## BEFORE and AFTER

No snapshot script is written for this table yet. The step_annotations snapshot is the template.
- **Before:** check that the table is absent.
- **After:**
  - it exists once, in `resource_explorer`;
  - its columns equal the DDL's, in order;
  - the unique key and the slug index are present;
  - every other count is unchanged apart from ordinary traffic.
