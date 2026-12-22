"""ODS reader: RE's registry, read side only.

Opens the store itself read-only (SQLite `mode=ro`; Postgres `default_transaction_read_only`), and does
NOT construct RE's ProjectRegistry, whose constructor runs migrations: a library that reads must not
be able to change the schema. Every query is a SELECT; the guard below refuses anything else.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, ClassVar, Iterator

from trellis_analytics.readers import OdsUnreadable  # noqa: F401 - defined by the seam; this name stays importable


def normalize_slug(slug: str) -> str:
    return slug.replace("-", "_").lower()   # the same rule as ProjectRegistry._normalize_slug


def _as_time(value):
    """A stored time as a naive UTC datetime, or None when it cannot be read."""
    try:
        t = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return t.astimezone(timezone.utc).replace(tzinfo=None) if t.tzinfo is not None else t


def _json_dict(value) -> dict:
    """A stored JSON object (TEXT), or {} when it is absent or not an object."""
    if isinstance(value, dict):
        return value
    try:
        out = json.loads(value) if value else {}
    except (ValueError, TypeError):
        return {}
    return out if isinstance(out, dict) else {}


def _group_snapshots(rows: list[dict]) -> list[dict]:
    """Rows ordered by (surveyed_at DESC, source, ...) -> `[{"surveyed_at", "source", "tables": [...]}]`."""
    out: list[dict] = []
    for r in rows:
        at, source = r.pop("surveyed_at"), r.pop("source")
        if not out or (out[-1]["surveyed_at"], out[-1]["source"]) != (at, source):
            out.append({"surveyed_at": at, "source": source, "tables": []})
        out[-1]["tables"].append(r)
    return out


#: The day `database_table_activity.table_kind` began to be written. A row older than this reads the absence words below.
TABLE_KIND_SINCE = "2026-11-02"


def _kind_absence(surveyed_at, column_exists: bool) -> str:
    """What a NULL `table_kind` says: never blank, never assumed to be a base table."""
    if not column_exists:
        return "kind not recorded (this registry has no table_kind column yet)"
    if str(surveyed_at or "")[:10] < TABLE_KIND_SINCE:
        return f"kind not recorded (snapshot before {TABLE_KIND_SINCE})"
    return "kind not recorded for this table"


class OdsReader:
    def __init__(self, url: str):
        self.url = url
        self._is_pg = url.startswith("postgresql")

    @contextmanager
    def _conn(self) -> Iterator[Any]:
        try:
            if self._is_pg:
                import psycopg2
                import psycopg2.extras
                conn = psycopg2.connect(self.url)
                conn.set_session(readonly=True, autocommit=True)
                cur_factory = psycopg2.extras.RealDictCursor
            else:
                path = self.url.removeprefix("sqlite:///")
                conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
                conn.row_factory = sqlite3.Row
                cur_factory = None
        except Exception as exc:  # noqa: BLE001
            raise OdsUnreadable(f"could not open the registry: {exc}") from exc
        try:
            yield conn, cur_factory
        finally:
            conn.close()

    def query(self, sql: str, params: tuple = ()) -> list[dict]:
        """Run one SELECT with `?` placeholders. Raises OdsUnreadable when the store cannot answer."""
        if not sql.lstrip().lower().startswith("select"):
            raise ValueError("the ODS reader runs SELECT statements only")
        try:
            with self._conn() as (conn, factory):
                if self._is_pg:
                    cur = conn.cursor(cursor_factory=factory)
                    cur.execute(sql.replace("?", "%s"), params)
                else:
                    cur = conn.execute(sql, params)
                return [dict(r) for r in cur.fetchall()]
        except OdsUnreadable:
            raise
        except Exception as exc:  # noqa: BLE001
            raise OdsUnreadable(f"the registry did not answer: {exc}") from exc

    # ── the curation record, as RE writes it ──

    def commit_proofs(self, slug: str) -> list[dict]:
        rows = self.query(
            "SELECT id, node_kind, schema_name, table_name, proof, element_guid, read_at, detail_json "
            "FROM catalogue_commit_proofs WHERE database_slug = ? ORDER BY id", (normalize_slug(slug),))
        for r in rows:
            try:
                r["detail"] = json.loads(r.pop("detail_json") or "{}")
            except (ValueError, TypeError):
                r["detail"] = {}
        return rows

    def catalogue_scope_events(self, slug: str) -> list[dict]:
        return self.query(
            "SELECT id, node_kind, schema_name, table_name, choice, action, source, proposal_rule, changed_at "
            "FROM catalogue_scope_events WHERE database_slug = ? ORDER BY id", (normalize_slug(slug),))

    def resource_scope_events(self, resource_type: str, slug: str) -> list[dict]:
        return self.query(
            "SELECT id, locator, kind, choice, action, source, proposal_rule, changed_at "
            "FROM resource_scope_events WHERE resource_type = ? AND resource_slug = ? ORDER BY id",
            (resource_type, normalize_slug(slug)))

    def outbox_status_counts(self, entity_type: str, slug: str) -> dict[str, list[int]]:
        """status -> outbox row ids, for one resource."""
        out: dict[str, list[int]] = {}
        for r in self.query("SELECT id, status FROM egeria_outbox WHERE entity_type = ? AND entity_slug = ? ORDER BY id",
                            (entity_type, normalize_slug(slug))):
            out.setdefault(r["status"], []).append(r["id"])
        return out

    # ── row_count_snapshot results, as RE stores them ──

    def row_count_snapshots(self, slug: str, limit: int = 2) -> list[dict]:
        """The latest `limit` row_count_snapshot results for a database, newest first:
        `[{"surveyed_at", "source", "tables": [{schema_name, table_name, table_type, row_count, state}]}]`.

        A snapshot is one survey's `database_tables` rows (the rows RE's `row_count_snapshot` analysis reads),
        keyed by (surveyed_at, source). A survey RE marked invalid (`database_surveys.invalid_at`, the false-zero
        rule) is not a snapshot. A survey that stored no table rows measured no row counts, so it is not one either.
        """
        s = normalize_slug(slug)
        runs = self.query(
            "SELECT t.surveyed_at AS surveyed_at, t.source AS source FROM database_tables t "
            "WHERE t.database_slug = ? AND NOT EXISTS (SELECT 1 FROM database_surveys d "
            "  WHERE d.database_slug = t.database_slug AND d.surveyed_at = t.surveyed_at "
            "  AND d.source = t.source AND d.invalid_at IS NOT NULL) "
            "GROUP BY t.surveyed_at, t.source ORDER BY t.surveyed_at DESC, t.source LIMIT ?", (s, int(limit)))
        out = []
        for run in runs:
            tables = self.query(
                "SELECT schema_name, table_name, table_type, row_count, state FROM database_tables "
                "WHERE database_slug = ? AND surveyed_at = ? AND source = ? ORDER BY schema_name, table_name",
                (s, run["surveyed_at"], run["source"]))
            out.append({"surveyed_at": run["surveyed_at"], "source": run["source"], "tables": tables})
        return out

    # ── database_table_activity snapshots, as RE stores them ──

    #: The most snapshots one read returns: a step compares the latest few, never a history.
    MAX_SNAPSHOTS = 10

    def table_activity_snapshots(self, slug: str, limit: int = 2) -> list[dict]:
        """The latest `limit` (1..10) `database_table_activity` snapshots for a database, newest first:
        `[{"surveyed_at", "source", "tables": [{schema_name, table_name, rows_inserted, rows_updated, rows_deleted,
        live_tuples, dead_tuples, last_vacuum, last_autovacuum, last_analyze, last_autoanalyze, pending_changes,
        stats_reset, table_kind, state}]}]`.

        `table_kind` is one of base table / view / materialized view / foreign table / partitioned table, as the
        survey stored it. A row that stored none (written before the column, or the type was not read) reads
        "kind not recorded (...)": never blank and never assumed to be a base table.

        A snapshot is one survey's activity rows, keyed by (surveyed_at, source). Only a run that read something is
        one: at least one row carries a counter or a live-row count (a run whose every row is not_collected measured
        nothing, as `db_derived` rules). A survey RE marked invalid (`database_surveys.invalid_at`) is not a
        snapshot. One parameterised statement."""
        s = normalize_slug(slug)
        n = max(1, min(int(limit), self.MAX_SNAPSHOTS))
        has_kind = self._has_column("database_table_activity", "table_kind")
        rows = self.query(
            "SELECT a.surveyed_at AS surveyed_at, a.source AS source, a.schema_name AS schema_name, "
            "a.table_name AS table_name, a.rows_inserted AS rows_inserted, a.rows_updated AS rows_updated, "
            "a.rows_deleted AS rows_deleted, a.live_tuples AS live_tuples, a.dead_tuples AS dead_tuples, "
            "a.last_vacuum AS last_vacuum, a.last_autovacuum AS last_autovacuum, a.last_analyze AS last_analyze, "
            "a.last_autoanalyze AS last_autoanalyze, a.pending_changes AS pending_changes, "
            "a.stats_reset AS stats_reset, " + ("a.table_kind" if has_kind else "NULL") + " AS table_kind, "
            "a.state AS state "
            "FROM database_table_activity a JOIN ("
            "  SELECT x.surveyed_at AS surveyed_at, x.source AS source FROM database_table_activity x "
            "  WHERE x.database_slug = ? AND (x.rows_inserted IS NOT NULL OR x.rows_updated IS NOT NULL "
            "    OR x.rows_deleted IS NOT NULL OR x.seq_scan IS NOT NULL OR x.idx_scan IS NOT NULL "
            "    OR x.live_tuples IS NOT NULL) "
            "  AND NOT EXISTS (SELECT 1 FROM database_surveys d WHERE d.database_slug = x.database_slug "
            "    AND d.surveyed_at = x.surveyed_at AND d.source = x.source AND d.invalid_at IS NOT NULL) "
            "  GROUP BY x.surveyed_at, x.source ORDER BY x.surveyed_at DESC, x.source LIMIT ?"
            ") s ON a.surveyed_at = s.surveyed_at AND a.source = s.source "
            "WHERE a.database_slug = ? ORDER BY a.surveyed_at DESC, a.source, a.schema_name, a.table_name",
            (s, n, s))
        snapshots = _group_snapshots(rows)
        for snap in snapshots:
            for t in snap["tables"]:
                t["table_kind"] = t["table_kind"] or _kind_absence(snap["surveyed_at"], has_kind)
        return snapshots

    def _has_column(self, table: str, column: str) -> bool:
        """Does the registry have this column? A registry that predates an additive column is read, not migrated.
        Asked by selecting it (no rows): the SQLite reader's authorizer allows nothing but reading, and a failed
        read on either backend leaves nothing behind."""
        try:
            self.query(f"SELECT {column} FROM {table} WHERE 1 = 0")
        except Exception:  # noqa: BLE001 - the host's reader raises the driver's own error, this one OdsUnreadable
            return False
        return True

    # ── keys captured per table, as RE stores them ──

    def table_keys(self, slug: str) -> dict | None:
        """The keys the latest column survey captured, per table, or None when no survey stored columns:
        `{"surveyed_at", "source", "tables": [{schema_name, table_name, table_type, keys_captured,
        foreign_keys: [{column, to_schema, to_table, to_column}]}]}`.

        `keys_captured` is the per-table rule `db_derived` uses (`keys_captured_for_table`): at least one of the
        table's columns has `is_primary_key` stated (0 or 1); a native survey leaves it NULL, and then "no keys" is
        not established. The snapshot is the newest (surveyed_at, source) of `database_columns` not marked invalid;
        `table_type` comes from the same run's `database_tables` row ("" when that run stored none). One
        parameterised statement."""
        s = normalize_slug(slug)
        rows = self.query(
            "SELECT c.surveyed_at AS surveyed_at, c.source AS source, c.schema_name AS schema_name, "
            "c.table_name AS table_name, c.column_name AS column_name, c.is_primary_key AS is_primary_key, "
            "c.foreign_key_json AS foreign_key_json, t.table_type AS table_type "
            "FROM database_columns c JOIN ("
            "  SELECT x.surveyed_at AS surveyed_at, x.source AS source FROM database_columns x "
            "  WHERE x.database_slug = ? "
            "  AND NOT EXISTS (SELECT 1 FROM database_surveys d WHERE d.database_slug = x.database_slug "
            "    AND d.surveyed_at = x.surveyed_at AND d.source = x.source AND d.invalid_at IS NOT NULL) "
            "  GROUP BY x.surveyed_at, x.source ORDER BY x.surveyed_at DESC, x.source LIMIT 1"
            ") s ON c.surveyed_at = s.surveyed_at AND c.source = s.source "
            "LEFT JOIN database_tables t ON t.database_slug = c.database_slug AND t.surveyed_at = c.surveyed_at "
            "  AND t.source = c.source AND t.schema_name = c.schema_name AND t.table_name = c.table_name "
            "WHERE c.database_slug = ? ORDER BY c.schema_name, c.table_name, c.column_name",
            (s, s))
        if not rows:
            return None
        tables: dict[tuple[str, str], dict] = {}
        for r in rows:
            key = (r["schema_name"], r["table_name"])
            t = tables.setdefault(key, {"schema_name": key[0], "table_name": key[1],
                                        "table_type": r.get("table_type") or "", "keys_captured": False,
                                        "foreign_keys": []})
            if r.get("is_primary_key") is not None:
                t["keys_captured"] = True
            fk = _json_dict(r.get("foreign_key_json"))
            if fk.get("foreign_table"):
                t["foreign_keys"].append({"column": r["column_name"],
                                          "to_schema": fk.get("foreign_schema") or key[0],
                                          "to_table": fk["foreign_table"],
                                          "to_column": fk.get("foreign_column") or ""})
        return {"surveyed_at": rows[0]["surveyed_at"], "source": rows[0]["source"], "tables": list(tables.values())}

    # ── the schema inventory, as RE stores it (schema_comparison, CMP1) ──

    def schema_inventory(self, slug: str) -> dict:
        """The tables and columns the latest column survey stored for a database:
        `{"registered", "surveyed_at", "source", "tables": [{schema_name, table_name, table_type,
        columns: [{column_name, ordinal_position, data_type, column_size, is_nullable, is_primary_key}]}]}`.

        `registered` is whether RE knows the database at all; `surveyed_at` is None (and `tables` empty) when no
        survey stored its columns, so "not surveyed" and "surveyed, no tables" are never the same answer. The snapshot
        is the newest (surveyed_at, source) of `database_columns` not marked invalid, as `table_keys` reads it; a table
        that run stored in `database_tables` with no column row is listed with no columns. `is_nullable` and
        `is_primary_key` are None where the survey left them unstated."""
        s = normalize_slug(slug)
        registered = bool(self.query("SELECT 1 AS one FROM databases WHERE slug = ?", (s,)))
        runs = self.query(
            "SELECT x.surveyed_at AS surveyed_at, x.source AS source FROM database_columns x "
            "WHERE x.database_slug = ? "
            "AND NOT EXISTS (SELECT 1 FROM database_surveys d WHERE d.database_slug = x.database_slug "
            "  AND d.surveyed_at = x.surveyed_at AND d.source = x.source AND d.invalid_at IS NOT NULL) "
            "GROUP BY x.surveyed_at, x.source ORDER BY x.surveyed_at DESC, x.source LIMIT 1", (s,))
        if not runs:
            return {"registered": registered, "surveyed_at": None, "source": None, "tables": []}
        at, source = runs[0]["surveyed_at"], runs[0]["source"]
        tables: dict[tuple[str, str], dict] = {}
        for t in self.query(
                "SELECT schema_name, table_name, table_type FROM database_tables "
                "WHERE database_slug = ? AND surveyed_at = ? AND source = ? ORDER BY schema_name, table_name",
                (s, at, source)):
            tables[(t["schema_name"], t["table_name"])] = {**t, "table_type": t.get("table_type") or "",
                                                            "columns": []}
        for c in self.query(
                "SELECT schema_name, table_name, column_name, ordinal_position, data_type, column_size, is_nullable, "
                "is_primary_key FROM database_columns WHERE database_slug = ? AND surveyed_at = ? AND source = ? "
                "ORDER BY schema_name, table_name, ordinal_position, column_name", (s, at, source)):
            key = (c.pop("schema_name"), c.pop("table_name"))
            t = tables.setdefault(key, {"schema_name": key[0], "table_name": key[1], "table_type": "", "columns": []})
            t["columns"].append(c)
        return {"registered": registered, "surveyed_at": at, "source": source,
                "tables": [tables[k] for k in sorted(tables)]}

    # ── a file system's walk rows (Files build step 1), as RE stores them ──

    #: RE keeps the newest five walk runs per file system (`walk_extensions.WALK_RUNS_KEPT`); a step reads at most that.
    MAX_WALK_RUNS = 6      # five walks, and the newest that hashed when it is older than those

    #: How a stored walk says it stopped at a limit. RE stores `survey_data` as `json.dumps` text, so a capped walk's
    #: limits read `"capped": true`. A LIKE on that token is the one test both SQLite and Postgres answer the same way
    #: without parsing a blob that can hold an inventory of 100,000 files (a test pins the token to the writer).
    CAPPED_TOKEN = '%"capped": true%'

    def filesystem_walk_runs(self, slug: str, limit: int = 2) -> list[dict]:
        """The latest `limit` (1..6) walk runs that kept per-file rows for a file system, newest first:
        `[{"run_id", "led_by", "files", "bytes", "hashed", "with_mode", "with_access_time", "capped"}]`.

        `run_id` is the walk's own time. `capped` is 1 when the walk stopped at a limit, 0 when it walked to the end,
        and None when no stored walk row matches the run (cannot tell). `with_mode` counts rows whose stat gave a mode;
        `with_access_time` rows that carry an access time (a walk before that column existed carries none). Two
        parameterised statements."""
        s = normalize_slug(slug)
        n = max(1, min(int(limit), self.MAX_WALK_RUNS))
        runs = self.query(
            "SELECT run_id, MAX(led_by) AS led_by, COUNT(*) AS files, COALESCE(SUM(size_bytes), 0) AS bytes, "
            "SUM(CASE WHEN hash_state = 'hashed' THEN 1 ELSE 0 END) AS hashed, "
            "SUM(CASE WHEN mode_octal <> '' THEN 1 ELSE 0 END) AS with_mode, "
            "SUM(CASE WHEN accessed_at IS NOT NULL AND accessed_at <> '' THEN 1 ELSE 0 END) AS with_access_time "
            "FROM filesystem_walk_files WHERE filesystem_slug = ? GROUP BY run_id ORDER BY run_id DESC LIMIT ?",
            (s, n))
        if not runs:
            return []
        marks = ", ".join("?" for _ in runs)
        capped: dict[str, int] = {}
        for r in self.query(
                "SELECT surveyed_at, MAX(CASE WHEN survey_data LIKE ? THEN 1 ELSE 0 END) AS capped "
                f"FROM filesystem_surveys WHERE filesystem_slug = ? AND surveyed_at IN ({marks}) GROUP BY surveyed_at",
                (self.CAPPED_TOKEN, s, *[r["run_id"] for r in runs])):
            capped[r["surveyed_at"]] = int(r["capped"])
        for r in runs:
            r["capped"] = capped.get(r["run_id"])
        return runs

    def filesystem_walk_files(self, slug: str, run_id: str) -> list[dict]:
        """One walk run's per-file rows, by path: `[{file_path, folder_path, folder_depth, size_bytes, modified_at,
        accessed_at, owner_name, group_name, mode_octal, world_readable, content_hash, hash_state}]`. Names, sizes,
        times, owner, mode and a hash only: no content. One parameterised statement."""
        return self.query(
            "SELECT file_path, folder_path, folder_depth, size_bytes, modified_at, accessed_at, owner_name, group_name, "
            "mode_octal, world_readable, content_hash, hash_state FROM filesystem_walk_files "
            "WHERE filesystem_slug = ? AND run_id = ? ORDER BY file_path", (normalize_slug(slug), str(run_id)))

    def layout_profile_dirs(self) -> list[str]:
        """The folders of the host's own layout profiles (RE layout L1), for the fs_layout_conformance step: [] when there
        are none. Not a registry read: the host answers it from its own settings (Resource Explorer: `layout.profiles_dir`
        in config.py, overriding this). A reader with no host settings has none."""
        return []

    #: Network file-system types by family, as Resource Explorer's mount table reading names them
    #: (resource_explorer.mount_source.NETWORK; a test in RE pins the two equal). Names only: never a server or share.
    MOUNT_NETWORK: ClassVar[dict[str, str]] = {
        "smbfs": "SMB", "cifs": "SMB", "smb3": "SMB", "smb2": "SMB",
        "nfs": "NFS", "nfs4": "NFS",
        "afpfs": "AFP",
        "webdav": "WebDAV", "davfs": "WebDAV", "fuse.davfs": "WebDAV",
        "fuse.sshfs": "SSHFS", "sshfs": "SSHFS",
    }
    #: Truly local disk types (resource_explorer.mount_source.LOCAL).
    MOUNT_LOCAL = frozenset({"apfs", "hfs", "ext2", "ext3", "ext4", "xfs", "btrfs", "zfs", "ntfs", "ntfs3", "exfat",
                             "msdos", "vfat", "tmpfs", "overlay"})
    #: macOS FUSE types (resource_explorer.mount_source.MACFUSE): the type alone does not say what is mounted.
    MOUNT_MACFUSE = frozenset({"macfuse", "osxfuse"})
    MOUNT_KINDS = frozenset({"network", "local", "unknown"})
    #: The older declared reach provenance (`file_systems.mount_kind`): what a person said at registration.
    MOUNT_KIND_FAMILY: ClassVar[dict[str, str]] = {"smb": "SMB", "nfs": "NFS", "nfs4": "NFS", "sshfs": "SSHFS"}
    NOT_RECORDED_MOUNT: ClassVar[dict[str, str]] = {"kind": "not_recorded", "family": "", "fstype": "", "source": "", "seen_at": ""}

    def _mount_kind_of(self, fstype: str, server: object = "") -> tuple[str, str]:
        """(kind, family) of a type. A macOS FUSE mount is SSHFS only when a server was stored for it: Resource Explorer
        stores one only where the mount's source proves it."""
        t = (fstype or "").strip().lower()
        if t in self.MOUNT_MACFUSE and str(server or "").strip():
            return "network", "SSHFS"
        if t in self.MOUNT_NETWORK:
            return "network", self.MOUNT_NETWORK[t]
        return ("local" if t in self.MOUNT_LOCAL else "unknown"), ""

    def filesystem_mount(self, slug: str, run_id: str = "") -> dict:
        """What kind of mount a walk read: `{"kind", "family", "fstype", "source", "seen_at"}`.

        `kind` is "network" (with its `family`: "SMB", "NFS", ...), "local", "unknown" (a type that is neither) or
        "not_recorded". `source` says where the fact comes from, most trusted first: "walk" (the walk run's own record,
        `walk_limits.mount`, taken from the mount table when it walked), "file_system" (the file system's row, detected
        from the mount table at registration or an earlier walk: `seen_at` is when, so a reader says "as of"), or
        "registration" (the reach provenance a person declared). Never a server, share or path. Two parameterised
        statements at most; a registry without the columns reads "not_recorded"."""
        s = normalize_slug(slug)
        if run_id:
            for r in self.query(
                    "SELECT survey_data FROM filesystem_surveys WHERE filesystem_slug = ? AND surveyed_at = ?",
                    (s, str(run_id))):
                m = _json_dict(_json_dict(_json_dict(r.get("survey_data")).get("walk_limits")).get("mount"))
                if str(m.get("fstype") or "").strip():
                    # what the walk said it read: it saw the mount's source, and the type alone can say less (macfuse)
                    kind, family = str(m.get("kind") or ""), str(m.get("family") or "")
                    if kind not in self.MOUNT_KINDS:
                        kind, family = self._mount_kind_of(m["fstype"])
                    return {"kind": kind, "family": family, "fstype": str(m["fstype"]), "source": "walk",
                            "seen_at": str(run_id)}
        for r in self.query("SELECT * FROM file_systems WHERE slug = ?", (s,)):
            fstype = str(r.get("mount_fstype") or "").strip()
            if fstype:
                kind, family = self._mount_kind_of(fstype, r.get("mount_server"))
                return {"kind": kind, "family": family, "fstype": fstype, "source": "file_system",
                        "seen_at": str(r.get("mount_seen_at") or "")}
            declared = str(r.get("mount_kind") or "").strip().lower()
            if declared in self.MOUNT_KIND_FAMILY:
                return {"kind": "network", "family": self.MOUNT_KIND_FAMILY[declared], "fstype": "",
                        "source": "registration", "seen_at": ""}
        return dict(self.NOT_RECORDED_MOUNT)

    #: What open data a step may read. `OPEN_DATA_PROFILE_STEP` is Resource Explorer's
    #: `resource_explorer.open_data.profile.STEP_KEY` and `OPEN_DATA_ENTITY` its `ENTITY_TYPE` (a test in RE pins them equal).
    OPEN_DATA_ENTITY = "open_data"
    OPEN_DATA_PROFILE_STEP = "external_data_profile"
    #: `resource_explorer.open_data.absence.NOT_REPORTED`: the publisher states nothing for it.
    NOT_REPORTED = "not_reported"
    #: The keys of one profiled distribution a step is given: what was read and the scope facts. Never a row, and never a
    #: column's profile (its sampled values): the scope facts carry, per date, coordinate or place-code column, only the
    #: earliest and latest dates, the grain and gaps, placeholder dates counted, coordinate limits and up to 50 distinct
    #: place codes. A key not named here is left out.
    OPEN_DATA_DISTRIBUTION_KEYS = ("name", "format", "state", "words", "rows", "sample_ratio", "scope_facts")
    #: The measures of each open data analysis's stored result a step is given, by analysis id: each analysis's own
    #: top-level keys (resource_explorer.open_data: licence_usable, cadence_kept, scope; a test in RE checks a stored result
    #: keeps none outside them). A key not named here, or an analysis not named here, is left out.
    OPEN_DATA_MEASURE_KEYS: ClassVar[dict[str, tuple[str, ...]]] = {
        "od_licence_usable": ("licences_read", "judged", "licence_id", "requirements"),
        "od_cadence_kept": ("cadence_checks", "judged", "verdict", "cadence", "observations", "placeholder", "allowed_days",
                            "worst_age_days", "worst_look", "days_since_modified", "longest_gap_days", "looks_interval_days",
                            "last_modified", "last_look"),
        "od_scope": ("stated", "period", "other_date_columns", "place", "placeholders", "unread_date_columns", "read"),
    }

    @staticmethod
    def _record_extra(record: dict, *keys: str) -> str | None:
        wanted = {k.lower() for k in keys}
        for item in record.get("extras") or []:
            if isinstance(item, dict) and str(item.get("key", "")).lower() in wanted and str(item.get("value") or "").strip():
                return str(item["value"]).strip()
        return None

    def _open_data_stated(self, record: dict) -> dict:
        """The period, places and cadence a publisher's record states, as `resource_explorer.open_data.fit.coverage_of`
        reads them (a test in RE pins the two equal; Resource Explorer's step host answers with that function itself):
        `{"period", "places", "cadence"}`, each `NOT_REPORTED` when the record states nothing."""
        record = record if isinstance(record, dict) else {}
        x = self._record_extra
        start = x(record, "temporal_start", "temporal_coverage_start", "temporal_coverage_from", "time_period_start")
        end = x(record, "temporal_end", "temporal_coverage_end", "temporal_coverage_to", "time_period_end")
        span = x(record, "temporal_coverage", "time_period", "temporal")
        period = f"{start} to {end}" if start and end else (span or start or end or self.NOT_REPORTED)
        place = x(record, "spatial_coverage", "geographic_coverage", "spatial_text", "spatial", "geographic_location")
        cadence = x(record, "update_frequency", "frequency", "accrual_periodicity")
        return {"period": period, "places": place or self.NOT_REPORTED, "cadence": cadence or self.NOT_REPORTED}

    def open_data_facts(self, slug: str) -> dict:
        """What the host holds about one open dataset: `{"found", "record", "profile", "results"}`, as the seam
        (`trellis_analytics.readers.OdsRead.open_data_facts`) says. From the stored record, the newest stored profile
        run and the stored open data results only: no portal call. Of a profiled distribution only
        `OPEN_DATA_DISTRIBUTION_KEYS` are kept and of a result's measures only `OPEN_DATA_MEASURE_KEYS`, so never a row
        or a column's sampled values (the scope facts' dates, limits and up to 50 place codes are the most a step sees of
        a column). Three parameterised statements."""
        s = str(slug)
        rows = self.query(
            "SELECT title, publisher, licence_id, attribution, share_alike, commercial, modified, record_json, retrieved_at "
            "FROM open_data WHERE slug = ?", (s,))
        if not rows:
            return {"found": False}
        r = rows[0]
        flag = lambda v: {"true": True, "false": False}.get(str(v), self.NOT_REPORTED)  # as the store decodes it
        nr = self.NOT_REPORTED
        record = {"title": r.get("title") or nr, "publisher": r.get("publisher") or nr, "licence_id": r.get("licence_id") or nr,
                  "licence": {"attribution": flag(r.get("attribution")), "share_alike": flag(r.get("share_alike")),
                              "commercial": flag(r.get("commercial"))},
                  "modified": r.get("modified") or nr, "stated": self._open_data_stated(_json_dict(r.get("record_json"))),
                  "retrieved_at": r.get("retrieved_at") or nr}
        profile = None
        for p in self.query(
                "SELECT surveyed_at, metrics FROM step_runs WHERE slug = ? AND step_key = ? AND entity_type = ? "
                "ORDER BY surveyed_at DESC, id DESC LIMIT 1", (s, self.OPEN_DATA_PROFILE_STEP, self.OPEN_DATA_ENTITY)):
            m = _json_dict(p.get("metrics"))
            dists = [d for d in m.get("distributions") or [] if isinstance(d, dict)]
            profile = {"ran_at": m.get("ran_at") or p.get("surveyed_at"),
                       "distributions": [{k: d[k] for k in self.OPEN_DATA_DISTRIBUTION_KEYS if k in d} for d in dists]}
        results: dict[str, dict] = {}
        for a in self.query(
                "SELECT step_key, result_state, summary, measured_at, detail_json FROM step_annotations "
                "WHERE entity_type = ? AND slug = ? ORDER BY measured_at DESC, id DESC", (self.OPEN_DATA_ENTITY, s)):
            if a["step_key"] in results:        # the newest of each, as the dataset page reads it
                continue
            measures = _json_dict(_json_dict(_json_dict(a.get("detail_json")).get("additionalProperties")).get("measures"))
            keep = self.OPEN_DATA_MEASURE_KEYS.get(a["step_key"], ())
            results[a["step_key"]] = {"state": a.get("result_state") or "", "summary": a.get("summary") or "",
                                      "measured_at": str(a.get("measured_at") or ""),
                                      "measures": {k: measures[k] for k in keep if k in measures}}
        return {"found": True, "record": record, "profile": profile, "results": results}

    def filesystem_walk_not_walked(self, slug: str, run_id: str) -> dict | None:
        """The directories one walk run did not enter, by noise name (`{".git": 3, "node_modules": 12}`), from the stored
        walk row whose time is the run's. `{}` when the walk recorded the count and skipped nothing; None when no stored
        walk row for the run records it (a walk before the count was kept: cannot tell). Names of noise directories
        only, never a path. One parameterised statement."""
        for r in self.query(
                "SELECT survey_data FROM filesystem_surveys WHERE filesystem_slug = ? AND surveyed_at = ?",
                (normalize_slug(slug), str(run_id))):
            limits = _json_dict(_json_dict(r.get("survey_data")).get("walk_limits"))
            by_name = limits.get("not_walked_by_name")
            if isinstance(by_name, dict):
                return {str(k): int(v) for k, v in by_name.items() if isinstance(v, int)}
        return None

    #: The step runs that open a file system's files after the walk (the walk's own hashing is in the walk rows).
    OWN_READ_STEPS = ("file_profiles", "narrative_docs", "file_data_class_match")

    def filesystem_own_reads(self, slug: str, since: str = "") -> list[dict]:
        """The runs in which Resource Explorer itself opened this file system's files, oldest first, recorded at or after
        `since` ("" = every run): `[{"step", "surveyed_at", "started_at"}]`. `surveyed_at` is the time the run was
        recorded; for a data-file profile that is its start, for the narrative and data-class runs it is their end, so
        `started_at` (from the run's own metrics, where the run kept it, else None) is when the files began to be read.
        Times only. One parameterised statement; an unreadable store raises `OdsUnreadable`, never `[]`."""
        marks = ", ".join("?" for _ in self.OWN_READ_STEPS)
        rows = self.query(
            f"SELECT step_key, surveyed_at, metrics FROM step_runs WHERE entity_type = 'filesystem' AND slug = ? "
            f"AND step_key IN ({marks})", (normalize_slug(slug), *self.OWN_READ_STEPS))
        # Compared as times, not text: a walk's run_id and a step run's surveyed_at can differ in form (fractional
        # seconds, an offset, a Z). A time that cannot be read is kept, never dropped: it cannot be told to be earlier.
        floor = _as_time(since) if since else None
        out = []
        for r in rows:
            at = _as_time(r.get("surveyed_at"))
            if floor is not None and at is not None and at < floor:
                continue
            started = _json_dict(r.get("metrics")).get("started_at")
            out.append((at is None, at or datetime.min, {"step": r["step_key"], "surveyed_at": r["surveyed_at"],
                                                         "started_at": started if isinstance(started, str) and started else None}))
        return [row for _, _, row in sorted(out, key=lambda t: (t[0], t[1], t[2]["step"]))]

    def filesystem_delta_logs(self, slug: str, walk_run_id: str) -> dict | None:
        """The Delta Lake logs the newest file-profile run of THIS walk replayed: `{"tables", "tables_read", "totals":
        {live, retired, outside, uncommitted, as_found}, "reasons": {reason: tables}}`, counts and reasons only (the
        run's per-table counts are not returned). None when no file-profile run of this walk replayed any (no run, a
        run of another walk, or a run before the log was read). One parameterised statement."""
        rows = self.query(
            "SELECT surveyed_at, metrics FROM step_runs WHERE entity_type = 'filesystem' AND slug = ? "
            "AND step_key = 'file_profiles'", (normalize_slug(slug),))
        best = None
        for r in rows:
            logs = _json_dict(_json_dict(r.get("metrics")).get("delta_logs"))
            if not logs or str(logs.get("walk_run_id") or "") != str(walk_run_id):
                continue
            at = _as_time(r.get("surveyed_at")) or datetime.min
            if best is None or at > best[0]:
                best = (at, logs)
        if best is None:
            return None
        logs = best[1]
        totals = _json_dict(logs.get("totals"))
        reasons = _json_dict(logs.get("reasons"))
        return {"tables": int(logs.get("tables") or 0), "tables_read": int(logs.get("tables_read") or 0),
                "totals": {k: int(totals.get(k) or 0) for k in ("live", "retired", "outside", "uncommitted", "as_found")},
                "reasons": {str(k): int(v) for k, v in reasons.items() if isinstance(v, int)},
                "per_table_kept": logs.get("per_table_kept", True) is not False}

    #: The files a walk hashed (`o`) whose hash still stands on the newest walk (`c`): listed there with the same size and
    #: modified time. One the newest walk does not list is gone, unless that walk may have stopped at a limit
    #: (`_STANDS_UNLISTED` is added then): not listing it says nothing. fs_duplicates applies the same rule to its own rows.
    _STANDS = ("FROM filesystem_walk_files o LEFT JOIN filesystem_walk_files c "
               "ON c.filesystem_slug = o.filesystem_slug AND c.run_id = ? AND c.file_path = o.file_path "
               "WHERE o.filesystem_slug = ? AND o.run_id = ? AND o.hash_state = 'hashed' "
               "AND ((c.file_path IS NOT NULL AND COALESCE(c.size_bytes, -1) = COALESCE(o.size_bytes, -1) "
               "AND COALESCE(c.modified_at, '') = COALESCE(o.modified_at, ''))")
    _STANDS_UNLISTED = " OR c.file_path IS NULL"

    def _hashed_walk(self, slug: str) -> tuple[str, str, str]:
        """(the newest walk that hashed, '' when none did; the newest walk; the `_STANDS` clause between the two)."""
        r = self.query("SELECT MAX(CASE WHEN hash_state = 'hashed' THEN run_id END) AS hashed_run, MAX(run_id) AS newest "
                       "FROM filesystem_walk_files WHERE filesystem_slug = ?", (slug,))[0]
        hashed, newest = str(r["hashed_run"] or ""), str(r["newest"] or "")
        capped = self.query("SELECT MAX(CASE WHEN survey_data LIKE ? THEN 1 ELSE 0 END) AS capped FROM filesystem_surveys "
                            "WHERE filesystem_slug = ? AND surveyed_at = ?", (self.CAPPED_TOKEN, slug, newest))[0]["capped"]
        return hashed, newest, self._STANDS + ("" if capped == 0 else self._STANDS_UNLISTED) + ")"

    def filesystem_hash_matches(self, slug: str, run_id: str) -> dict:
        """What the OTHER registered file systems hold of this run's content, by (hash, size), from each one's newest
        walk run that hashed (its newest walk run when none did), less the files its newest walk saw changed or no longer
        lists: `{"peers": [{filesystem_slug, run_id, hashed, hashed_then}], "matches": [{filesystem_slug, content_hash,
        size_bytes, files}]}`. `peers` is every other file system with walk rows, so "no other file system has hashes"
        (nothing to compare) is told apart from "compared and found nothing"; `hashed` counts the files whose hash still
        stands, `hashed_then` all that walk hashed. Empty files are never matched. Parameterised statements only, a few for
        each other file system."""
        s = normalize_slug(slug)
        peers: list[dict] = []
        matches: list[dict] = []
        for other in self.query("SELECT DISTINCT filesystem_slug FROM filesystem_walk_files WHERE filesystem_slug <> ? "
                                "ORDER BY filesystem_slug", (s,)):
            o = other["filesystem_slug"]
            hashed, newest, stands = self._hashed_walk(o)
            if not hashed:
                peers.append({"filesystem_slug": o, "run_id": newest, "hashed": 0, "hashed_then": 0})
                continue
            then = self.query("SELECT COUNT(*) AS n FROM filesystem_walk_files WHERE filesystem_slug = ? AND run_id = ? "
                              "AND hash_state = 'hashed'", (o, hashed))[0]["n"]
            now = self.query(f"SELECT COUNT(*) AS n {stands}", (newest, o, hashed))[0]["n"]
            peers.append({"filesystem_slug": o, "run_id": hashed, "hashed": int(now), "hashed_then": int(then)})
            matches += self.query(
                "SELECT o.filesystem_slug AS filesystem_slug, o.content_hash AS content_hash, o.size_bytes AS size_bytes, "
                f"COUNT(*) AS files {stands} "
                "AND o.size_bytes > 0 AND EXISTS (SELECT 1 FROM filesystem_walk_files m "
                "  WHERE m.filesystem_slug = ? AND m.run_id = ? AND m.hash_state = 'hashed' "
                "  AND m.content_hash = o.content_hash AND m.size_bytes = o.size_bytes) "
                "GROUP BY o.filesystem_slug, o.content_hash, o.size_bytes ORDER BY o.content_hash, o.size_bytes",
                (newest, o, hashed, s, str(run_id)))
        return {"peers": peers, "matches": matches}

    def registry_view(self):
        """A read-only stand-in for ProjectRegistry (needs the optional `re` extra; see registry_view.py)."""
        from trellis_analytics_re.registry_view import RegistryReadView
        return RegistryReadView(self.url)


def filesystem_hashes_standing(reader: OdsReader, slug: str) -> int:
    """How many files' hashes still stand: hashed on the newest walk that hashed, and seen unchanged by the newest walk. 0
    when no walk hashed, and when every file that was hashed has changed or gone since. For Resource Explorer itself, to
    know whether a comparison has anything to use: not a read a step may ask for."""
    s = normalize_slug(slug)
    hashed, newest, stands = reader._hashed_walk(s)
    return int(reader.query(f"SELECT COUNT(*) AS n {stands}", (newest, s, hashed))[0]["n"]) if hashed else 0
