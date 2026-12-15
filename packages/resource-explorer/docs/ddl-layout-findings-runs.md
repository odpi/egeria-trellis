# DDL record: `layout_findings_runs` (layout-l3-drift)

**Status:** branch `layout-l3-drift`, not deployed. This is the deployment record for one new table in RE's shared
registry. The table keeps what a layout conformance check needs for drift between two checks of one file system (RE
layout L3).

Nothing in this branch has run against the shared registry (localhost:5442). The table is created only by RE's own
schema init, the first time a process running this code opens the shared registry. That happens only after the owner's
word for that restart. Merging is not enough.

## The exact DDL

`LAYOUT_FINDINGS_RUNS_DDL` in `resource_explorer/registry.py`, run by `_init_schema` right after `ANALYSIS_TABLE_ROWS_DDL`:

```sql
CREATE TABLE IF NOT EXISTS layout_findings_runs (
        id               INTEGER PRIMARY KEY AUTOINCREMENT,
        slug             TEXT NOT NULL,
        run_id           TEXT NOT NULL,
        profile_id       TEXT NOT NULL DEFAULT '',
        state            TEXT NOT NULL,
        reason           TEXT NOT NULL DEFAULT '',
        profile_version  TEXT NOT NULL DEFAULT '',
        config_sha256    TEXT NOT NULL DEFAULT '',
        findings_count   INTEGER,
        record_json      TEXT NOT NULL DEFAULT '{}',
        created_at       TEXT NOT NULL,
        UNIQUE (slug, run_id, profile_id)
    );
CREATE INDEX IF NOT EXISTS idx_layout_findings_runs_slug ON layout_findings_runs(slug, run_id);
```

The Postgres translator rewrites `AUTOINCREMENT` to `SERIAL`, as it does for the other tables that have an `id`.
- **Where it lands:** the table is unqualified, so it lands in the connection's `search_path` schema. For RE's registry
  URL that is `resource_explorer`.
- **Additive and idempotent:** `IF NOT EXISTS` only. There is no `ALTER` of an existing table, no data migration and no
  foreign key, so every later `_init_schema` run is a no-op.

### What the columns are

| Column | Holds |
|---|---|
| `slug` | the file system's normalized slug |
| `run_id` | the run's own time: the same value as the step's `step_annotations` run |
| `profile_id` | the chosen profile; `''` for a run that checked nothing (too many files, no walk, no profile chosen) |
| `state` | `checked`, `recognised_only` or `unreadable` for a profile; `not_measured` for the run-level row |
| `reason` | why it is not `checked`, in the step's words; or that there were too many findings to keep |
| `profile_version`, `config_sha256` | the profile's version and configuration hash, as the step recorded them |
| `findings_count` | how many findings were kept; NULL when none were kept |
| `record_json` | for a checked profile: its `profile` and `configuration` records and its conformance and part findings (finding id, path, kind, status, rule id, reason, grain, part of). For a checked or a recognised-only profile, also `units`: every unit it recognised (finding id, path, kind, part of, rule id, yields, tokens), and `walk_run`, the walk they came from |

**What it holds, and what it never publishes:**
- **Paths:** `record_json` holds paths. They stay in RE, like the walk's own rows, and nothing in this table is published.
- **How the rows get here:** the step hands them to the host under a private value key. The host takes that key out of
  the result before the result is stored, so the stored and published result never carries it.
- **Size:** at most 100,000 findings are kept per profile per run (`MAX_KEPT_FINDINGS`). Above that, none are kept and
  the row says how many there were.
- **Units** (since step version 0.3.0): at most 100,000 per profile per run (`MAX_KEPT_UNITS`), counted apart from the
  findings. Above that, none are kept and `units_too_many` says how many there were. No column was added: a row without
  `units` was written before they were kept.
- **What was measured on real trees:** at most 91 conformance findings per profile, about 15 KB.

**Retention:** only the newest two runs per file system are kept (`LAYOUT_FINDINGS_KEEP_RUNS`). Recording a run deletes
every older run of that file system. Re-recording the same run replaces its rows.

## Which processes would create it

The same as `ddl-step-annotations.md`:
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
