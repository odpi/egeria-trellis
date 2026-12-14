"""Project Registry — SQLite-backed store for registered GitHub projects and databases."""
from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from collections.abc import Callable, Collection
from typing import Any, ClassVar, NamedTuple
from sqlalchemy import create_engine
from resource_explorer.survey_time import now_utc_iso

log = logging.getLogger(__name__)


def current_user_id() -> str:
    """The signed-in caller's user id, or `''` for shared/service work.

    The registry's single answer to "whose row is this". It reads RE's one
    identity ContextVar (`a2a_auth.current_caller`), set by the web
    `_identity_middleware`, by the A2A middleware, and by the CLI's
    `cli.session.activate()`.

    **Scoping lives here, in the registry layer, and not in the routes** —
    the plan's isolation matrix says so in as many words, and the reason is
    that a route is exactly the place a new endpoint forgets to do it. A
    method that takes `user_id=None` and resolves it here cannot be called
    without scoping; a route that has to remember can.

    `''` is the shared/legacy bucket: every row written before user scoping
    existed, plus anything a service-account path writes. It is a real value
    with a real meaning, not a null-shaped "unknown".
    """
    try:
        from resource_explorer.a2a_auth import caller
    except Exception:  # pragma: no cover - import cycle safety only
        return ""
    identity = caller()
    if identity is None or identity.auth_source == "anonymous":
        return ""
    return identity.user_id or ""


#: The shared/legacy bucket every scoped read falls back to.
SHARED_USER_ID = ""


class ProjectStatus(str, Enum):
    ACTIVE = "active"
    INDEXING = "indexing"
    PAUSED = "paused"
    ERROR = "error"


@dataclass
class ProjectGroup:
    """An umbrella grouping of related resources (repos, databases, filesystems)."""
    slug: str
    display_name: str
    description: str = ""
    created_at: str = field(default_factory=lambda: datetime.utcnow().isoformat())


@dataclass
class Project:
    slug: str
    display_name: str
    github_url: str
    description: str = ""
    homepage_url: str = ""
    docs_url: str = ""
    github_token_encrypted: str = ""  # encrypted; "" means use global token
    collections: list[str] = field(default_factory=list)
    status: ProjectStatus = ProjectStatus.ACTIVE
    last_indexed_at: str = ""
    last_stats_fetched_at: str = ""
    last_commit_sha: str = ""
    last_surveyed_at: str = ""  # mirrors DatabaseEntity/FileSystemEntity — "" = never surveyed
    last_profiled_at: str = ""  # last successful Coarse Profile refresh (IngestionPipeline.refresh_profile()) — "" = never profiled
    created_at: str = field(default_factory=lambda: datetime.utcnow().isoformat())
    error_message: str = ""
    subproject_path: str = ""   # relative subdir to index, e.g. "commands" — "" means full repo
    parent_slug: str = ""       # slug of the parent project when this is a sub-project
    extra_docs_paths: list[str] = field(default_factory=list)  # repo-relative paths outside subproject_path to ingest as docs/examples
    egeria_asset_guid: str = ""  # GUID of this project's own Asset in Egeria; "" = not yet published
    governance_state: str = "certified"
    group_slug: str = ""  # slug of the umbrella project group this repo belongs to; "" = ungrouped


@dataclass
class DatabaseServer:
    """Represents a PostgreSQL (or other) database server connection."""
    slug: str
    display_name: str
    db_type: str = "postgresql"
    host: str = "localhost"
    port: int = 5432
    description: str = ""
    db_user: str = ""
    db_password: str = ""
    egeria_host: str = ""   # hostname Egeria uses (e.g. host.docker.internal)
    egeria_url: str = ""
    egeria_server: str = ""
    egeria_user: str = ""
    egeria_password: str = ""
    status: ProjectStatus = ProjectStatus.ACTIVE
    registered_at: str = field(default_factory=lambda: datetime.utcnow().isoformat())
    error_message: str = ""
    group_slug: str = ""  # slug of the umbrella project group this server belongs to
    # A saved source remembers its last run (owner ruling 2026-10-01, FIND-
    # DATABASES-DIALOG-IMPLEMENTED.md): when it ran, and the resource_keys
    # ('host:port/name') it returned, so the next Run can say "n new since".
    # None = never run, which is NOT the same as "ran and found nothing" ([]).
    last_run_at: str | None = None
    last_run_candidates: list[str] | None = None


#: slugs already warned about this process (one WARNING per slug).
_UNREADABLE_LOGGED: set[str] = set()


@dataclass
class DatabaseEntity:
    """Represents a database in the registry."""
    slug: str
    display_name: str
    db_type: str  # "postgresql", "mysql", "oracle", etc.
    host: str       # hostname as seen from the local machine
    port: int
    database_name: str
    description: str = ""
    connection_ref: str = ""  # Reference to secrets store or connection config
    status: ProjectStatus = ProjectStatus.ACTIVE
    registered_at: str = field(default_factory=lambda: datetime.utcnow().isoformat())
    last_surveyed_at: str = ""
    egeria_asset_guid: str = ""  # GUID of the Database asset in Egeria
    error_message: str = ""
    # Stored connection credentials (plaintext — local dev tool)
    db_user: str = ""
    db_password: str = ""
    # Egeria-visible hostname for the DB server (e.g. host.docker.internal when DB is in Docker)
    egeria_host: str = ""
    # Stored Egeria connection details
    egeria_url: str = ""
    egeria_server: str = ""
    egeria_user: str = ""
    egeria_password: str = ""
    # Server this database belongs to (if registered via server discovery)
    server_slug: str = ""
    governance_state: str = "certified"
    group_slug: str = ""  # slug of the umbrella project group this database belongs to
    # Derived on read, never stored: "ok" | "none" | "unreadable". "unreadable"
    # = a stored password exists but cannot be decrypted (wrong/rotated key);
    # db_password is then "" and MUST NOT be used to connect.
    credential_status: str = "none"
    # UTC ISO seconds of the last recorded credential CHANGE (db_user or
    # password differing from what was stored). None = before this was recorded.
    credential_changed_at: str | None = None


@dataclass
class FileSystemEntity:
    """Represents a filesystem in the registry."""
    slug: str
    display_name: str
    local_mount_point: str
    canonical_mount_point: str = ""
    description: str = ""
    status: ProjectStatus = ProjectStatus.ACTIVE
    registered_at: str = field(default_factory=lambda: datetime.utcnow().isoformat())
    last_surveyed_at: str = ""
    egeria_asset_guid: str = ""  # GUID of the FileSystem asset in Egeria
    error_message: str = ""
    # Stored Egeria connection details
    egeria_url: str = ""
    egeria_server: str = ""
    egeria_user: str = ""
    egeria_password: str = ""
    # None until a survey counts them: 0 would read "none found" (review of #1204). Rows stored 0 before this stay 0.
    file_count: int | None = None
    data_file_count: int | None = None
    governance_state: str = "certified"
    group_slug: str = ""  # slug of the umbrella project group this filesystem belongs to
    # Remote reach (outcome 3, S3 slice 2026-11-02; FILE_SYSTEMS_REMOTE_REACH_COLUMNS). A local mount reads "local".
    # No secret is ever a column here: a stored key lives in the `.omsecrets` store, named by `credential_ref`.
    protocol: str = "local"
    endpoint_url: str = ""
    region: str = ""
    bucket: str = ""
    root_prefix: str = ""
    path_style: bool = False
    tls_verify: bool = True
    credential_kind: str = ""       # none | secret_ref | profile (blank for a local mount)
    credential_ref: str = ""        # the secrets-store reference, or the host profile's name
    access_key_id: str = ""         # W42: the key id's TAIL only ("…XXXX", s3.key_tail), never the whole id
    # Reach provenance and the lab flag (BRIEF-RE-REACH-PROVENANCE-2026-11-30; FILE_SYSTEMS_REACH_PROVENANCE_COLUMNS).
    # All optional and never guessed: '' is "not recorded" (reach_provenance). Host names only, never an address.
    reach_mode: str = ""            # local | copy | mount | object | remote_worker
    reach_host: str = ""
    mount_kind: str = ""            # local | nfs4 | smb | sshfs | other (with mount)
    copied_at: str = ""             # UTC ISO (with copy)
    copy_source: str = ""           # host:path (with copy)
    lab_no_egeria: bool = False     # RE-led only; nothing is sent to Egeria (lab_mode)
    # Where a local path really comes from (mount_source; FILE_SYSTEMS_MOUNT_SOURCE_COLUMNS): DETECTED from the mount
    # table at registration, checked before files are read. '' = not recorded yet (recorded on the next walk).
    # Server and share only: the user part of a network source is never kept.
    mount_fstype: str = ""
    mount_server: str = ""
    mount_share: str = ""
    mount_point: str = ""
    mount_seen_at: str = ""


@dataclass
class ActivityEntry:
    id: str
    ts: str
    operation: str    # 'scout' | 'survey' | 'catalog' | 'publish' | 'discover' | 'rfa' | 'refresh' | 'analysis_run'
    intent: str       # 'scouting' | 'assessment' | 'discovery' | 'enrichment'
    entity_type: str  # 'repo' | 'database' | 'server' | 'filesystem' | 'file'
    entity_slug: str
    entity_name: str = ""
    entity_location: str = ""
    status: str = "ok"  # 'running' | 'ok' | 'error' | 'pending'
    summary: str = ""
    detail: str = ""
    items: list[dict] = field(default_factory=list)
    annotations: list[dict] = field(default_factory=list)


def _edit_value(key: str, value) -> str:
    if key == "lab_no_egeria":
        return "on" if value else "off"
    return repr(value) if value != "" else "''"


def _edit_detail(changed: dict, by: str = "") -> str:
    """"field old → new" per change, one per line; a description is named without its text."""
    lines = []
    for key, (old, new) in changed.items():
        if key == "description":
            lines.append("description " + ("cleared" if not new else ("set" if not old else "changed")))
        else:
            lines.append(f"{key} {_edit_value(key, old)} → {_edit_value(key, new)}")
    if by:
        lines.append(f"by {by}")
    return "\n".join(lines)


def _edit_summary(changed: dict) -> str:
    if "lab_no_egeria" in changed:
        lab = ("lab mode set (RE-led only; nothing is sent to Egeria)" if changed["lab_no_egeria"][1]
               else "lab mode cleared (Egeria may lead again)")
        rest = [k for k in changed if k != "lab_no_egeria"]
        return lab + (f"; edited {', '.join(rest)}" if rest else "")
    return "edited " + ", ".join(changed)


def _json_sanitize(obj):
    """Replace NaN/Infinity with None recursively.

    Survey data computed with pandas (e.g. null-rate stats) can contain NaN,
    which json.dumps accepts by default but Starlette's JSONResponse rejects
    (allow_nan=False) — so a value that round-tripped fine into SQLite would
    500 on the way back out over the API. Applied on read so already-stored
    rows self-heal without needing a re-survey.
    """
    if isinstance(obj, dict):
        return {k: _json_sanitize(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_json_sanitize(v) for v in obj]
    if isinstance(obj, float) and not math.isfinite(obj):
        return None
    return obj


class RowWrapper:
    def __init__(self, description, row_tuple):
        self._keys = [col[0] for col in description] if description else []
        self._values = row_tuple
        self._dict = dict(zip(self._keys, self._values))

    def __getitem__(self, key):
        if isinstance(key, int):
            return self._values[key]
        return self._dict[key]

    def keys(self):
        return self._keys

    def values(self):
        return self._values

    def items(self):
        return self._dict.items()

    def __iter__(self):
        return iter(self._keys)

    def get(self, key, default=None):
        return self._dict.get(key, default)

    def __repr__(self):
        return repr(self._dict)


#: How long a claimed outbox row stays claimed before another drainer may take
#: it. A drainer that is killed mid-row — which is exactly what happened on
#: 2026-09-02, when a batch republish was pkill'd after stalling the Egeria
#: platform — would otherwise strand its rows in 'running' forever, and the
#: retry machinery would never see them again. Long enough that a slow-but-live
#: create is not stolen from underneath its owner: the slowest single element
#: observed is well under a minute, and a whole 200-row batch under ten.
CLAIM_LEASE_SECONDS = 1800

#: The payload key that marks an outbox row as enqueued inside a pressed run (2026-10-23): `"as_presser": true`. Only
#: that run's own inline drain, as the person who pressed, applies such a row (`claim_due_outbox_elements`).
AS_PRESSER_KEY = "as_presser"
#: The claim's text rule for that key (`_as_presser_sql`, `ESCAPE '!'`): the quoted key, `_` matched literally.
AS_PRESSER_LIKE = '%"' + AS_PRESSER_KEY.replace("_", "!_") + '"%'


class InvestigationPublishRunning(RuntimeError):
    """A drain is writing one of this investigation's outbox rows to Egeria right now, so it cannot be deleted."""

    def __init__(self, slug: str, running: int):
        super().__init__(f"{running} publish row(s) for investigation {slug!r} are being written to Egeria now")
        self.slug, self.running = slug, running


class SchemaNotReady(RuntimeError):
    """RE_SCHEMA_MODE=external and the registry schema is not at this code's version (TR-112b).

    Scope: this covers the registry (`ProjectRegistry`) only. Four other stores still run their own DDL on first use,
    even in external mode: the metrics collector, trellis_feedback, trellis_vectorstore (including
    `CREATE EXTENSION vector`) and trellis_artifact_tree. Bringing them under the schema Job is TR-115
    (TR-112b part 2)."""


SCHEMA_MODES = ("auto", "external")


def schema_mode_from_env() -> str:
    """RE_SCHEMA_MODE, validated: "auto" (default) or "external". "apply" is never accepted from the environment (TR-112b)."""
    import os as _os
    mode = (_os.environ.get("RE_SCHEMA_MODE") or "auto").strip().lower()
    if mode not in SCHEMA_MODES:
        raise ValueError(f"RE_SCHEMA_MODE must be one of {', '.join(SCHEMA_MODES)}, not {mode!r}")
    return mode


class ConnectionWrapper:
    def __init__(self, raw_conn, is_postgres: bool, statement_counter: "list[int] | None" = None):
        self.raw_conn = raw_conn
        self.is_postgres = is_postgres
        # [n]: when set, every statement sent through this connection's cursors adds one (schema apply counts
        # the setup this way). None for every ordinary connection.
        self.statement_counter = statement_counter

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if exc_type is not None:
            self.raw_conn.rollback()
        else:
            self.raw_conn.commit()

    def execute(self, sql: str, params: Any = None):
        cursor = self.cursor()
        cursor.execute(sql, params)
        return cursor

    def executemany(self, sql: str, param_list: list):
        cursor = self.cursor()
        cursor.executemany(sql, param_list)
        return cursor

    def commit(self):
        self.raw_conn.commit()

    def close(self):
        self.raw_conn.close()

    def cursor(self):
        raw_cursor = self.raw_conn.cursor()
        if self.is_postgres:
            w = PostgresCursorWrapper(raw_cursor)
        else:
            w = SQLiteCursorWrapper(raw_cursor)
        w.statement_counter = self.statement_counter
        return w


class SQLiteCursorWrapper:
    statement_counter = None

    def __init__(self, raw_cursor):
        self.raw_cursor = raw_cursor

    def execute(self, sql: str, params: Any = None):
        if self.statement_counter is not None:
            self.statement_counter[0] += 1
        if params is None:
            self.raw_cursor.execute(sql)
        else:
            self.raw_cursor.execute(sql, params)
        return self

    def executemany(self, sql: str, param_list: list):
        self.raw_cursor.executemany(sql, param_list)
        return self

    def fetchone(self):
        row = self.raw_cursor.fetchone()
        if row is None:
            return None
        return RowWrapper(self.raw_cursor.description, row)

    def fetchall(self):
        rows = self.raw_cursor.fetchall()
        desc = self.raw_cursor.description
        return [RowWrapper(desc, r) for r in rows]

    @property
    def rowcount(self):
        return self.raw_cursor.rowcount


#: DDL for the repository (and later file-system) selection record, brief 2a. ONE additive, idempotent block:
#: CREATE ... IF NOT EXISTS only, no ALTER of an existing table, no data migration, no foreign keys. The text
#: carries no question mark and no colon-name token because the Postgres translator rewrites both (and
#: AUTOINCREMENT to SERIAL). Append-only: nothing in RE updates or deletes a row of it.
RESOURCE_SCOPE_EVENTS_DDL = (
    """
    CREATE TABLE IF NOT EXISTS resource_scope_events (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        resource_type   TEXT NOT NULL,
        resource_slug   TEXT NOT NULL,
        locator         TEXT NOT NULL DEFAULT '',
        kind            TEXT NOT NULL DEFAULT 'file',
        choice          TEXT NOT NULL DEFAULT '',
        action          TEXT NOT NULL DEFAULT 'set',
        source          TEXT NOT NULL DEFAULT 'person',
        proposal_rule   TEXT NOT NULL DEFAULT '',
        reason          TEXT NOT NULL DEFAULT '',
        author          TEXT NOT NULL,
        changed_at      TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_resource_scope_events_locator "
    "ON resource_scope_events(resource_type, resource_slug, locator, id)",
)

#: DDL for the per-file rows of a file system's walk, kept per run (Files build step 1, 2026-10-21). PROPOSED: it needs the
#: project owner's direct word before it is applied to the shared registry (any `ProjectRegistry()` on a Postgres URL runs it
#: at startup). Same rules as RESOURCE_SCOPE_EVENTS_DDL: ONE additive, idempotent block, CREATE ... IF NOT EXISTS only, no
#: ALTER of an existing table, no data migration, no question mark or colon-name token (the Postgres translator rewrites
#: both; AUTOINCREMENT becomes SERIAL).
#:
#: One row per file per walk. `run_id` is the walk's own time (`survey_data["surveyed_at"]`), so a run's rows join its
#: `filesystem_surveys` row on (filesystem_slug, surveyed_at = run_id). The rows hold what Egeria's Folder Survey does NOT
#: keep (owner, group, mode, a content hash under a size limit, folder depth); counts, classification and times that Egeria
#: keeps are not copied. `led_by` says who led that run's folder survey ('re' or 'egeria') and `egeria_report_guid` is the
#: Egeria folder-survey SurveyReport those counts live in when Egeria led ('' when Resource Explorer led: there is no Egeria
#: report to point at). `hash_state` says why a row has no hash. Retention: the newest WALK_RUNS_KEPT runs per file system
#: are kept; writing a run removes older ones in the same transaction, and removing the file system removes them all.
FILESYSTEM_WALK_FILES_DDL = (
    """
    CREATE TABLE IF NOT EXISTS filesystem_walk_files (
        id                  INTEGER PRIMARY KEY AUTOINCREMENT,
        filesystem_slug     TEXT NOT NULL,
        run_id              TEXT NOT NULL,
        file_path           TEXT NOT NULL,
        folder_path         TEXT NOT NULL DEFAULT '',
        folder_depth        INTEGER NOT NULL DEFAULT 0,
        size_bytes          BIGINT DEFAULT NULL,
        modified_at         TEXT DEFAULT '',
        accessed_at         TEXT,
        owner_name          TEXT DEFAULT '',
        group_name          TEXT DEFAULT '',
        mode_octal          TEXT DEFAULT '',
        world_readable      INTEGER DEFAULT NULL,
        content_hash        TEXT DEFAULT '',
        hash_state          TEXT NOT NULL DEFAULT 'not_attempted',
        led_by              TEXT NOT NULL DEFAULT 're',
        egeria_report_guid  TEXT NOT NULL DEFAULT '',
        UNIQUE(filesystem_slug, run_id, file_path),
        FOREIGN KEY (filesystem_slug) REFERENCES file_systems(slug)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_fs_walk_files_folder "
    "ON filesystem_walk_files(filesystem_slug, run_id, folder_path)",
    "CREATE INDEX IF NOT EXISTS idx_fs_walk_files_hash "
    "ON filesystem_walk_files(content_hash, size_bytes) WHERE hash_state = 'hashed'",
)

#: DDL for a file system's data-file column profiles, kept per run (Files build step 5, `file_profiles`; the project
#: owner's go 2026-10-23, "Files 5: new table"). Same rules as RESOURCE_SCOPE_EVENTS_DDL: ONE additive, idempotent
#: statement, CREATE TABLE IF NOT EXISTS only, no ALTER of an existing table, no index beyond the UNIQUE key, no data
#: migration, no question mark or colon-name token (the Postgres translator rewrites both).
#:
#: One row per column per data file per run; a file that has no column rows (not read, not permitted, not installed,
#: submitted to Egeria and not read back yet, or read with no columns) has ONE row with `column_name = ''` and
#: `ordinal = 0` carrying its `state`, so every data file of the walk is a row and nothing is skipped silently. The
#: measures are NULL whenever they were not measured (never 0). `run_id` is the profile run's own time; the run's
#: `step_runs` row is (entity_type 'filesystem', slug, step_key 'file_profiles', surveyed_at = run_id) and holds what
#: the run measured about itself (bytes read, seconds, which walk it profiled, Egeria's engine actions).
#: `stats_source` is 'resource-explorer' or 'egeria:<report guid>' (`egeria_report_guid` repeats the GUID for joins).
#: Retention: the newest file_profiles.RUNS_KEPT runs per file system; removing the file system removes them all.
FILESYSTEM_FILE_COLUMNS_DDL = (
    """
    CREATE TABLE IF NOT EXISTS filesystem_file_columns (
        filesystem_slug        TEXT NOT NULL,
        run_id                 TEXT NOT NULL,
        file_path              TEXT NOT NULL,
        column_name            TEXT NOT NULL DEFAULT '',
        ordinal                INTEGER NOT NULL DEFAULT 0,
        declared_type          TEXT NOT NULL DEFAULT '',
        inferred_general_type  TEXT NOT NULL DEFAULT '',
        record_ct              BIGINT DEFAULT NULL,
        value_ct               BIGINT DEFAULT NULL,
        null_ct                BIGINT DEFAULT NULL,
        distinct_ct            BIGINT DEFAULT NULL,
        min_text               TEXT DEFAULT NULL,
        max_text               TEXT DEFAULT NULL,
        min_len                INTEGER DEFAULT NULL,
        max_len                INTEGER DEFAULT NULL,
        sample_ratio           REAL DEFAULT NULL,
        stats_source           TEXT NOT NULL DEFAULT '',
        egeria_report_guid     TEXT NOT NULL DEFAULT '',
        egeria_datafield_guid  TEXT NOT NULL DEFAULT '',
        state                  TEXT NOT NULL DEFAULT 'measured',
        UNIQUE(filesystem_slug, run_id, file_path, column_name)
    )
    """,
)

#: DDL for repo_branch_runs (TR-132 C1): which REFS of a repository a survey run measured or listed. One row per ref per run:
#: the ref the survey READ (tier 'surveyed': its name, kind and commit, so a result says which branch, tag or commit it is about) and
#: every other branch the GitHub API listed (tier 'listed': metadata only, nothing was read). 'catalogued' is for C2. Same rules as
#: the other additive tables here: ONE idempotent block, CREATE ... IF NOT EXISTS only, no ALTER of an existing table, no data
#: migration, no foreign keys, no question mark or colon-name token. It is created by `resource-explorer schema apply` (the marker's
#: fingerprint follows this block), never by a pod in external mode. NULL means not known or not applicable (`protected`, and the
#: three C2 columns `compared_to`, `changed_paths`, `deleted_paths`), never false or empty; `egeria_folder_guid` and `words` are
#: filled when the Branch classification is set on the default branch's root folder or declined, in words.
#: Retention: the newest REPO_BRANCH_RUNS_KEPT runs per repository; removing the repository removes them all.
REPO_BRANCH_RUNS_KEPT = 10
REPO_BRANCH_RUNS_DDL = (
    """
    CREATE TABLE IF NOT EXISTS repo_branch_runs (
        slug               TEXT NOT NULL,
        run_id             TEXT NOT NULL,
        ref_name           TEXT NOT NULL,
        ref_kind           TEXT NOT NULL DEFAULT 'branch',
        surveyed_commit    TEXT NOT NULL DEFAULT '',
        tier               TEXT NOT NULL DEFAULT 'listed',
        is_default         INTEGER NOT NULL DEFAULT 0,
        protected          INTEGER DEFAULT NULL,
        compared_to        TEXT DEFAULT NULL,
        changed_paths      TEXT DEFAULT NULL,
        deleted_paths      TEXT DEFAULT NULL,
        egeria_folder_guid TEXT DEFAULT NULL,
        words              TEXT NOT NULL DEFAULT '',
        recorded_at        TEXT NOT NULL,
        UNIQUE(slug, run_id, ref_name, ref_kind)
    )
    """,
)

#: DDL for the annotations of a user step run by RE (extensibility brief 2c; the project owner chose a dedicated
#: table, 2026-10-13). Same rules as RESOURCE_SCOPE_EVENTS_DDL: ONE additive, idempotent block, CREATE ... IF
#: NOT EXISTS only, no ALTER of an existing table, no data migration, no foreign keys, no question mark or
#: colon-name token (the Postgres translator rewrites both; AUTOINCREMENT becomes SERIAL).
#:
#: One row per annotation. `run_id` is the run's own time, the executor's `surveyed_at`, so the run's
#: `step_runs` row is (entity_type, slug, step_key, surveyed_at = run_id): that is the step_runs link (the
#: step_runs row is written after the step returns, so no id exists to store when these rows are written).
#: `result_state` is the envelope's state, a column so a reader can filter on it; the whole envelope stays in
#: `detail_json.additionalProperties`. The unique key makes a re-run of the same run write nothing new.
STEP_ANNOTATIONS_DDL = (
    """
    CREATE TABLE IF NOT EXISTS step_annotations (
        id               INTEGER PRIMARY KEY AUTOINCREMENT,
        entity_type      TEXT NOT NULL,
        slug             TEXT NOT NULL,
        step_key         TEXT NOT NULL,
        package          TEXT NOT NULL DEFAULT '',
        producer_version TEXT NOT NULL DEFAULT '',
        run_id           TEXT NOT NULL,
        annotation_type  TEXT NOT NULL DEFAULT '',
        scope            TEXT NOT NULL,
        result_state     TEXT NOT NULL DEFAULT '',
        summary          TEXT NOT NULL DEFAULT '',
        explanation      TEXT NOT NULL DEFAULT '',
        measured_at      TEXT NOT NULL DEFAULT '',
        detail_json      TEXT NOT NULL DEFAULT '{}',
        created_at       TEXT NOT NULL,
        UNIQUE (entity_type, slug, step_key, run_id, scope)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_step_annotations_latest "
    "ON step_annotations(entity_type, slug, step_key, measured_at)",
    "CREATE INDEX IF NOT EXISTS idx_step_annotations_state "
    "ON step_annotations(entity_type, slug, step_key, result_state)",
)


#: DDL for a table result's rows (B1, DESIGN-B1-MEMBER-SCOPED-TABLE-RESULT-2026-11-02 §4; record:
#: docs/ddl-analysis-table-rows.md). Same rules as RESOURCE_SCOPE_EVENTS_DDL: ONE additive, idempotent block, CREATE ...
#: IF NOT EXISTS only, no ALTER of an existing table, no data migration, no foreign keys.
#:
#: One row per member of a resource (a column, a file, a dataset) for one run of one analysis whose declaration is a
#: table result. EVERY row is stored: the declaration's `max_rows` caps what is SHOWN, never what is kept. `run_id` is
#: the run's own time (the executor's `surveyed_at`), as in step_annotations. `row_key` is the row's declared key
#: fields as a JSON array, so a reader finds one member without parsing `row_json`; `row_no` is the step's order,
#: which is the declared order. The key carries the resource and the analysis as well as the run: two analyses of one
#: survey share its `surveyed_at` (Architect, 2026-11-02: accepted, run first so the key also serves "this run's rows").
ANALYSIS_TABLE_ROWS_DDL = (
    """
    CREATE TABLE IF NOT EXISTS analysis_table_rows (
        run_id         TEXT NOT NULL,
        analysis_id    TEXT NOT NULL,
        resource_kind  TEXT NOT NULL,
        slug           TEXT NOT NULL,
        row_no         INTEGER NOT NULL,
        row_key        TEXT NOT NULL,
        row_json       JSONB NOT NULL,
        PRIMARY KEY (run_id, resource_kind, slug, analysis_id, row_no)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_analysis_table_rows_member "
    "ON analysis_table_rows(analysis_id, slug, row_key)",
)


#: DDL for what a layout conformance run keeps for drift between runs (RE layout L3; record: docs/ddl-layout-findings-runs.md).
#: Same rules as RESOURCE_SCOPE_EVENTS_DDL: ONE additive, idempotent block, CREATE ... IF NOT EXISTS only, no ALTER of an
#: existing table, no data migration, no foreign keys, no question mark or colon-name token.
#:
#: One row per (file system, run of the `fs_layout_conformance` step, chosen profile), and one row with profile_id '' for a
#: run that checked nothing (too many files, no walk, no profile chosen, unreadable rows). `run_id` is the run's own time,
#: as in step_annotations. `record_json` holds, for a checked profile, its `profile` and `configuration` records and its
#: slimmed conformance and part findings (paths among them: kept in RE, never published). Only the latest
#: LAYOUT_FINDINGS_KEEP_RUNS runs per file system are kept; older rows are deleted when a run is recorded.
LAYOUT_FINDINGS_RUNS_DDL = (
    """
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
    )
    """,
    ("CREATE INDEX IF NOT EXISTS idx_layout_findings_runs_slug "
     "ON layout_findings_runs(slug, run_id)"),
)

#: Runs of the layout conformance step kept per file system for drift (RE layout L3): the newest and the one before it.
LAYOUT_FINDINGS_KEEP_RUNS = 2


#: DDL for the newest comparison of Egeria's layout findings with Resource Explorer's (RE layout L5; record:
#: docs/ddl-layout-comparisons.md; cleared by the Planner and the Reviewer, 2026-12-11). Same rules as
#: LAYOUT_FINDINGS_RUNS_DDL: ONE additive, idempotent block, CREATE ... IF NOT EXISTS only, no ALTER of an existing table,
#: no data migration, no foreign keys. The Postgres translator rewrites every question mark and colon-name token in the
#: WHOLE string, comments included, so the column notes live here and never inside the SQL.
#:
#: One row per (file system, profile): the newest press replaces it (`record_layout_comparison`, an upsert, so two
#: overlapping presses never fail on the unique key). `compared_at` is the press run's time (UTC ISO): the row is a past
#: result, said "as of" that time. `report_guid` and `report_time` name the Egeria survey report compared ('' for an
#: absence state reached before a report); `egeria_fingerprint` is the root change fingerprint read from THAT report and
#: `re_fingerprint` the one Resource Explorer's walk computed (equal when state is compared; both kept so "changed" can be
#: explained). `layout_qualified_name` is the bound layout the reader picked, `profile_version` the profile's version.
#: `state` is a layout_compare state, `counts_json` the agree, known gap and disagreement counts, and `result_json`
#: compare()'s whole result (paths among it: kept in Resource Explorer, never published).
LAYOUT_COMPARISONS_DDL = (
    """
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
    )
    """,
    ("CREATE INDEX IF NOT EXISTS idx_layout_comparisons_slug "
     "ON layout_comparisons(slug)"),
)

#: The columns `record_layout_comparison` writes, besides slug and profile_id.
LAYOUT_COMPARISON_FIELDS = ("profile_version", "layout_qualified_name", "compared_at", "report_guid", "report_time",
                            "egeria_fingerprint", "re_fingerprint", "state", "counts_json", "result_json")


#: DDL for a repository's contributor lists (REVIEW-QUESTIONS-AND-ANALYTICS-2026-10-22.md, addendum 1 (b); the project owner's go 2026-10-23, "Yes,
#: build it"). Same rules as RESOURCE_SCOPE_EVENTS_DDL: ONE additive, idempotent CREATE TABLE IF NOT EXISTS, no ALTER of
#: an existing table, no data migration, no foreign key, no question mark or colon-name token (the Postgres translator
#: rewrites both; AUTOINCREMENT becomes SERIAL).
#:
#: Two lists, kept per fetch like the walk rows (`contributors.FETCHES_KEPT` per list): `list_window` is `months_12`
#: (commits by git author in the last 365 days, `source` github:commits) or `all_time` (GitHub's contributions by linked
#: account, `source` github:contributors). The column is `list_window`, not `window`: WINDOW is a reserved word in
#: Postgres. Rank 0 is the FETCH's own row (no login; `commits` is the total counted), so "fetched, nothing there" is a
#: stored fact and never the same as "never fetched"; ranks 1..N are the contributors. `capped` is '' when the list was
#: read whole, otherwise where the call cap stopped it (the oldest commit date reached for months_12, "rows N" for
#: all_time). `lookback_days` is 365 for months_12 and NULL for all_time (it has no lookback).
PROJECT_CONTRIBUTORS_DDL = (
    """
    CREATE TABLE IF NOT EXISTS project_contributors (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        project_slug   TEXT NOT NULL,
        list_window    TEXT NOT NULL,
        rank           INTEGER NOT NULL,
        login          TEXT NOT NULL DEFAULT '',
        display_name   TEXT NOT NULL DEFAULT '',
        author_email   TEXT NOT NULL DEFAULT '',
        commits        INTEGER NOT NULL DEFAULT 0,
        share          DOUBLE PRECISION NOT NULL DEFAULT 0,
        is_bot         INTEGER NOT NULL DEFAULT 0,
        fetched_at     TEXT NOT NULL,
        lookback_days  INTEGER DEFAULT NULL,
        source         TEXT NOT NULL,
        capped         TEXT NOT NULL DEFAULT '',
        UNIQUE (project_slug, list_window, fetched_at, rank)
    )
    """,
)

#: DDL for the record of Egeria metadata resets (the 2026-10-23 Egeria reset plan (architect rulings b and c); the project
#: owner's word 2026-10-23: "Yes, the egeria_resets table is approved"). Same rules as RESOURCE_SCOPE_EVENTS_DDL: ONE
#: additive, idempotent CREATE TABLE IF NOT EXISTS, no ALTER of an existing table, no index, no data migration, no
#: foreign key, no question mark or colon-name token (the Postgres translator rewrites both; AUTOINCREMENT becomes
#: SERIAL).
#:
#: One row per reset of Egeria's metadata database, written ONCE by the coordinator after the reset
#: (`resource-explorer registry record-egeria-reset`, `ProjectRegistry.record_egeria_reset`), never by a screen.
#: `reset_at` is the reset time (UTC). Every proof row read before the latest `reset_at` is history: the status
#: derivations say "published before the <date> reset · not in Egeria now" for it and never ✓. Append-only.
#: A reset time the record accepts: a date AND a time AND `Z` or an explicit offset (fix round 1: a bare date or a
#: naive time would be read as UTC silently).
_RESET_AT_WITH_ZONE = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|z|[+-]\d{2}:?\d{2})$")
#: The `note` prefix a correction writes (`record_egeria_reset(supersedes=<id>)`); the named row stops counting.
_SUPERSEDES_NOTE = re.compile(r"^supersedes #(\d+)")
EGERIA_RESETS_DDL = (
    """
    CREATE TABLE IF NOT EXISTS egeria_resets (
        id                   INTEGER PRIMARY KEY AUTOINCREMENT,
        reset_at             TEXT NOT NULL,
        old_platform_digest  TEXT,
        new_platform_digest  TEXT,
        old_commit           TEXT,
        new_commit           TEXT,
        recorded_by          TEXT,
        note                 TEXT
    )
    """,
)

#: DDL for the API reference of a repository (owner ruling 2026-10-15: the fetched and committed specs live in
#: proper tables so elements can be filtered and analysed by path and string). Same rules as the two blocks
#: above: ONE additive, idempotent block, CREATE ... IF NOT EXISTS only, no ALTER of an existing table, no data
#: migration, no foreign keys (children are deleted by document id in the same transaction that replaces them),
#: no question mark or colon-name token (the Postgres translator rewrites both; AUTOINCREMENT becomes SERIAL).
#:
#: api_reference_documents  one row per described document: a committed spec file (`source` committed_spec), the
#:     registered running instance (`running_instance`: at most one current row per repository, its `origin` is
#:     the registered URL; `registered_by/at`, `cleared_by/at` and `status` cleared keep the audit), or a capture
#:     marker (`status` captured, origin __capture__, so "never looked" and "looked, found none" differ).
#:     `superseded_at` IS NULL marks the current rows. `meta_json` carries the document-level facts that are not
#:     rows (base paths, security schemes, tag descriptions, notes).
#: api_reference_operations one row per operation (an HTTP operation now; an MCP tool/prompt/resource later via
#:     `kind`/`kind_detail`), with the filterable columns lifted out (`path`, `normalised_path`, `method`,
#:     `operation_id`, `summary`, `tags_json`, `search_text` lower-cased) and the structured parts as JSON.
#: api_reference_schemas    one row per named schema of a document (capped per schema before it is stored).
#: Code-derived routes are NOT stored here: they are read live from project_code_markers.
API_REFERENCE_DDL = (
    """
    CREATE TABLE IF NOT EXISTS api_reference_documents (
        id             TEXT PRIMARY KEY,
        resource_type  TEXT NOT NULL DEFAULT 'repo',
        slug           TEXT NOT NULL,
        source         TEXT NOT NULL,
        origin         TEXT NOT NULL DEFAULT '',
        kind           TEXT NOT NULL DEFAULT 'http_api',
        status         TEXT NOT NULL DEFAULT 'ok',
        reason         TEXT NOT NULL DEFAULT '',
        spec_version   TEXT NOT NULL DEFAULT '',
        title          TEXT NOT NULL DEFAULT '',
        api_version    TEXT NOT NULL DEFAULT '',
        description    TEXT NOT NULL DEFAULT '',
        operation_count INTEGER NOT NULL DEFAULT 0,
        total_operations INTEGER NOT NULL DEFAULT 0,
        content_type   TEXT NOT NULL DEFAULT '',
        byte_count     BIGINT DEFAULT NULL,
        captured_at    TEXT NOT NULL,
        attempted_at   TEXT NOT NULL DEFAULT '',
        attempted_by   TEXT NOT NULL DEFAULT '',
        captured_by    TEXT NOT NULL DEFAULT '',
        registered_by  TEXT NOT NULL DEFAULT '',
        registered_at  TEXT NOT NULL DEFAULT '',
        cleared_by     TEXT NOT NULL DEFAULT '',
        cleared_at     TEXT NOT NULL DEFAULT '',
        superseded_at  TEXT DEFAULT NULL,
        meta_json      TEXT NOT NULL DEFAULT '{}'
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_api_ref_documents_current "
    "ON api_reference_documents(resource_type, slug, source, superseded_at)",
    """
    CREATE TABLE IF NOT EXISTS api_reference_operations (
        id               INTEGER PRIMARY KEY AUTOINCREMENT,
        document_id      TEXT NOT NULL,
        resource_type    TEXT NOT NULL DEFAULT 'repo',
        slug             TEXT NOT NULL,
        source           TEXT NOT NULL,
        seq              INTEGER NOT NULL DEFAULT 0,
        kind             TEXT NOT NULL DEFAULT 'http_api',
        kind_detail      TEXT NOT NULL DEFAULT '',
        op_key           TEXT NOT NULL,
        name             TEXT NOT NULL DEFAULT '',
        method           TEXT NOT NULL DEFAULT '',
        path             TEXT NOT NULL DEFAULT '',
        normalised_path  TEXT NOT NULL DEFAULT '',
        operation_id     TEXT NOT NULL DEFAULT '',
        summary          TEXT NOT NULL DEFAULT '',
        description      TEXT NOT NULL DEFAULT '',
        tags_json        TEXT NOT NULL DEFAULT '[]',
        deprecated       INTEGER NOT NULL DEFAULT 0,
        security_json    TEXT NOT NULL DEFAULT '[]',
        parameters_json  TEXT NOT NULL DEFAULT '[]',
        request_body_json TEXT DEFAULT NULL,
        request_schema   TEXT NOT NULL DEFAULT '',
        responses_json   TEXT NOT NULL DEFAULT '[]',
        response_schemas TEXT NOT NULL DEFAULT '',
        input_schema_json TEXT DEFAULT NULL,
        handler          TEXT NOT NULL DEFAULT '',
        handler_signature TEXT NOT NULL DEFAULT '',
        location         TEXT NOT NULL DEFAULT '',
        search_text      TEXT NOT NULL DEFAULT ''
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_api_ref_operations_slug_source "
    "ON api_reference_operations(resource_type, slug, source)",
    "CREATE INDEX IF NOT EXISTS idx_api_ref_operations_path "
    "ON api_reference_operations(normalised_path)",
    "CREATE INDEX IF NOT EXISTS idx_api_ref_operations_document "
    "ON api_reference_operations(document_id, seq)",
    "CREATE INDEX IF NOT EXISTS idx_api_ref_operations_operation_id "
    "ON api_reference_operations(operation_id)",
    """
    CREATE TABLE IF NOT EXISTS api_reference_schemas (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        document_id  TEXT NOT NULL,
        name         TEXT NOT NULL,
        schema_json  TEXT NOT NULL DEFAULT '{}'
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_api_ref_schemas_document "
    "ON api_reference_schemas(document_id, name)",
)


class PostgresCursorWrapper:
    statement_counter = None

    def __init__(self, raw_cursor):
        self.raw_cursor = raw_cursor

    def _translate_sql(self, sql: str) -> str:
        sql_trans = sql.replace('?', '%s')
        sql_trans = re.sub(r'(?<!:):([a-zA-Z_][a-zA-Z0-9_]*)', r'%(\1)s', sql_trans)
        sql_trans = re.sub(r'(?i)\bINTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT\b', 'SERIAL PRIMARY KEY', sql_trans)
        # GROUP_CONCAT(expr[, sep]) -> STRING_AGG(expr, sep) — Postgres has no
        # GROUP_CONCAT. Assumes a single, non-nested-comma argument (true of
        # every current call site); SQLite's default separator is ',',
        # matching STRING_AGG's required (no-default) separator argument.
        def _group_concat_to_string_agg(m):
            expr, sep = m.group(1), m.group(2) or "','"
            return f"STRING_AGG({expr}, {sep})"

        sql_trans = re.sub(
            r'(?i)\bGROUP_CONCAT\(\s*([^,()]+?)\s*(?:,\s*([^()]+?)\s*)?\)',
            _group_concat_to_string_agg,
            sql_trans,
        )
        return sql_trans

    def execute(self, sql: str, params: Any = None):
        if self.statement_counter is not None:
            self.statement_counter[0] += 1
        sql_trans = self._translate_sql(sql)
        if params is None:
            self.raw_cursor.execute(sql_trans)
        else:
            self.raw_cursor.execute(sql_trans, params)
        return self

    def executemany(self, sql: str, param_list: list):
        if not param_list:
            return self
        sql_trans = self._translate_sql(sql)
        self.raw_cursor.executemany(sql_trans, param_list)
        return self

    def fetchone(self):
        row = self.raw_cursor.fetchone()
        if row is None:
            return None
        return RowWrapper(self.raw_cursor.description, row)

    def fetchall(self):
        rows = self.raw_cursor.fetchall()
        desc = self.raw_cursor.description
        return [RowWrapper(desc, r) for r in rows]

    @property
    def rowcount(self):
        return self.raw_cursor.rowcount


#: `step_runs.step_key` prefix for a native Egeria survey launch -- the rest is
#: the Egeria process's qualifiedName (`configdata/technology_type_processes.yaml`).
#: A distinct namespace so no RE analysis step key can ever collide with one.
NATIVE_SURVEY_STEP_PREFIX = "egeria-native:"

#: runs ids already warned about as an unreadable engine_action target (once per process, not every sweep).
_UNREADABLE_ENGINE_ROWS_WARNED: set = set()


#: What a schedule row's `analysis_id` refers to. Running always goes through a
#: survey type by preference (a single analysis gets a single-step survey type,
#: so there is one way to run things rather than two) — TARGET_ANALYSIS remains
#: for the rows that predate that and for resource types with no authored
#: Survey Definitions.
TARGET_ANALYSIS = "analysis"
TARGET_SURVEY = "survey"


#: A finding row carrying this `label` WITHDRAWS its `scope_locator`: it states
#: that as of that `surveyed_at`, whatever used to propose this scope no longer
#: does. See `docs/architecture-recovery-scope-tombstoning.md` in
#: resource-explorer for the full design.
#:
#: A reserved LABEL rather than a check_name, so the registry stays
#: kind-agnostic — any analysis kind withdraws a scope the same way, and
#: `query_finding_scopes` needs one generic rule rather than a vocabulary of
#: per-kind exceptions.
#:
#: **Withdrawal is not deletion.** The rows stay, `query_findings` still returns
#: them, and `query_findings_all_runs` is untouched — the provenance view must
#: keep answering "who proposed what, ever" after the current answer changes.
WITHDRAWN_LABEL = "withdrawn"

#: Findings kinds that are read ACROSS runs on purpose (several independent
#: steps contribute rows at different times, via query_findings_all_runs), so
#: "latest run wins" must not be applied to their counts. Everything else is
#: current-run-only. See FINDINGS-SUPERSESSION-IMPLEMENTED.md.
ALL_RUNS_FINDING_KINDS = ("architecture_recovery", "architecture_decisions")


# ── Structured DB/FS detail tables: provenance and measurement state ────────

#: `source` values for the structured DB/FS detail tables. Rows are keyed by
#: (slug, surveyed_at, source) so a native Egeria survey and an RE-local
#: survey of the same resource on the same day coexist rather than overwrite
#: (multi-resource-questions-design.md §3 rule D).
SOURCE_LOCAL = "local"      #: RE's own surveyors computed this row.
SOURCE_EGERIA = "egeria"    #: materialised from a native Egeria survey report.

#: `state` values carried by every structured DB/FS detail row, and by
#: the coverage tables.
#:
#: These exist to keep "we could not measure this" separate from "we measured
#: it and there was nothing". Collapsing the two is the bug the
#: `find-absence-as-answer` skill is about, and both Egeria's Postgres
#: connector docs and this design doc (§5.1) call it out specifically: a
#: native Postgres survey that returns no schemas means the survey userId
#: lacked permission, NOT that the database has no schemas; an empty
#: `pg_stats` means ANALYZE has never run, NOT that the column holds no
#: values. A consumer that sees STATE_MEASURED with a zero count may say
#: "none"; for every other state it must say why instead.
STATE_MEASURED = "measured"
#: Measured successfully, and the answer is genuinely empty. Distinct from
#: every state below: this one, and only this one, licenses rendering "none".
STATE_EMPTY = "empty"
#: The survey user lacked permission to see this. Postgres reports it as
#: absence, which is why it must be recorded explicitly at capture time —
#: nothing downstream can recover the distinction later.
STATE_NOT_PERMITTED = "not_permitted"
#: The source of the measurement exists but has never been populated —
#: `pg_stats` before any ANALYZE, tuple counters after a stats reset.
#: Renders as "run ANALYZE", never as "no values".
STATE_NOT_COLLECTED = "not_collected"
#: The engine cannot provide this at all (design §5.1's capability
#: declaration): a DuckDB connection asked for `pg_stat_replication`.
STATE_NOT_SUPPORTED = "not_supported"
#: This measurement does not apply to what this row IS, regardless of engine
#: or capability — a view or foreign table's column, asked for a
#: `postgres_column_profile` sample. `TABLESAMPLE` is only valid against a
#: plain table or a materialized view (Postgres rejects it outright on a
#: view or foreign table), so there is no version of this engine, this
#: capability set, or this budget under which the measurement could ever be
#: taken. Distinct from `STATE_NOT_COLLECTED` on purpose: that state says
#: "nothing has read this yet, but could" (run ANALYZE, raise the budget);
#: this one says the underlying question has no answer for this kind of
#: relation, so re-running the same step again would not help. Found live
#: 2026-09-27/28 on `laz_local_adventureworks`: `postgres_column_profile`
#: attempted `TABLESAMPLE` on a view, Postgres rejected it, and — before
#: this state existed — the resulting SQL error aborted the connection's
#: transaction and silently failed every column sampled after it in the
#: same run (see `column_profile_step.py` and
#: `connection.py::execute_query_isolated`).
STATE_NOT_APPLICABLE = "not_applicable"
#: The step that would have measured this did not run in this survey — the
#: commonest case for a back-filled row, where the old blob simply never
#: carried the field.
STATE_NOT_MEASURED = "not_measured"
#: The row exists, and something WAS measured — but by the catalog-only
#: fallback (design: REPLY-DATABASE-CREDENTIAL-CAPABILITY-VISIBILITY.md §0,
#: ASK-DATABASE-CREDENTIAL-CAPABILITY-VISIBILITY.md #251), not by the normal
#: `information_schema` path. `PostgreSQLConnection._get_tables_for_schema()`
#: falls back to `pg_class`/`pg_attribute`/`pg_namespace` — catalog metadata
#: any connected role can read regardless of grants — for a table/column
#: `information_schema` came back thin on (no `SELECT` on the underlying
#: table). That gives a table/column NAME and a Postgres TYPE name for
#: certain, but never real PK/FK detail, `is_nullable`, `column_default` or
#: an exact comment (those lookups are themselves privilege-filtered), and
#: any row count attached to a catalog-only row is `pg_class.reltuples` — an
#: ANALYZE-time estimate, not a live count.
#:
#: Deliberately NOT in `STATES_WITHOUT_A_MEASUREMENT` below: a catalog-only
#: row is not absent, it is just less precise than one measured the normal
#: way. Collapsing "we have an approximate answer" into "we have nothing"
#: would be its own confident-wrong-answer shape, in the opposite direction
#: from the one this state exists to prevent.
STATE_CATALOG_ESTIMATE = "catalog_estimate"

#: Every state other than STATE_MEASURED/STATE_EMPTY/STATE_CATALOG_ESTIMATE
#: means the number beside it is absent rather than zero.
STATES_WITHOUT_A_MEASUREMENT = frozenset({
    STATE_NOT_PERMITTED,
    STATE_NOT_COLLECTED,
    STATE_NOT_SUPPORTED,
    STATE_NOT_MEASURED,
    STATE_NOT_APPLICABLE,
})

# ── whose statistics, and as of when ───────────────────────────────────────
#
# `stats_source` on `database_column_profiles` / `filesystem_data_files`.
# Added on designer review, 2026-09-20. `source` says who ran the *survey*;
# `stats_source` says who computed the *numbers*, which is a different
# question and often a different answer — a native Egeria survey and an RE
# local survey can both report a column's frequent values straight out of the
# database's own pg_stats, in which case neither of them computed anything.
#
# `stats_computed_at` is the companion: when those numbers were computed, as
# opposed to when the survey that reports them ran. NULL means unknown, and
# for STATS_SOURCE_DATABASE specifically it is the "ANALYZE has never run"
# signal — which is why it is a nullable timestamp rather than a flag.

#: The database computed these (Postgres `pg_stats`, populated by ANALYZE).
#: Covers the whole table, was not computed by us, and may be far older than
#: the survey reporting it. `stats_computed_at` should carry `last_analyze`;
#: NULL means ANALYZE has never run and the answer is "run ANALYZE", not
#: "this column has no values".
STATS_SOURCE_DATABASE = "database"
#: Resource Explorer computed these at survey time, by reading values —
#: bounded by the sampling settings in the same row (design §5.8).
STATS_SOURCE_RESOURCE_EXPLORER = "resource_explorer"

#: Sections named by the per-type coverage tables. One row per section per
#: (slug, surveyed_at, source), so "this survey never looked at grants" is a
#: stored fact rather than an inference from an empty `database_grants`.
SECTION_SCHEMAS = "schemas"
SECTION_TABLES = "tables"
SECTION_COLUMNS = "columns"
SECTION_COLUMN_PROFILES = "column_profiles"
SECTION_COLUMN_MATCHES = "column_matches"
SECTION_TABLE_ACTIVITY = "table_activity"
SECTION_GRANTS = "grants"
SECTION_SQL_OBJECTS = "sql_objects"
SECTION_SETTINGS = "settings"
SECTION_ENTRIES = "entries"
SECTION_DATA_FILES = "data_files"


#: DDL for the structured DB/FS detail tables (design §5.7, §6).
#:
#: Written in SQLite dialect like every other statement in this file;
#: `PostgresCursorWrapper._translate_sql` rewrites `INTEGER PRIMARY KEY
#: AUTOINCREMENT` to `SERIAL PRIMARY KEY` and `?` to `%s` on the way out.
#: JSON is TEXT, timestamps are ISO-8601 TEXT, booleans are INTEGER — all
#: three per this file's existing convention.
#:
#: Nullable numeric columns are deliberate: NULL means "not measured", and the
#: row's `state` says why. A 0 in these columns is a real measured zero.
#:
#: Reachability outcome vocabulary (Phase 1 slice #13), taken verbatim from
#: `docs/egeria-support-for-multi-resource.md` §5's "Gap and ask" section
#: rather than invented for this table -- confirmed unchanged during this
#: slice's build by a peer review of the design doc. `unknown` doubles as
#: the third state of the reachability check's absence discipline: it means
#: "checked, but the CHECK_ASSET call itself did not complete or could not
#: be evaluated" (timeout, exception, initiation failure) -- as opposed to
#: no row at all ("never checked") or any of the other five outcomes, which
#: all mean "checked, and here is what Egeria said." See reachability.py's
#: classify_check_asset_result().
#:
#: Files step 2 words (DESIGN-FILES-REMOTE-REACH.md section 2). None is something Egeria "says" about a probe: the
#: mounted-prefix check (`file_reach.probe_filesystem`, which asks Egeria nothing) writes `expected_reachable`,
#: `mounts_unknown`, `re_only` and `nobody_can_read`; a settled Egeria-led survey writes `egeria_verified` or
#: `egeria_cannot_read` (`file_reach.settle_from_run`). No DDL: `outcome` is free text in the table, validated here.
REACHABILITY_OUTCOMES: frozenset[str] = frozenset({
    "reachable",
    "no_connection",
    "unresolvable_secret",
    "network_unreachable",
    "auth_rejected",
    "unknown",
    "re_only",
    "expected_reachable",
    "mounts_unknown",
    "nobody_can_read",
    "egeria_verified",
    "egeria_cannot_read",
    "egeria_connection_broken",
    # Outcome 3 (S3 slice): a reach mechanism's own check, file_reach.probe_remote.
    "remote_reachable",
    "remote_unreachable",
})

_DB_FS_DETAIL_TABLE_DDL: tuple[str, ...] = (
    # ── databases ──────────────────────────────────────────────────────────
    """
    CREATE TABLE IF NOT EXISTS database_schemas (
        id                    INTEGER PRIMARY KEY AUTOINCREMENT,
        database_slug         TEXT NOT NULL,
        surveyed_at           TEXT NOT NULL,
        source                TEXT NOT NULL DEFAULT 'local',
        schema_name           TEXT NOT NULL,
        qualified_schema_name TEXT DEFAULT '',
        description           TEXT DEFAULT '',
        table_count           INTEGER DEFAULT NULL,
        view_count            INTEGER DEFAULT NULL,
        mat_view_count        INTEGER DEFAULT NULL,
        column_count          INTEGER DEFAULT NULL,
        total_table_size_bytes BIGINT DEFAULT NULL,
        state                 TEXT NOT NULL DEFAULT 'measured',
        UNIQUE(database_slug, surveyed_at, source, schema_name),
        FOREIGN KEY (database_slug) REFERENCES databases(slug)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS database_tables (
        id                   INTEGER PRIMARY KEY AUTOINCREMENT,
        database_slug        TEXT NOT NULL,
        surveyed_at          TEXT NOT NULL,
        source               TEXT NOT NULL DEFAULT 'local',
        schema_name          TEXT NOT NULL,
        table_name           TEXT NOT NULL,
        qualified_table_name TEXT DEFAULT '',
        table_type           TEXT DEFAULT '',
        table_owner          TEXT DEFAULT '',
        description          TEXT DEFAULT '',
        column_count         INTEGER DEFAULT NULL,
        row_count            BIGINT DEFAULT NULL,
        size_bytes           BIGINT DEFAULT NULL,
        -- Brief D: total = table_bytes + index_bytes (+ TOAST). NULL = not read.
        table_bytes          BIGINT DEFAULT NULL,
        index_bytes          BIGINT DEFAULT NULL,
        is_populated         INTEGER DEFAULT NULL,
        has_indexes          INTEGER DEFAULT NULL,
        has_rules            INTEGER DEFAULT NULL,
        has_triggers         INTEGER DEFAULT NULL,
        has_row_security     INTEGER DEFAULT NULL,
        query_definition     TEXT DEFAULT '',
        state                TEXT NOT NULL DEFAULT 'measured',
        UNIQUE(database_slug, surveyed_at, source, schema_name, table_name),
        FOREIGN KEY (database_slug) REFERENCES databases(slug)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS database_columns (
        id                    INTEGER PRIMARY KEY AUTOINCREMENT,
        database_slug         TEXT NOT NULL,
        surveyed_at           TEXT NOT NULL,
        source                TEXT NOT NULL DEFAULT 'local',
        schema_name           TEXT NOT NULL,
        table_name            TEXT NOT NULL,
        column_name           TEXT NOT NULL,
        qualified_column_name TEXT DEFAULT '',
        ordinal_position      INTEGER DEFAULT NULL,
        data_type             TEXT DEFAULT '',
        base_type             TEXT DEFAULT '',
        column_size           INTEGER DEFAULT NULL,
        is_nullable           INTEGER DEFAULT NULL,
        column_default        TEXT DEFAULT '',
        description           TEXT DEFAULT '',
        is_primary_key        INTEGER DEFAULT 0,
        foreign_key_json      TEXT DEFAULT NULL,
        state                 TEXT NOT NULL DEFAULT 'measured',
        UNIQUE(database_slug, surveyed_at, source, schema_name, table_name, column_name),
        FOREIGN KEY (database_slug) REFERENCES databases(slug)
    )
    """,
    # Separate from database_columns because a profile is a different
    # measurement with a different cost and a different absence mode: the
    # column exists (catalog read) while its profile may be missing because
    # ANALYZE never ran (STATE_NOT_COLLECTED). Folding them into one table
    # would make "column present, stats absent" unrepresentable.
    """
    CREATE TABLE IF NOT EXISTS database_column_profiles (
        id                        INTEGER PRIMARY KEY AUTOINCREMENT,
        database_slug             TEXT NOT NULL,
        surveyed_at               TEXT NOT NULL,
        source                    TEXT NOT NULL DEFAULT 'local',
        schema_name               TEXT NOT NULL,
        table_name                TEXT NOT NULL,
        column_name               TEXT NOT NULL,
        null_fraction             REAL DEFAULT NULL,
        distinct_count            REAL DEFAULT NULL,
        -- Why distinct_count is NULL, when it is. Designer review round 3
        -- (§3, "the corrected distinct_count, and the blank the correction
        -- produced"): `_resolve_n_distinct` in database_surveyor.py returns
        -- None for four different reasons, and this row's own `state` stays
        -- STATE_MEASURED because every other pg_stats field came back fine
        -- — a row-level state cannot carry a per-field absence. Values are
        -- database_surveyor.py's REASON_NOT_COLLECTED / REASON_NEVER_ANALYZED
        -- / REASON_STATS_RESET, or NULL when distinct_count is itself
        -- resolved. NULL here is silent on purpose: it means either
        -- distinct_count is present, or this row predates this column.
        distinct_count_reason     TEXT DEFAULT NULL,
        average_width             INTEGER DEFAULT NULL,
        correlation               REAL DEFAULT NULL,
        most_common_values_json   TEXT DEFAULT NULL,
        most_common_freqs_json    TEXT DEFAULT NULL,
        histogram_bounds_json     TEXT DEFAULT NULL,
        min_value                 TEXT DEFAULT '',
        max_value                 TEXT DEFAULT '',
        -- Whose numbers these are, and as of when. Designer review,
        -- 2026-09-20: `sample_strategy` answers how much was looked at; it
        -- does not answer whose statistics these are or when they were
        -- computed. A Postgres profile can come from the database's own
        -- pg_stats — whole table, not ours, possibly months older than the
        -- survey reporting it. A file profile is computed by RE at survey
        -- time. Without these two a card shows a null fraction computed
        -- three months ago beside a row count from two minutes ago and says
        -- nothing about the difference.
        --
        -- This also makes the "no statistics collected, run ANALYZE" state
        -- exact rather than special-cased: it is simply
        -- stats_source = STATS_SOURCE_DATABASE with stats_computed_at NULL.
        stats_source              TEXT DEFAULT '',
        stats_computed_at         TEXT DEFAULT NULL,
        sample_strategy           TEXT DEFAULT '',
        sample_rows               INTEGER DEFAULT NULL,
        sample_seed               INTEGER DEFAULT NULL,
        -- The table's total row count as known when the sample was taken.
        -- Phase 1 slice 10 (design §5.8): the envelope sentence §5.8 makes a
        -- hard requirement is "from a random sample of 10,000 of 4.2M rows
        -- (seed 7, ...)", and `sample_rows` alone is the 10,000 — without the
        -- 4.2M, a sample size cannot be read as a proportion, which is the
        -- only thing that makes it interpretable. NULL means the total was
        -- not established (the statistics collector had no row for the
        -- table), which is distinct from 0.
        sample_total_rows         BIGINT DEFAULT NULL,
        state                     TEXT NOT NULL DEFAULT 'measured',
        UNIQUE(database_slug, surveyed_at, source, schema_name, table_name, column_name),
        FOREIGN KEY (database_slug) REFERENCES databases(slug)
    )
    """,
    # One verdict per (column, question) from the column-profile step
    # (column_matching.ColumnMatch): `data_class_match` and
    # `reference_data_match` can both answer for one column, so this is not
    # folded into database_column_profiles, whose key is the column alone.
    # Every column the step considered has a row, including `not_sampled`
    # and `not_applicable`: those are verdicts, and their absence would read
    # as "never looked". `established` is 0 for a verdict that says nothing
    # about the values (not sampled, no candidates, inconclusive).
    """
    CREATE TABLE IF NOT EXISTS database_column_matches (
        id                        INTEGER PRIMARY KEY AUTOINCREMENT,
        database_slug             TEXT NOT NULL,
        surveyed_at               TEXT NOT NULL,
        source                    TEXT NOT NULL DEFAULT 'local',
        schema_name               TEXT NOT NULL,
        table_name                TEXT NOT NULL,
        column_name               TEXT NOT NULL,
        question                  TEXT NOT NULL,
        verdict                   TEXT NOT NULL,
        established               INTEGER DEFAULT 0,
        confidence                INTEGER DEFAULT 0,
        matched_guid              TEXT DEFAULT '',
        matched_qualified_name    TEXT DEFAULT '',
        matched_display_name      TEXT DEFAULT '',
        matched_element_is_draft  INTEGER DEFAULT 0,
        sampled_conformance       REAL DEFAULT NULL,
        value_coverage            REAL DEFAULT NULL,
        privacy_relevant          INTEGER DEFAULT 0,
        not_established_reason    TEXT DEFAULT '',
        statement                 TEXT DEFAULT '',
        -- The rest of the verdict (unmatched/proposed values, detected
        -- patterns, other candidates, unusable specifications, evidence),
        -- and the sample it was judged on: strategy, rows, total, seed, date.
        detail_json               TEXT DEFAULT NULL,
        sample_json               TEXT DEFAULT NULL,
        state                     TEXT NOT NULL DEFAULT 'measured',
        UNIQUE(database_slug, surveyed_at, source, schema_name, table_name, column_name, question),
        FOREIGN KEY (database_slug) REFERENCES databases(slug)
    )
    """,
    # The value profile (postgres_value_profile; DESIGN-VALUE-PROFILE-AND-
    # QUALITY-CHECKS.md §4): measured, whole-table counts and date bounds per
    # column, under the vendored catalogue's own column names (`record_ct`,
    # `value_ct`, ...) so each ported selection rule reads one-to-one. A
    # column that was not profiled has a row with every measure NULL, a
    # `state` saying why (not_measured, not_permitted, not_applicable) and a
    # `reason`: never a row of zeros. An empty table is `measured` with
    # record_ct = 0, a real zero. `general_type` is derived from the column's
    # catalog type, never measured; `sample_ratio` is NULL in slice 1, which
    # profiles whole tables only. `ran_as` is the account that profiled it.
    # `before_20yr_date_ct` (quality slice Q6) and the thirteen profile 1b
    # measures (`before_5yr_date_ct` to `boolean_true_ct`) are added to an
    # existing table by `_migrate_value_profile_columns`; a row profiled before
    # they existed reads NULL there, "not measured", never 0. `fractional_sum`
    # and `sum_value` are TEXT on purpose: the exact NUMERIC(38,8) decimal as
    # the target printed it, which a float column (and SQLite's NUMERIC
    # affinity) would round; Match_Sum and Match_Fractional_Sum compare it
    # exactly.
    """
    CREATE TABLE IF NOT EXISTS database_value_profiles (
        id                INTEGER PRIMARY KEY AUTOINCREMENT,
        database_slug     TEXT NOT NULL,
        surveyed_at       TEXT NOT NULL,
        source            TEXT NOT NULL DEFAULT 'local',
        schema_name       TEXT NOT NULL,
        table_name        TEXT NOT NULL,
        column_name       TEXT NOT NULL,
        general_type      TEXT NOT NULL DEFAULT 'X',
        record_ct         BIGINT DEFAULT NULL,
        value_ct          BIGINT DEFAULT NULL,
        distinct_value_ct BIGINT DEFAULT NULL,
        null_value_ct     BIGINT DEFAULT NULL,
        zero_length_ct    BIGINT DEFAULT NULL,
        filled_value_ct   BIGINT DEFAULT NULL,
        min_date          TEXT DEFAULT NULL,
        max_date          TEXT DEFAULT NULL,
        future_date_ct    BIGINT DEFAULT NULL,
        before_20yr_date_ct BIGINT DEFAULT NULL,
        before_5yr_date_ct BIGINT DEFAULT NULL,
        date_days_present BIGINT DEFAULT NULL,
        min_length        BIGINT DEFAULT NULL,
        max_length        BIGINT DEFAULT NULL,
        avg_length        DOUBLE PRECISION DEFAULT NULL,
        zero_value_ct     BIGINT DEFAULT NULL,
        min_value         DOUBLE PRECISION DEFAULT NULL,
        max_value         DOUBLE PRECISION DEFAULT NULL,
        avg_value         DOUBLE PRECISION DEFAULT NULL,
        stdev_value       DOUBLE PRECISION DEFAULT NULL,
        fractional_sum    TEXT DEFAULT NULL,
        sum_value         TEXT DEFAULT NULL,
        boolean_true_ct   BIGINT DEFAULT NULL,
        functional_data_type  TEXT DEFAULT NULL,
        functional_table_type TEXT DEFAULT NULL,
        percentile_25     DOUBLE PRECISION DEFAULT NULL,
        percentile_50     DOUBLE PRECISION DEFAULT NULL,
        percentile_75     DOUBLE PRECISION DEFAULT NULL,
        distinct_std_value_ct BIGINT DEFAULT NULL,
        min_text              TEXT DEFAULT NULL,
        max_text              TEXT DEFAULT NULL,
        sample_value_ct       BIGINT DEFAULT NULL,
        sample_pattern_value_ct BIGINT DEFAULT NULL,
        lead_space_ct         BIGINT DEFAULT NULL,
        quoted_value_ct       BIGINT DEFAULT NULL,
        includes_digit_ct     BIGINT DEFAULT NULL,
        upper_case_ct         BIGINT DEFAULT NULL,
        lower_case_ct         BIGINT DEFAULT NULL,
        non_alpha_ct          BIGINT DEFAULT NULL,
        non_printing_ct       BIGINT DEFAULT NULL,
        numeric_ct            BIGINT DEFAULT NULL,
        date_ct               BIGINT DEFAULT NULL,
        embedded_space_ct     BIGINT DEFAULT NULL,
        avg_embedded_spaces   DOUBLE PRECISION DEFAULT NULL,
        std_pattern_match     TEXT DEFAULT NULL,
        distinct_pattern_ct   BIGINT DEFAULT NULL,
        frequent_patterns     TEXT DEFAULT NULL,
        multiset_hash         TEXT DEFAULT NULL,
        epoch_sum             TEXT DEFAULT NULL,
        keyed_hash            TEXT DEFAULT NULL,
        key_column_name       TEXT DEFAULT NULL,
        hash_state            TEXT DEFAULT NULL,
        distinct_value_hash   TEXT DEFAULT NULL,
        frequency_state       TEXT DEFAULT NULL,
        sample_ratio      REAL DEFAULT NULL,
        ran_as            TEXT DEFAULT '',
        state             TEXT NOT NULL DEFAULT 'measured',
        reason            TEXT DEFAULT '',
        UNIQUE(database_slug, surveyed_at, source, schema_name, table_name, column_name),
        FOREIGN KEY (database_slug) REFERENCES databases(slug)
    )
    """,
    # Port step 8b (DESIGN-QUALITY-STEP-8-HASHES-AND-FREQUENT-VALUES.md; DDL record docs/ddl-value-profile-step8.md): a text
    # column's most frequent values, one row per value, beside the profile batch with the same surveyed_at. `value` NULL is
    # the "other" row: every value past the tenth, with `other_distinct_ct` how many distinct values it covers. Counts are
    # lifted to the table's scale when the column was read on a sample (the profile row's `sample_ratio`).
    """
    CREATE TABLE IF NOT EXISTS database_value_profile_frequent_values (
        id                INTEGER PRIMARY KEY AUTOINCREMENT,
        database_slug     TEXT NOT NULL,
        surveyed_at       TEXT NOT NULL,
        source            TEXT NOT NULL DEFAULT 'local',
        schema_name       TEXT NOT NULL,
        table_name        TEXT NOT NULL,
        column_name       TEXT NOT NULL,
        value_rank        INTEGER NOT NULL,
        value             TEXT DEFAULT NULL,
        value_ct          BIGINT DEFAULT NULL,
        other_distinct_ct BIGINT DEFAULT NULL,
        state             TEXT NOT NULL DEFAULT 'measured',
        reason            TEXT DEFAULT '',
        UNIQUE(database_slug, surveyed_at, source, schema_name, table_name, column_name, value_rank),
        FOREIGN KEY (database_slug) REFERENCES databases(slug)
    )
    """,
    # Proposed quality checks (propose_quality_checks, design §5): one row per
    # (column or table, test type) a propose run reached a conclusion about
    # other than "the selection rule says no". `state` is proposed,
    # not_established (an input the rule reads was NULL: never a silent
    # false), accepted (a live accepted verdict exists; `reason` says whether
    # the profile drifted from the accepted baseline) or suppressed (a live
    # rejected verdict, and neither the general_type nor the selection outcome
    # changed since). The latest batch wins, so an open proposal is superseded
    # by the next run and nothing is deleted. `profile_surveyed_at` is the
    # value-profile run the proposal came from: when the analysis ran.
    """
    CREATE TABLE IF NOT EXISTS database_quality_proposals (
        id                  INTEGER PRIMARY KEY AUTOINCREMENT,
        database_slug       TEXT NOT NULL,
        surveyed_at         TEXT NOT NULL,
        source              TEXT NOT NULL DEFAULT 'local',
        check_key           TEXT NOT NULL,
        schema_name         TEXT NOT NULL,
        table_name          TEXT NOT NULL,
        column_name         TEXT NOT NULL DEFAULT '',
        test_type           TEXT NOT NULL,
        origin              TEXT NOT NULL,
        general_type        TEXT DEFAULT '',
        profile_surveyed_at TEXT NOT NULL,
        params_json         TEXT NOT NULL,
        catalogue_ref       TEXT NOT NULL,
        state               TEXT NOT NULL DEFAULT 'proposed',
        reason              TEXT DEFAULT '',
        UNIQUE(database_slug, surveyed_at, source, check_key),
        FOREIGN KEY (database_slug) REFERENCES databases(slug)
    )
    """,
    # Quality-check results (run_quality_checks, design §6): one row per
    # accepted check per run. `measure` is NULL whenever the check did not
    # reach a conclusion; `status` says which way (pass, warning, fail,
    # logged, not_established, error, not_measured) and `reason` why. The
    # threshold and operator are the ones applied, and `rule_source` says
    # where they came from (egeria, local_cache, unpublished). `measure_text`
    # is the measure as the check compared it when that is not a float: the
    # TO_CHAR text of a date match, or the exact decimal of a NUMERIC sum
    # (profile 1b); `measure` then holds the same value as a number, for
    # charts. NULL in every other row, and in rows from before it existed.
    """
    CREATE TABLE IF NOT EXISTS database_quality_results (
        id                    INTEGER PRIMARY KEY AUTOINCREMENT,
        database_slug         TEXT NOT NULL,
        surveyed_at           TEXT NOT NULL,
        source                TEXT NOT NULL DEFAULT 'local',
        check_key             TEXT NOT NULL,
        schema_name           TEXT NOT NULL,
        table_name            TEXT NOT NULL,
        column_name           TEXT NOT NULL DEFAULT '',
        test_type             TEXT NOT NULL,
        measure               DOUBLE PRECISION DEFAULT NULL,
        measure_text          TEXT DEFAULT NULL,
        record_ct             BIGINT DEFAULT NULL,
        status                TEXT NOT NULL,
        reason                TEXT DEFAULT '',
        severity              TEXT DEFAULT '',
        comparison_operator   TEXT DEFAULT '',
        threshold_values_json TEXT DEFAULT NULL,
        params_json           TEXT DEFAULT NULL,
        baseline_profile_surveyed_at TEXT DEFAULT '',
        rule_source           TEXT DEFAULT '',
        rule_guid             TEXT DEFAULT '',
        ran_as                TEXT DEFAULT '',
        state                 TEXT NOT NULL DEFAULT 'measured',
        UNIQUE(database_slug, surveyed_at, source, check_key),
        FOREIGN KEY (database_slug) REFERENCES databases(slug)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS database_table_activity (
        id                INTEGER PRIMARY KEY AUTOINCREMENT,
        database_slug     TEXT NOT NULL,
        surveyed_at       TEXT NOT NULL,
        source            TEXT NOT NULL DEFAULT 'local',
        schema_name       TEXT NOT NULL,
        table_name        TEXT NOT NULL,
        rows_inserted     BIGINT DEFAULT NULL,
        rows_updated      BIGINT DEFAULT NULL,
        rows_deleted      BIGINT DEFAULT NULL,
        hot_updates       BIGINT DEFAULT NULL,
        live_tuples       BIGINT DEFAULT NULL,
        dead_tuples       BIGINT DEFAULT NULL,
        seq_scan          BIGINT DEFAULT NULL,
        idx_scan          BIGINT DEFAULT NULL,
        last_vacuum       TEXT DEFAULT '',
        last_autovacuum   TEXT DEFAULT '',
        last_analyze      TEXT DEFAULT '',
        last_autoanalyze  TEXT DEFAULT '',
        pending_changes   BIGINT DEFAULT NULL,
        -- When Postgres last reset the counters above. Designer review,
        -- 2026-09-20: `pg_stat_user_tables` counters are cumulative since
        -- the last stats reset, and a change *rate* is the difference
        -- between two snapshots. A reset, failover or restore between
        -- snapshots makes that difference negative, and a small-multiples
        -- chart would faithfully draw "−40,000 inserts" — a wrong number
        -- rendered confidently.
        --
        -- Storing the reset timestamp per snapshot lets a comparator see
        -- that it moved and report the interval as "counters reset, no rate
        -- available" instead of as a rate. That check belongs to the change
        -- comparators (design §9.1); this column is the evidence they need,
        -- and without it the information is gone by the time they run.
        stats_reset       TEXT DEFAULT NULL,
        -- base table / view / materialized view / foreign table / partitioned table (resource_explorer/table_kind.py).
        -- NULL = not recorded (a row written before this column, or a type the survey did not read), never "base table".
        table_kind        TEXT DEFAULT NULL,
        state             TEXT NOT NULL DEFAULT 'measured',
        UNIQUE(database_slug, surveyed_at, source, schema_name, table_name),
        FOREIGN KEY (database_slug) REFERENCES databases(slug)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS database_grants (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        database_slug  TEXT NOT NULL,
        surveyed_at    TEXT NOT NULL,
        source         TEXT NOT NULL DEFAULT 'local',
        schema_name    TEXT DEFAULT '',
        object_name    TEXT DEFAULT '',
        object_type    TEXT DEFAULT '',
        grantee        TEXT NOT NULL,
        grantor        TEXT DEFAULT '',
        privilege_type TEXT NOT NULL,
        is_grantable   INTEGER DEFAULT 0,
        state          TEXT NOT NULL DEFAULT 'measured',
        UNIQUE(database_slug, surveyed_at, source, schema_name, object_name,
               grantee, privilege_type),
        FOREIGN KEY (database_slug) REFERENCES databases(slug)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS database_sql_objects (
        id                  INTEGER PRIMARY KEY AUTOINCREMENT,
        database_slug       TEXT NOT NULL,
        surveyed_at         TEXT NOT NULL,
        source              TEXT NOT NULL DEFAULT 'local',
        schema_name         TEXT NOT NULL,
        object_name         TEXT NOT NULL,
        object_type         TEXT NOT NULL DEFAULT 'view',
        definition          TEXT DEFAULT '',
        depends_on_json     TEXT DEFAULT NULL,
        column_lineage_json TEXT DEFAULT NULL,
        complexity          INTEGER DEFAULT NULL,
        state               TEXT NOT NULL DEFAULT 'measured',
        UNIQUE(database_slug, surveyed_at, source, schema_name, object_name, object_type),
        FOREIGN KEY (database_slug) REFERENCES databases(slug)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS database_settings (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        database_slug TEXT NOT NULL,
        surveyed_at   TEXT NOT NULL,
        source        TEXT NOT NULL DEFAULT 'local',
        setting_name  TEXT NOT NULL,
        setting_value TEXT DEFAULT '',
        unit          TEXT DEFAULT '',
        category      TEXT DEFAULT '',
        setting_source TEXT DEFAULT '',
        state         TEXT NOT NULL DEFAULT 'measured',
        UNIQUE(database_slug, surveyed_at, source, setting_name),
        FOREIGN KEY (database_slug) REFERENCES databases(slug)
    )
    """,
    # ── file systems ───────────────────────────────────────────────────────
    """
    CREATE TABLE IF NOT EXISTS filesystem_entries (
        id                  INTEGER PRIMARY KEY AUTOINCREMENT,
        filesystem_slug     TEXT NOT NULL,
        surveyed_at         TEXT NOT NULL,
        source              TEXT NOT NULL DEFAULT 'local',
        entry_path          TEXT NOT NULL,
        entry_name          TEXT DEFAULT '',
        entry_type          TEXT NOT NULL DEFAULT 'file',
        size_bytes          BIGINT DEFAULT NULL,
        file_extension      TEXT DEFAULT '',
        file_type           TEXT DEFAULT '',
        asset_type          TEXT DEFAULT '',
        deployed_impl_type  TEXT DEFAULT '',
        is_hidden           INTEGER DEFAULT NULL,
        is_symlink          INTEGER DEFAULT NULL,
        is_executable       INTEGER DEFAULT NULL,
        is_writable         INTEGER DEFAULT NULL,
        is_readable         INTEGER DEFAULT NULL,
        created_at          TEXT DEFAULT '',
        modified_at         TEXT DEFAULT '',
        accessed_at         TEXT DEFAULT '',
        record_count        BIGINT DEFAULT NULL,
        state               TEXT NOT NULL DEFAULT 'measured',
        UNIQUE(filesystem_slug, surveyed_at, source, entry_path),
        FOREIGN KEY (filesystem_slug) REFERENCES file_systems(slug)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS filesystem_data_files (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        filesystem_slug TEXT NOT NULL,
        surveyed_at     TEXT NOT NULL,
        source          TEXT NOT NULL DEFAULT 'local',
        file_path       TEXT NOT NULL,
        format          TEXT DEFAULT '',
        row_count       BIGINT DEFAULT NULL,
        column_count    INTEGER DEFAULT NULL,
        schema_json     TEXT DEFAULT NULL,
        null_summary    TEXT DEFAULT '',
        file_size_bytes BIGINT DEFAULT NULL,
        -- Same pair as database_column_profiles, for the same reason. A file
        -- profile is normally computed by RE at survey time
        -- (STATS_SOURCE_RESOURCE_EXPLORER), so stats_computed_at is usually
        -- the survey time — but not always: a profile carried over from an
        -- earlier run, or read from a sidecar manifest the publisher wrote,
        -- is a different age from the walk that found the file, and the card
        -- shows them side by side.
        stats_source      TEXT DEFAULT '',
        stats_computed_at TEXT DEFAULT NULL,
        state           TEXT NOT NULL DEFAULT 'measured',
        UNIQUE(filesystem_slug, surveyed_at, source, file_path),
        FOREIGN KEY (filesystem_slug) REFERENCES file_systems(slug)
    )
    """,
    # ── coverage ───────────────────────────────────────────────────────────
    # Not in the design doc's table list, added because rule "absence is a
    # result" is otherwise unimplementable: an empty `database_grants` for a
    # given (slug, surveyed_at, source) is ambiguous between "this survey did
    # not look at grants", "the survey user could not read pg_roles" and
    # "there genuinely are no grants". Per-row `state` cannot express any of
    # those, because in each case there is no row to carry it. One row per
    # section per survey run makes the distinction a stored fact.
    #
    # One table per resource type rather than one polymorphic table keyed
    # (resource_type, resource_slug). The polymorphic form was written first
    # and replaced: a slug column that cannot carry a foreign key is exactly
    # the shape `tests/test_no_orphaned_slugs.py` exists to catch, and it is
    # right to catch it here — coverage describes a survey *of* a resource,
    # so when the resource is deleted these rows are debris, not history
    # that outlives it. Two typed tables get a real FK and need no exemption.
    """
    CREATE TABLE IF NOT EXISTS database_survey_coverage (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        database_slug TEXT NOT NULL,
        surveyed_at   TEXT NOT NULL,
        source        TEXT NOT NULL DEFAULT 'local',
        section       TEXT NOT NULL,
        state         TEXT NOT NULL DEFAULT 'measured',
        row_count     INTEGER DEFAULT NULL,
        detail        TEXT DEFAULT '',
        UNIQUE(database_slug, surveyed_at, source, section),
        FOREIGN KEY (database_slug) REFERENCES databases(slug)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS filesystem_survey_coverage (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        filesystem_slug TEXT NOT NULL,
        surveyed_at     TEXT NOT NULL,
        source          TEXT NOT NULL DEFAULT 'local',
        section         TEXT NOT NULL,
        state           TEXT NOT NULL DEFAULT 'measured',
        row_count       INTEGER DEFAULT NULL,
        detail          TEXT DEFAULT '',
        UNIQUE(filesystem_slug, surveyed_at, source, section),
        FOREIGN KEY (filesystem_slug) REFERENCES file_systems(slug)
    )
    """,
    # ── reachability (Phase 1 slice #13) ────────────────────────────────────
    # Deferred 2026-09-21 (egeria-support-for-multi-resource.md §5/§10: "defer
    # the resource_reachability table until further tests -- do not build it
    # yet") pending live confirmation of probe 7's premise and of what a
    # CHECK_ASSET result actually looks like. Un-deferred by the project
    # owner 2026-09-22 -- see RESOURCE-REACHABILITY-IMPLEMENTED.md and PROBES-2026-09-21.md's
    # "Probes 7 and 8, run live"
    # section for the live evidence this table's shape is built from.
    #
    # Scoped to filesystem/folder resources only, per the same live evidence:
    # probe 7 confirmed the mechanism (initiate_gov_action_type against
    # FileSurvey::survey-folder with finalAnalysisStep=CHECK_ASSET) but ALSO
    # confirmed RE's own create_folder_element_from_template() FileFolder
    # template attaches no Connection at all -- every filesystem RE has ever
    # cataloged this way hits the "no_connection" outcome, not a genuine
    # reachability answer, until a real Connection is attached (see the
    # design notes doc). Database reachability was NOT probed here -- the
    # design doc's own §5 gap analysis is explicitly about the folder-survey
    # CHECK_ASSET mechanism, and the two are different governance action
    # types with different failure shapes (secrets-store resolution vs. a
    # plain filesystem Connection) -- extending this table/check to databases
    # is future work, not assumed to work the same way.
    #
    # `outcome` uses the exact vocabulary from egeria-support-for-multi-
    # resource.md §5 (confirmed by a peer review during this slice's build,
    # not invented fresh): reachable, no_connection, unresolvable_secret,
    # network_unreachable, auth_rejected, unknown. `unknown` is also the
    # three-state-discipline's third state -- "the CHECK_ASSET call itself
    # did not complete/could not be evaluated" (timeout, exception, initiation
    # failure) -- distinct from both "never checked" (no row at all) and any
    # of the other outcomes, which all mean "checked, and here is what Egeria
    # said". See reachability.py's classify_check_asset_result() docstring.
    """
    CREATE TABLE IF NOT EXISTS resource_reachability (
        id                 INTEGER PRIMARY KEY AUTOINCREMENT,
        resource_type      TEXT NOT NULL DEFAULT 'filesystem',
        filesystem_slug    TEXT NOT NULL,
        probed_at          TEXT NOT NULL,
        probed_from        TEXT NOT NULL DEFAULT '',
        outcome            TEXT NOT NULL,
        error_code         TEXT DEFAULT '',
        error_detail       TEXT DEFAULT '',
        latency_ms         INTEGER DEFAULT NULL,
        engine_action_guid TEXT DEFAULT '',
        FOREIGN KEY (filesystem_slug) REFERENCES file_systems(slug)
    )
    """,
)

#: Coverage table and slug column per resource type. Separate from
#: `_DETAIL_TABLE_SPECS` because a coverage row is keyed by section rather
#: than by a surveyed object, so it does not use the generic reader/writer.
_COVERAGE_TABLES: dict[str, tuple[str, str]] = {
    "database": ("database_survey_coverage", "database_slug"),
    "filesystem": ("filesystem_survey_coverage", "filesystem_slug"),
}

#: Lookup indexes. The UNIQUE constraints above already cover the
#: (slug, surveyed_at, source) prefix for point lookups; these serve the
#: "latest run for this slug" and cross-run trend queries.
_DB_FS_DETAIL_TABLE_INDEXES: tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS idx_db_schemas_slug ON database_schemas(database_slug, surveyed_at)",
    "CREATE INDEX IF NOT EXISTS idx_db_tables_slug ON database_tables(database_slug, surveyed_at)",
    "CREATE INDEX IF NOT EXISTS idx_db_columns_slug ON database_columns(database_slug, surveyed_at)",
    "CREATE INDEX IF NOT EXISTS idx_db_columns_table ON database_columns(database_slug, schema_name, table_name)",
    "CREATE INDEX IF NOT EXISTS idx_db_col_profiles_slug ON database_column_profiles(database_slug, surveyed_at)",
    "CREATE INDEX IF NOT EXISTS idx_db_value_profiles_slug ON database_value_profiles(database_slug, surveyed_at)",
    "CREATE INDEX IF NOT EXISTS idx_db_value_freq_slug ON database_value_profile_frequent_values(database_slug, surveyed_at)",
    "CREATE INDEX IF NOT EXISTS idx_db_quality_proposals_slug ON database_quality_proposals(database_slug, surveyed_at)",
    "CREATE INDEX IF NOT EXISTS idx_db_quality_results_slug ON database_quality_results(database_slug, surveyed_at)",
    "CREATE INDEX IF NOT EXISTS idx_db_table_activity_slug ON database_table_activity(database_slug, surveyed_at)",
    "CREATE INDEX IF NOT EXISTS idx_db_grants_slug ON database_grants(database_slug, surveyed_at)",
    "CREATE INDEX IF NOT EXISTS idx_db_grants_grantee ON database_grants(database_slug, grantee)",
    "CREATE INDEX IF NOT EXISTS idx_db_sql_objects_slug ON database_sql_objects(database_slug, surveyed_at)",
    "CREATE INDEX IF NOT EXISTS idx_db_settings_slug ON database_settings(database_slug, surveyed_at)",
    "CREATE INDEX IF NOT EXISTS idx_fs_entries_slug ON filesystem_entries(filesystem_slug, surveyed_at)",
    "CREATE INDEX IF NOT EXISTS idx_fs_data_files_slug ON filesystem_data_files(filesystem_slug, surveyed_at)",
    "CREATE INDEX IF NOT EXISTS idx_db_coverage_slug ON database_survey_coverage(database_slug, surveyed_at)",
    "CREATE INDEX IF NOT EXISTS idx_fs_coverage_slug ON filesystem_survey_coverage(filesystem_slug, surveyed_at)",
    "CREATE INDEX IF NOT EXISTS idx_resource_reachability_slug "
    "ON resource_reachability(filesystem_slug, probed_at)",
)

#: Byte sizes and row/tuple counters that were created as 32-bit INTEGER and
#: are widened to BIGINT on Postgres at registry start (2026-10-10, owner
#: approved). A table or schema over ~2 GiB, or over 2.1bn rows/tuples, made
#: the detail executemany raise "integer out of range". SQLite INTEGER is
#: already 64-bit, so this is Postgres-only. See `_widen_int4_size_columns`.
_PG_INT4_TO_BIGINT_COLUMNS: tuple[tuple[str, str], ...] = (
    ("database_schemas", "total_table_size_bytes"),
    ("database_tables", "row_count"),
    ("database_tables", "size_bytes"),
    ("database_column_profiles", "sample_total_rows"),
    ("database_table_activity", "rows_inserted"),
    ("database_table_activity", "rows_updated"),
    ("database_table_activity", "rows_deleted"),
    ("database_table_activity", "hot_updates"),
    ("database_table_activity", "live_tuples"),
    ("database_table_activity", "dead_tuples"),
    ("database_table_activity", "seq_scan"),
    ("database_table_activity", "idx_scan"),
    ("database_table_activity", "pending_changes"),
    ("filesystem_entries", "size_bytes"),
    ("filesystem_entries", "record_count"),
    ("filesystem_data_files", "row_count"),
    ("filesystem_data_files", "file_size_bytes"),
    ("filesystem_surveys", "total_size_bytes"),
    ("project_data_profiles", "row_count"),
    ("project_data_profiles", "file_size_bytes"),
    ("project_file_inventory", "file_size_bytes"),
    # probe_byte_count is the remote document's Content-Length, not a bounded
    # probe size (doc_source_probe.py), so a large file URL can exceed int4.
    ("doc_sources", "probe_byte_count"),
    ("doc_sources", "ingested_bytes"),
)

#: Remote reach on `file_systems` (outcome 3, BRIEF-S3-REACH-AND-PARQUET-SLICE-2026-11-02, owner's rulings
#: 2026-11-01). Additive ADD COLUMNs only, each with a default, so every existing row reads `protocol = 'local'`
#: and nothing else about it changes. Applied by `_apply_filesystem_remote_reach_columns` at startup (the next
#: owner-approved restart). No secret column: a key is held in the `.omsecrets` store and named by credential_ref.
FILE_SYSTEMS_REMOTE_REACH_COLUMNS: tuple[tuple[str, str], ...] = (
    ("protocol", "TEXT DEFAULT 'local'"),
    ("endpoint_url", "TEXT DEFAULT ''"),
    ("region", "TEXT DEFAULT ''"),
    ("bucket", "TEXT DEFAULT ''"),
    ("root_prefix", "TEXT DEFAULT ''"),
    ("path_style", "INTEGER DEFAULT 0"),
    ("tls_verify", "INTEGER DEFAULT 1"),
    ("credential_kind", "TEXT DEFAULT ''"),
    ("credential_ref", "TEXT DEFAULT ''"),
    ("access_key_id", "TEXT DEFAULT ''"),
)

#: Reach provenance and the lab flag on `file_systems` (BRIEF-RE-REACH-PROVENANCE-2026-11-30 (a), (b)). Additive ADD COLUMNs
#: only, each with a default and no backfill, so an existing row reads "not recorded" and lab off. Applied by
#: `_apply_filesystem_reach_provenance_columns` at startup. DDL: each host's deploy is the project owner's word.
FILE_SYSTEMS_REACH_PROVENANCE_COLUMNS: tuple[tuple[str, str], ...] = (
    ("reach_mode", "TEXT DEFAULT ''"),
    ("reach_host", "TEXT DEFAULT ''"),
    ("mount_kind", "TEXT DEFAULT ''"),
    ("copied_at", "TEXT DEFAULT ''"),
    ("copy_source", "TEXT DEFAULT ''"),
    ("lab_no_egeria", "INTEGER DEFAULT 0"),
)

#: Where a local file system's path comes from (mount_source), detected from the mount table. Additive ADD COLUMNs with
#: defaults and no backfill: an existing row reads "not recorded" and records its source on its next walk. Applied by
#: `_apply_filesystem_mount_source_columns` at startup.
FILE_SYSTEMS_MOUNT_SOURCE_COLUMNS: tuple[tuple[str, str], ...] = (
    ("mount_fstype", "TEXT DEFAULT ''"),
    ("mount_server", "TEXT DEFAULT ''"),
    ("mount_share", "TEXT DEFAULT ''"),
    ("mount_point", "TEXT DEFAULT ''"),
    ("mount_seen_at", "TEXT DEFAULT ''"),
)

#: Columns added after the tables above first shipped. Empty at introduction;
#: this is the seam so a later column lands on existing checkouts the same way
#: `database_surveys.source` and the `file_systems` columns did, rather than
#: being silently absent on any registry created before it.
_DB_FS_DETAIL_TABLE_MIGRATIONS: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    ("database_schemas", ()),
    # Brief D: per-table heap and index sizes (pg_relation_size /
    # pg_indexes_size). Added by the same startup loop as every other column
    # here (`ProjectRegistry._init_schema`): checked against the live column
    # list, so idempotent and a no-op once present.
    ("database_tables", (
        ("table_bytes", "BIGINT DEFAULT NULL"),
        ("index_bytes", "BIGINT DEFAULT NULL"),
    )),
    ("database_columns", ()),
    # stats_source/stats_computed_at (designer review, 2026-09-20) were added
    # to this table's CREATE TABLE after it had already been created against
    # the shared registry Postgres during this stream's own development —
    # CREATE TABLE IF NOT EXISTS is a no-op against an existing table, so a
    # pre-existing database_column_profiles was silently missing both columns
    # until this migration entry existed. Found live, running the back-fill
    # against the real shared registry.
    ("database_column_profiles", (
        ("stats_source", "TEXT DEFAULT ''"),
        ("stats_computed_at", "TEXT DEFAULT NULL"),
        # Phase 1 slice 10 — same seam, same reason: the table already exists
        # on every checkout, so the CREATE TABLE addition above is a no-op
        # there and this entry is what actually lands the column.
        ("sample_total_rows", "INTEGER DEFAULT NULL"),
        # distinct_count_reason: same story, round 3 design review addition.
        ("distinct_count_reason", "TEXT DEFAULT NULL"),
    )),
    # stats_reset: same story, same designer-review addition, same gap.
    ("database_table_activity", (
        ("stats_reset", "TEXT DEFAULT NULL"),
        ("table_kind", "TEXT DEFAULT NULL"),
    )),
    ("database_grants", ()),
    ("database_sql_objects", ()),
    ("database_settings", ()),
    ("filesystem_entries", ()),
    # Same gap as database_column_profiles above, confirmed live against the
    # same pre-existing shared-registry table.
    ("filesystem_data_files", (
        ("stats_source", "TEXT DEFAULT ''"),
        ("stats_computed_at", "TEXT DEFAULT NULL"),
    )),
    ("database_survey_coverage", ()),
    ("filesystem_survey_coverage", ()),
    ("resource_reachability", ()),
)


class _DetailTableSpec(NamedTuple):
    """Everything the generic detail-row reader/writer needs about one table.

    Derived from the DDL rather than restated, so a column added to a CREATE
    TABLE above is picked up here with no second edit. The alternative — a
    hand-maintained column list per table — is the shape that goes stale
    silently: the INSERT keeps working, the new column just never receives a
    value, and nothing fails.
    """
    table: str
    slug_column: str
    resource_type: str
    value_columns: tuple[str, ...]
    insert_columns: tuple[str, ...]
    json_columns: frozenset[str]
    order_by: str


#: Ordering for each detail table's rows: the order a person reads them in,
#: not insertion order. Anything not named here falls back to its slug column.
_DETAIL_TABLE_ORDER: dict[str, str] = {
    "database_schemas": "schema_name",
    "database_tables": "schema_name, table_name",
    "database_columns": "schema_name, table_name, ordinal_position, column_name",
    "database_column_profiles": "schema_name, table_name, column_name",
    "database_column_matches": "schema_name, table_name, column_name, question",
    "database_value_profiles": "schema_name, table_name, column_name",
    "database_value_profile_frequent_values": "schema_name, table_name, column_name, value_rank",
    "database_quality_proposals": "schema_name, table_name, column_name, test_type",
    "database_quality_results": "schema_name, table_name, column_name, test_type",
    "database_table_activity": "schema_name, table_name",
    "database_grants": "schema_name, object_name, grantee, privilege_type",
    "database_sql_objects": "schema_name, object_type, object_name",
    "database_settings": "setting_name",
    "filesystem_entries": "entry_path",
    "filesystem_data_files": "file_path",
}

_DETAIL_COLUMN_RE = re.compile(r"^\s*([a-z_][a-z0-9_]*)\s+[A-Z]", re.MULTILINE)
_DETAIL_TABLE_NAME_RE = re.compile(r"CREATE TABLE IF NOT EXISTS\s+([a-z_]+)")


def _parse_detail_table_spec(ddl: str) -> _DetailTableSpec | None:
    """Build a spec from one CREATE TABLE statement, or None if it is not one
    of the per-object detail tables (the coverage table is keyed differently
    and is handled by its own methods)."""
    name_match = _DETAIL_TABLE_NAME_RE.search(ddl)
    if not name_match:
        return None
    table = name_match.group(1)
    if table in (
        "database_survey_coverage",
        "filesystem_survey_coverage",
        # resource_reachability (Phase 1 slice #13) is keyed by
        # (filesystem_slug, probed_at, outcome) with its own dedicated
        # methods (record_reachability_check/get_latest_reachability/
        # list_reachability_history) -- it has no surveyed_at/source columns
        # and does not fit the generic (slug, surveyed_at, source, ...,
        # state) detail-row shape the reader/writer below assumes. Excluded
        # here the same way the two coverage tables are, for the same
        # reason: it would otherwise be auto-detected by its `filesystem_
        # slug` column and silently break write_detail_rows()'s generic
        # insert (no surveyed_at/source to insert into).
        "resource_reachability",
    ):
        return None

    # Column lines only: a constraint line starts with UNIQUE/FOREIGN/PRIMARY,
    # which the [a-z_] anchor already excludes.
    columns = [c for c in _DETAIL_COLUMN_RE.findall(ddl) if c != "id"]
    slug_candidates = [c for c in columns if c.endswith("_slug")]
    if not slug_candidates:
        return None
    slug_column = slug_candidates[0]
    value_columns = tuple(
        c for c in columns if c not in (slug_column, "surveyed_at", "source")
    )
    return _DetailTableSpec(
        table=table,
        slug_column=slug_column,
        resource_type="database" if slug_column == "database_slug" else "filesystem",
        value_columns=value_columns,
        insert_columns=(slug_column, "surveyed_at", "source") + value_columns,
        json_columns=frozenset(c for c in value_columns if c.endswith("_json")),
        order_by=_DETAIL_TABLE_ORDER.get(table, slug_column),
    )


_DETAIL_TABLE_SPECS: dict[str, _DetailTableSpec] = {
    spec.table: spec
    for spec in (_parse_detail_table_spec(ddl) for ddl in _DB_FS_DETAIL_TABLE_DDL)
    if spec is not None
}


def _detail_value(value):
    """Coerce one caller-supplied cell to something both backends store.

    dicts and lists become JSON text; bools become 0/1 (SQLite has no boolean
    and Postgres will not accept a Python bool into an INTEGER column); None
    stays None, which is the whole point — NULL means "not measured", and the
    row's `state` says why. Callers must not substitute 0 for it.
    """
    if isinstance(value, bool):
        return 1 if value else 0
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(_json_sanitize(list(value) if isinstance(value, tuple) else value))
    return value


def _decode_detail_row(row: dict) -> dict:
    """Decode `*_json` columns back to Python on the way out."""
    for key, value in list(row.items()):
        if key.endswith("_json") and isinstance(value, str) and value:
            try:
                row[key] = json.loads(value)
            except (ValueError, TypeError):
                # Leave the raw text rather than dropping it: a value that
                # will not parse is evidence of a bug worth seeing, and
                # silently turning it into None would read as "not measured".
                pass
    return row


#: `database_table_activity.stats_reset` words (Brief D 7f.3). The column is a
#: TEXT with three honest states and no room for a fourth column: a timestamp
#: is "Postgres reset the counters then"; NULL is "this survey did not read
#: it" (never "never reset"); and this word is "Postgres said NULL: the
#: counters have never been reset". Both words are truthy-or-None on purpose:
#: Change Rates compares them, and `never -> timestamp` IS a reset.
STATS_NEVER_RESET = "never"

#: A `database_surveys.source` or `filesystem_surveys.source` that records a publish, never a measurement.
#: Rows carrying it were written by publish steps that copied (or, in the
#: false-zero bug, invented) numbers; the string is never evidence.
NOT_A_MEASUREMENT_SOURCES = frozenset({"egeria-published"})

#: The order of a file system's survey rows, newest first (D-107-11/12/13): by surveyed_at; on a tie a measurement row
#: before a publish-proof row (NOT_A_MEASUREMENT_SOURCES); then the later-written row (the larger id). The CASE gives 0
#: for a NULL source on SQLite and Postgres alike (a bare `source = '...'` would be NULL, sorted first on one and last
#: on the other). Built from the set, sorted, so the SQL text is the same whatever order the set iterates in.
_PROOF_ROWS_LAST = ("CASE WHEN source IN ("
                    + ", ".join("'" + s.replace("'", "''") + "'" for s in sorted(NOT_A_MEASUREMENT_SOURCES))
                    + ") THEN 1 ELSE 0 END")
FILESYSTEM_SURVEYS_NEWEST_FIRST = f"surveyed_at DESC, {_PROOF_ROWS_LAST} ASC, id DESC"

#: Reason stamped on rows the false-zero repair marks.
FALSE_ZERO_REASON = "no measurement: publish step ran without a schema step"


def _survey_schema_info(row: dict) -> dict:
    data = row.get("survey_data") or {}
    if isinstance(data, str):
        try:
            data = json.loads(data or "{}")
        except (ValueError, TypeError):
            return {}
    info = data.get("schema_info") if isinstance(data, dict) else None
    return info if isinstance(info, dict) else {}


def is_measured_survey(row: dict | None) -> bool:
    """THE single definition of "this database_surveys row is a measurement".

    A survey row is a claim that something was measured. It is measured when
    (1) it is not marked invalid, (2) its source is an actual surveyor —
    never "egeria-published", which records a publish — and (3) its
    survey_data carries a non-empty schema_info. Used by the classic Publish
    route and the Survey Definition publish step; nothing else may re-derive
    it. `survey_data` may be the raw JSON text (as stored) or a dict.
    """
    if not row:
        return False
    if row.get("invalid_at"):
        return False
    if (row.get("source") or "") in NOT_A_MEASUREMENT_SOURCES:
        return False
    return bool(_survey_schema_info(row))


def is_false_zero_survey(row: dict) -> bool:
    """The DAMAGE itself: a publish-sourced row with no schema_info."""
    return ((row.get("source") or "") in NOT_A_MEASUREMENT_SOURCES
            and not _survey_schema_info(row))


def _target_held_by(target_json: object) -> object:
    """The `held_by` claim-affinity stamp in a run's target JSON, or None (absent or unreadable)."""
    try:
        target = json.loads(target_json or "{}")
    except (TypeError, ValueError):
        return None
    return target.get("held_by") if isinstance(target, dict) else None


def _target_request_type(target_json) -> str:
    """The top-level `request_type` of a runs row's target JSON, or "" when unreadable."""
    try:
        target = json.loads(target_json or "{}")
    except (TypeError, ValueError):
        return ""
    return str(target.get("request_type") or "") if isinstance(target, dict) else ""


#: The rows of a report that are ON it. A value-profile proof row with an `item_key` and NO `content_hash` is
#: `no_longer_measured` / `not_measured_this_run`: it names the PREVIOUS annotation of a measure this run did
#: not publish, which is not on this report (`record_profile_publish` writes a hash on every row that is).
#: Module-level, not a class attribute: trellis-analytics' RegistryReadView borrows these methods unbound.
_NATIVE_ANNOTATION_ON_REPORT = "NOT (item_key IS NOT NULL AND content_hash IS NULL)"


def is_re_walk_row(row: dict) -> bool:
    """TR-106: is this stored `filesystem_surveys` row Resource Explorer's OWN walk of the whole file system, with its totals?
    Not an Egeria publish proof (`egeria-published`), and not RE's walk BESIDE an Egeria-led Folder Survey (`walk-extensions`):
    that row carries RE's totals too, but Egeria's survey is the inventory there. One predicate for the inventory reader, the
    run credit (`_step_run_times`) and the survey tile, so the three cannot disagree."""
    sd = (row or {}).get("survey_data")
    return (row or {}).get("source") not in ("egeria-published", "walk-extensions") and isinstance(sd, dict) \
        and sd.get("total_files") is not None


class ProjectRegistry:
    # Process-wide cache: a Postgres `Engine` (connection pool) and whether
    # `_init_schema` has already run, keyed by `database_url`. Added
    # 2026-09-29 (PER-REQUEST-SERVER-LATENCY-IMPLEMENTED.md)
    # after live timing showed `ProjectRegistry()` costing 250-470ms on a
    # *warm* Postgres — every one of ~150 CREATE TABLE/ALTER TABLE/CREATE
    # INDEX statements in `_init_schema` round-tripping to Postgres, on
    # EVERY construction, because almost every route does
    # `registry = ProjectRegistry()` fresh rather than sharing one. Most of
    # those call sites are synchronous code running directly in an
    # `async def` route handler (not `asyncio.to_thread`-wrapped, the same
    # bug class `_init_schema`'s own `/questions` cousin was fixed for in
    # BY-ANALYSIS-PROGRESSIVE-AND-GRAPH-IMPLEMENTED.md §2a) — so this cost
    # was landing on the event loop thread itself, stalling every other
    # in-flight request (including ones touching no database at all, like
    # `/api/auth/me`) for as long as the schema re-verification took.
    #
    # The schema does not change while a process is running, so re-running
    # `_init_schema` on every construction was pure waste, not safety — the
    # real fix is "verify once per process", not "verify off the event
    # loop" (which would still pay the cost, just less visibly). Scoped to
    # Postgres URLs only: SQLite is test/dev-fallback only, tests construct
    # many distinct `tmp_path`-backed registries per session, and caching
    # those engines for the process lifetime would hold file descriptors
    # open long after each test is done with them for no benefit — the
    # actual shared-registry problem this fixes is exclusively Postgres.
    # `:memory:` is excluded on principle even though no current caller
    # uses it for `ProjectRegistry`: two independent in-memory databases
    # sharing a cached engine would silently merge their data.
    _pg_engine_cache: dict[str, Any] = {}
    _pg_schema_ready: set[str] = set()
    _pg_cache_lock = threading.Lock()
    # Registries already announced in this process (see `_log_open`). Keyed on
    # the full URL internally; only the credential-free label is ever logged.
    _opened_logged: set[str] = set()

    @classmethod
    def open_for_schema_apply(cls, **kwargs) -> "ProjectRegistry":
        """A registry that builds its engine and runs neither the setup nor the marker check: the apply command's.
        The mode is passed to the instance, never kept on the class (no shared state between threads, and a
        patched ProjectRegistry class cannot leak into a constructor)."""
        self = cls.__new__(cls)
        self._construct(schema_mode="apply", **kwargs)
        return self

    def __init__(self, db_path: str = "data/registry.db", database_url: str | None = None) -> None:
        self._construct(db_path, database_url)

    def _construct(self, db_path: str = "data/registry.db", database_url: str | None = None,
                   schema_mode: str | None = None) -> None:
        """The schema mode (TR-112b) comes from RE_SCHEMA_MODE. "auto" (the default) runs the schema setup here, as
        always. "external" never runs DDL: it checks the schema-version marker that `resource-explorer schema apply`
        wrote and raises SchemaNotReady when it is missing or for other code.

        database_url, when given, is used verbatim — bypassing the
        db_path sentinel/config-lookup logic below entirely. Added for the
        real-Postgres integration test tier (Phase 8): db_path's own
        sentinel special-casing has no way to point a ProjectRegistry at an
        explicit, isolated Postgres URL (e.g. a throwaway test schema)
        without either mutating global config or forcing SQLite.
        """
        self.db_path = db_path
        import os as _os
        if schema_mode is None:
            # "apply" is private to open_for_schema_apply's parameter: the environment value may only be auto or external.
            schema_mode = (_os.environ.get("RE_SCHEMA_MODE") or "auto").strip().lower()
            if schema_mode not in SCHEMA_MODES:
                raise ValueError(f"RE_SCHEMA_MODE must be one of {', '.join(SCHEMA_MODES)}, not {schema_mode!r}")
        self.schema_mode = schema_mode
        if database_url is not None:
            self.database_url = database_url
        elif db_path == "data/registry.db":
            from resource_explorer.config import get_config
            try:
                config = get_config()
                self.database_url = config.registry.database_url
            except Exception:
                import os
                self.database_url = os.environ.get("REGISTRY_DATABASE_URL", f"sqlite:///{db_path}")
        else:
            self.database_url = f"sqlite:///{db_path}"
        if not self.database_url:
            from resource_explorer.config import require_database_url

            require_database_url(self.database_url, "REGISTRY_DATABASE_URL", "registry")   # TR-12: names it

        if self.database_url.startswith("sqlite:///"):
            path_str = self.database_url[len("sqlite:///"):]
            if path_str and path_str != ":memory:":
                Path(path_str).parent.mkdir(parents=True, exist_ok=True)

        # pool_pre_ping: validate a pooled connection before handing it out, and
        # transparently replace it if the server has gone away. Without it a
        # connection severed while idle in the pool is discovered only when a
        # caller tries to use it, as
        # `psycopg2.OperationalError: server closed the connection unexpectedly`
        # — which then fails whatever that caller was doing.
        #
        # Observed 2026-08-20: a background org-import batch died on exactly
        # this and failed to register docling-graph. Nothing on the Postgres side
        # closed it — the container had been up 17 hours without restarting,
        # idle_session_timeout is 0, and it was at 25 of 1000 connections. This
        # is known Egeria-side behaviour against the shared instance, being
        # fixed upstream; RE's job is not to fix it here but to survive it.
        #
        # That distinction is the point. An upstream bug RE cannot control turned
        # into a lost registration because the pool handed out a connection it
        # had never checked. pre_ping costs one round-trip per checkout against a
        # local socket and makes the drop a reconnect instead of a failure — so
        # the upstream fix, whenever it lands, stops being load-bearing for us.
        #
        # pool_recycle bounds how long a connection may live regardless, so a
        # half-open connection that still answers a ping cannot linger forever.
        # Both are no-ops for SQLite, which is why they are not conditional.
        is_cacheable_pg = (
            self.database_url.startswith("postgresql")
            and ":memory:" not in self.database_url
        )
        # Diagnostic timing only (see PER-REQUEST-SERVER-LATENCY-IMPLEMENTED.md)
        # — this is the phase that turned out to dominate per-request cost
        # before the engine/schema cache above existed. Logged whenever it
        # is non-trivial, not gated behind a debug flag, since a construction
        # that is suddenly slow again is exactly what the next regression in
        # this class looks like.
        import time as _time

        _t0 = _time.perf_counter()
        ran_schema_init = False
        if is_cacheable_pg:
            # Reuse one Engine (and its connection pool) per database_url for
            # the life of the process, and run `_init_schema` at most once
            # per database_url — see the class docstring above. Double-
            # checked under the lock so two threads racing to construct the
            # first `ProjectRegistry()` for a URL don't both pay full init
            # cost (harmless — every statement is idempotent — but pointless).
            engine = ProjectRegistry._pg_engine_cache.get(self.database_url)
            if engine is None:
                with ProjectRegistry._pg_cache_lock:
                    engine = ProjectRegistry._pg_engine_cache.get(self.database_url)
                    if engine is None:
                        # pool_size/max_overflow raised from SQLAlchemy's
                        # defaults (5/10) 2026-09-29, alongside the caching
                        # above: caching means every `ProjectRegistry()` in
                        # this process now shares ONE pool rather than each
                        # getting its own, so a small pool that used to be
                        # merely wasteful (many short-lived per-request
                        # pools) became a real concurrency bottleneck.
                        # Measured directly: a concurrent burst of the
                        # by-analysis pane's boot requests (auth/me,
                        # projects, activity, databases, ~7 board reads) hit
                        # requests queued for a connection for 8-60+s at the
                        # old default. Postgres here allows 1000
                        # connections (`SHOW max_connections`), so 15+25 is
                        # nowhere near a real ceiling.
                        engine = create_engine(
                            self.database_url, pool_pre_ping=True, pool_recycle=1800,
                            pool_size=15, max_overflow=25,
                        )
                        ProjectRegistry._pg_engine_cache[self.database_url] = engine
            self.engine = engine
            if self.database_url not in ProjectRegistry._pg_schema_ready:
                with ProjectRegistry._pg_cache_lock:
                    if self.database_url not in ProjectRegistry._pg_schema_ready:
                        ran_schema_init = self._schema_at_start()
                        if self.schema_mode != "apply":
                            ProjectRegistry._pg_schema_ready.add(self.database_url)
        else:
            self.engine = create_engine(
                self.database_url, pool_pre_ping=True, pool_recycle=1800,
            )
            ran_schema_init = self._schema_at_start()
        _elapsed_ms = (_time.perf_counter() - _t0) * 1000
        if _elapsed_ms > 5:
            from resource_explorer.registry_label import describe_registry
            # The label, never the URL: the default URL carries a password.
            logging.getLogger(__name__).info(
                "registry_init %s ran_schema_init=%s elapsed_ms=%.1f",
                describe_registry(self.database_url), ran_schema_init, _elapsed_ms,
            )
        self._log_open()
        # Per-INSTANCE, self-invalidating cache for `get_database_surveys` —
        # see that method's docstring
        # (PER-REQUEST-SERVER-LATENCY-IMPLEMENTED.md's
        # "Registry cache staleness" addendum). Each entry is keyed on a
        # cheap freshness signature (`(max(surveyed_at), count(*))` for the
        # slug), not just the slug — so a stale entry is detected and
        # refetched automatically, regardless of WHICH `ProjectRegistry`
        # instance or process wrote the newer survey. This protects every
        # holder, including the three long-lived ones found 2026-09-29
        # (`run_queue.py`'s worker loop, `egeria_resync.EgeriaResync`) that
        # construct one instance and reuse it beyond a single request —
        # the original write-through-this-instance-only invalidation could
        # never see a survey a DIFFERENT instance or process wrote.
        self._database_surveys_cache: dict[str, tuple[tuple, list[dict]]] = {}

    def _log_open(self) -> None:
        """One INFO line per distinct registry opened in this process.

        Names host and database (or the SQLite basename) only. Servers build a
        `ProjectRegistry()` per request, so this is once per URL per process,
        not per construction or per query.
        """
        if self.database_url in ProjectRegistry._opened_logged:
            return
        ProjectRegistry._opened_logged.add(self.database_url)
        from resource_explorer.registry_label import describe_registry
        logging.getLogger(__name__).info("%s", describe_registry(self.database_url))

    @contextmanager
    def _conn(self):
        is_postgres = self.database_url.startswith("postgresql")
        raw_conn = self.engine.raw_connection()
        if not is_postgres:
            raw_conn.row_factory = sqlite3.Row
            # SQLite ships with foreign-key enforcement OFF. Production is
            # Postgres, which enforces — so without this the test backend is a
            # strictly *weaker* mirror of production, and any write that
            # violates a FK passes every test and fails live.
            #
            # That is not hypothetical. Two comments in this file already
            # describe deletion-order bugs found exactly this way (see remove()
            # and remove_database()), and on 2026-08-23 a peer session found
            # three orphaned project_analysis_findings rows in the live
            # Postgres for an unregistered slug — inserts that SQLite had
            # happily accepted in tests, absorbed live by a caller's broad
            # except+log.warning so nothing surfaced anywhere.
            #
            # Measured before adding: with the pragma off an orphan INSERT into
            # project_analysis_metrics succeeds; with it on the same statement
            # raises IntegrityError, matching Postgres.
            raw_conn.execute("PRAGMA foreign_keys=ON")
        conn = ConnectionWrapper(raw_conn, is_postgres, getattr(self, "_statement_counter", None))
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _add_author_column(self, conn, table_name: str) -> None:
        """Idempotent `author TEXT DEFAULT NULL` on a Curate table.

        Same SQL on SQLite and Postgres (`ADD COLUMN` with a NULL default is a
        metadata-only change on Postgres, no table rewrite). NULL, never `''`:
        rows written before authors were recorded have no author, and that must
        stay distinguishable from a row someone signed. Re-runs are no-ops
        because the column list is read first (`_get_table_columns`, same
        transaction).
        """
        if "author" not in self._get_table_columns(conn, table_name):
            conn.execute(f"ALTER TABLE {table_name} ADD COLUMN author TEXT DEFAULT NULL")

    def _add_credential_changed_at_column(self, conn) -> None:
        """Idempotent, additive, nullable `credential_changed_at` on `databases`.

        Same pattern and same SQL on SQLite and Postgres as `_add_author_column`
        (metadata-only on Postgres; column list read first so a re-run is a
        no-op). NULL = "before this was recorded", never ''.
        """
        if "credential_changed_at" not in self._get_table_columns(conn, "databases"):
            conn.execute("ALTER TABLE databases ADD COLUMN credential_changed_at TEXT DEFAULT NULL")

    def _add_server_last_run_columns(self, conn) -> None:
        """Idempotent, additive, nullable `last_run_at` / `last_run_candidates`
        on `db_servers` (a saved database source remembers its last run).

        Same pattern and same SQL on SQLite and Postgres as `_add_author_column`:
        `ADD COLUMN ... DEFAULT NULL` is metadata-only on Postgres, NULL (never
        '') keeps "never run" distinct from "ran, found nothing" (a stored
        '[]'), and the column list is read first so a re-run is a no-op.
        """
        existing = self._get_table_columns(conn, "db_servers")
        for col in ("last_run_at", "last_run_candidates"):
            if col not in existing:
                conn.execute(f"ALTER TABLE db_servers ADD COLUMN {col} TEXT DEFAULT NULL")

    def _widen_int4_size_columns(self, conn) -> None:
        """Postgres only: ALTER each `_PG_INT4_TO_BIGINT_COLUMNS` column from
        INTEGER to BIGINT. Idempotent (a column already bigint is skipped) and
        runs inside the caller's init transaction, so one failure rolls back
        the whole init. Each ALTER takes ACCESS EXCLUSIVE on its table and
        rewrites it (int4 -> int8 changes the on-disk width)."""
        if not conn.is_postgres:
            return
        # One catalog read for every listed table, by position (a substituted
        # connection/cursor need not carry column names). Anything unexpected
        # in what comes back means "skip", never "raise".
        wanted = set(_PG_INT4_TO_BIGINT_COLUMNS)
        tables = sorted({t for t, _ in wanted})
        rows = conn.execute(
            "SELECT table_name, column_name, data_type "
            "FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name IN ("
            + ", ".join("?" for _ in tables) + ")",
            tuple(tables),
        ).fetchall()
        found: set[tuple[str, str]] = set()
        for r in rows or []:
            try:
                key, dtype = (r[0], r[1]), r[2]
            except Exception:
                continue
            if key in wanted and isinstance(dtype, str) and dtype == "integer":
                found.add(key)
        pending = [k for k in _PG_INT4_TO_BIGINT_COLUMNS if k in found]
        if not pending:
            return
        # Scoped to this init transaction (SET LOCAL), so it cannot leak to
        # the pool. A table another process holds a lock on fails fast
        # instead of queueing behind it and blocking every later reader.
        conn.execute("SET LOCAL lock_timeout = '10s'")
        for _table, _col in pending:
            log.info("Widening %s.%s INTEGER -> BIGINT", _table, _col)
            try:
                conn.execute(
                    f"ALTER TABLE {_table} ALTER COLUMN {_col} TYPE BIGINT"
                )
            except Exception as exc:
                if getattr(exc, "pgcode", None) == "55P03" or "lock timeout" in str(exc).lower():
                    raise RuntimeError(
                        f"Could not widen {_table}.{_col} to BIGINT: another "
                        f"process holds a lock on {_table}; stop other "
                        f"Resource Explorer processes and restart."
                    ) from exc
                raise

    #: How long an ADD COLUMN waits for its table's lock before failing the start (a class attribute so a
    #: test can shorten it; production is 10 s).
    _DDL_LOCK_TIMEOUT = "10s"

    def _add_nullable_text_column(self, conn, table: str, column: str, existing: set[str],
                                  sql_type: str = "TEXT") -> None:
        """Additive, nullable, no default: an ADD COLUMN that rewrites nothing, and every older row reads
        NULL ("not recorded"). The same shape as resource_schedules.created_by and step_runs'
        engine_action_* columns: IF NOT EXISTS on Postgres so two processes starting together cannot fail
        each other; lock_timeout so a table another process holds fails fast instead of queueing every
        later reader behind it. SQLite has no IF NOT EXISTS here (single writer). `sql_type` is TEXT unless
        the column is a count (BIGINT) or a float (DOUBLE PRECISION), still with no default."""
        if not existing or column in existing:
            return
        if conn.is_postgres:
            conn.execute(f"SET LOCAL lock_timeout = '{self._DDL_LOCK_TIMEOUT}'")
        try:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {sql_type}"
                         if conn.is_postgres else f"ALTER TABLE {table} ADD COLUMN {column} {sql_type}")
        except Exception as exc:
            if getattr(exc, "pgcode", None) == "55P03" or "lock timeout" in str(exc).lower():
                raise RuntimeError(
                    f"Could not add {table}.{column}: another process holds a lock on {table}; "
                    "stop other Resource Explorer processes and restart.") from exc
            raise

    def _get_table_columns(self, conn, table_name: str) -> set[str]:
        """Columns currently on table_name, read through the SAME open
        transaction as the caller's CREATE TABLE — not a fresh connection via
        inspect(self.engine). That distinction matters on Postgres: a table
        just CREATEd in this transaction is invisible to a separate
        connection/inspector until commit, which made every "add column if
        missing" migration below think a brand-new table was missing columns
        it had literally just been created with, and crash trying to
        ALTER TABLE ADD a column that already existed. SQLite's PRAGMA
        table_info happened to dodge this (same-connection visibility), which
        is why the bug was invisible until this ran against real Postgres.
        """
        try:
            if conn.is_postgres:
                rows = conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = ? AND table_schema = current_schema()",
                    (table_name,),
                ).fetchall()
                return {r["column_name"] for r in rows}
            else:
                rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
                return {r["name"] for r in rows}
        except Exception:
            return set()

    def _add_user_id_to_keyed_table(
        self, conn, table: str, *, columns: str,
        column_names: "tuple[str, ...]", pk: "tuple[str, ...]",
    ) -> None:
        """Add `user_id` to a table whose PRIMARY KEY must widen to include it.

        The registry's usual convention — `CREATE TABLE IF NOT EXISTS` with the
        new shape, then `ALTER TABLE ... ADD COLUMN` for existing databases —
        is not enough for these two tables, and the reason is easy to miss:
        `ADD COLUMN` leaves the OLD two-column primary key in place. The
        column would appear, the code would write it, and the second user to
        touch a resource would get a duplicate-key error (Postgres) or silently
        overwrite the first (an `ON CONFLICT` naming the old key). The schema
        would look migrated and the isolation would not exist.

        So the key is widened too, per backend:

        * **Postgres** — `DROP CONSTRAINT <table>_pkey` then `ADD PRIMARY KEY`.
          Named by convention, and `IF EXISTS` covers a database where it was
          created some other way.
        * **SQLite** — no `DROP CONSTRAINT`, so the table is rebuilt: create
          the new shape under a temp name, copy every row (existing rows get
          `user_id = ''`, the shared/legacy bucket), drop, rename. Safe here
          because both tables are small, one row per resource, and the whole
          thing runs inside the caller's transaction.

        A no-op when `user_id` is already present, which is every run after the
        first and every freshly-created database.
        """
        existing = self._get_table_columns(conn, table)
        if not existing or "user_id" in existing:
            return

        pk_sql = ", ".join(pk)
        carried = [c for c in column_names if c != "user_id" and c in existing]
        if conn.is_postgres:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN user_id TEXT NOT NULL DEFAULT ''")
            conn.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {table}_pkey")
            conn.execute(f"ALTER TABLE {table} ADD PRIMARY KEY ({pk_sql})")
        else:
            tmp = f"{table}__user_id_migration"
            conn.execute(f"DROP TABLE IF EXISTS {tmp}")
            conn.execute(f"CREATE TABLE {tmp} ({columns}, PRIMARY KEY ({pk_sql}))")
            cols = ", ".join(carried)
            conn.execute(f"INSERT INTO {tmp} ({cols}) SELECT {cols} FROM {table}")
            conn.execute(f"DROP TABLE {table}")
            conn.execute(f"ALTER TABLE {tmp} RENAME TO {table}")
        log.info("registry: added user_id to %s and widened its primary key", table)

    def _migrate_repo_dispositions_to_entity_key(self, conn) -> None:
        """Widen `repo_dispositions`' primary key from `github_url` alone to
        `(entity_type, entity_slug)` — the schema half of generalizing
        disposition to database/filesystem resources (Backlog.md,
        "Disposition is NOT fixed here", 2026-09-22). No-op once
        `entity_slug` already exists: every run after the first, and every
        freshly-created database (the CREATE TABLE just above already
        declares the new shape).

        Backfill (every pre-migration row is `entity_type='repo'`):
        `entity_slug` is the row's own `project_slug` when non-empty — the
        repo's real, already-resolved slug, which can legitimately differ
        from a github_url-derived guess (a manual slug override, or a
        collision-avoidance rename — confirmed live in the shared dev
        registry: `odpi/egeria`'s row already carries `project_slug=
        'egeria_git'`, not the `_url_to_slug`-derived `'egeria'`). For the
        rarer never-imported candidate (`project_slug` `''` — 1 of 20 rows
        in the shared dev registry as of 2026-09-22), fall back to the same
        `_url_to_slug` derivation `org_importer.py` already uses for a
        candidate's entity_slug elsewhere (`resource_working_set`/
        `activity_log`) — see `add()` for what reconciles this if that repo
        is later imported under a *different* slug.
        """
        existing = self._get_table_columns(conn, "repo_dispositions")
        if not existing or "entity_slug" in existing:
            return
        from resource_explorer.github.org_importer import _url_to_slug

        conn.execute("ALTER TABLE repo_dispositions ADD COLUMN entity_type TEXT NOT NULL DEFAULT 'repo'")
        conn.execute("ALTER TABLE repo_dispositions ADD COLUMN entity_slug TEXT NOT NULL DEFAULT ''")
        rows = conn.execute("SELECT github_url, project_slug FROM repo_dispositions").fetchall()
        for row in rows:
            slug = row["project_slug"] or _url_to_slug(row["github_url"])
            conn.execute(
                "UPDATE repo_dispositions SET entity_slug = ? WHERE github_url = ?",
                (slug, row["github_url"]),
            )
        if conn.is_postgres:
            conn.execute("ALTER TABLE repo_dispositions DROP CONSTRAINT IF EXISTS repo_dispositions_pkey")
            conn.execute("ALTER TABLE repo_dispositions ADD PRIMARY KEY (entity_type, entity_slug)")
        else:
            tmp = "repo_dispositions__entity_key_migration"
            conn.execute(f"DROP TABLE IF EXISTS {tmp}")
            conn.execute(f"""
                CREATE TABLE {tmp} (
                    entity_type  TEXT NOT NULL DEFAULT 'repo',
                    entity_slug  TEXT NOT NULL,
                    github_url   TEXT DEFAULT '',
                    disposition  TEXT NOT NULL DEFAULT 'undecided',
                    reason       TEXT DEFAULT '',
                    decided_by   TEXT DEFAULT '',
                    decided_at   TEXT NOT NULL,
                    project_slug TEXT DEFAULT '',
                    PRIMARY KEY (entity_type, entity_slug)
                )
            """)
            conn.execute(
                f"INSERT INTO {tmp} (entity_type, entity_slug, github_url, disposition, "
                "reason, decided_by, decided_at, project_slug) "
                "SELECT entity_type, entity_slug, github_url, disposition, reason, "
                "decided_by, decided_at, project_slug FROM repo_dispositions"
            )
            conn.execute("DROP TABLE repo_dispositions")
            conn.execute(f"ALTER TABLE {tmp} RENAME TO repo_dispositions")
        log.info("registry: widened repo_dispositions primary key to (entity_type, entity_slug)")

    def _migrate_work_list_members_to_member_kind(self, conn) -> None:
        """Move a work list's kind from the list to each member (DESIGN-WORK-LISTS-WINNOWING-AND-MIXED-KINDS §5).

        Adds `work_list_members.entity_type`, backfills it from its list's `work_lists.entity_type` (every list
        before this held one kind, so that IS each member's kind), and widens the key to
        (work_list_slug, entity_type, entity_slug). A member whose list no longer exists keeps '' rather than a
        guessed 'repo': the member resolver then says "cannot link this kind", never a wrong kind.

        No-op when the column is there already (a fresh table, or a second start). Same shape as
        `_migrate_repo_dispositions_to_entity_key`: ALTER + backfill, then a constraint swap on Postgres and a
        table rebuild on SQLite (which cannot change a primary key in place).

        DDL on the shared registry: written here, applied only on the owner's go (§5)."""
        existing = self._get_table_columns(conn, "work_list_members")
        if not existing or "entity_type" in existing:
            return
        conn.execute("ALTER TABLE work_list_members ADD COLUMN entity_type TEXT NOT NULL DEFAULT ''")
        conn.execute(
            "UPDATE work_list_members SET entity_type = COALESCE(("
            "SELECT wl.entity_type FROM work_lists wl WHERE wl.slug = work_list_members.work_list_slug), '')"
            " WHERE entity_type = ''")
        if conn.is_postgres:
            conn.execute("ALTER TABLE work_list_members DROP CONSTRAINT IF EXISTS work_list_members_pkey")
            conn.execute("ALTER TABLE work_list_members ADD PRIMARY KEY (work_list_slug, entity_type, entity_slug)")
        else:
            tmp = "work_list_members__member_kind_migration"
            conn.execute(f"DROP TABLE IF EXISTS {tmp}")
            conn.execute(f"""
                CREATE TABLE {tmp} (
                    work_list_slug  TEXT NOT NULL,
                    entity_slug     TEXT NOT NULL,
                    rationale       TEXT NOT NULL DEFAULT '',
                    confidence      INTEGER,
                    added_at        TEXT NOT NULL,
                    entity_type     TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY (work_list_slug, entity_type, entity_slug)
                )
            """)
            conn.execute(
                f"INSERT INTO {tmp} (work_list_slug, entity_slug, rationale, confidence, added_at, entity_type) "
                "SELECT work_list_slug, entity_slug, rationale, confidence, added_at, entity_type "
                "FROM work_list_members")
            conn.execute("DROP TABLE work_list_members")
            conn.execute(f"ALTER TABLE {tmp} RENAME TO work_list_members")
        log.info("registry: work_list_members carries each member's kind; key widened to "
                 "(work_list_slug, entity_type, entity_slug)")

    def _migrate_repo_disposition_history_to_entity_key(self, conn) -> None:
        """Backfill `entity_type`/`entity_slug` on `repo_disposition_history`
        — the append-only companion to `repo_dispositions` above. No PK
        change needed here (it's keyed on its own `id`, never on
        `github_url`), so this is a plain backfill, not a rebuild.

        Prefers the slug `repo_dispositions` already resolved for a given
        `github_url` (keeps history consistent with the current-state row
        for the same repo); falls back to the same url-derived slug for a
        `github_url` that only ever appears in history (its current-state
        row was since deleted, or somehow never existed)."""
        existing = self._get_table_columns(conn, "repo_disposition_history")
        if not existing or "entity_slug" in existing:
            return
        from resource_explorer.github.org_importer import _url_to_slug

        conn.execute("ALTER TABLE repo_disposition_history ADD COLUMN entity_type TEXT NOT NULL DEFAULT 'repo'")
        conn.execute("ALTER TABLE repo_disposition_history ADD COLUMN entity_slug TEXT NOT NULL DEFAULT ''")
        current = {
            r["github_url"]: r["entity_slug"]
            for r in conn.execute("SELECT github_url, entity_slug FROM repo_dispositions").fetchall()
        }
        rows = conn.execute("SELECT id, github_url FROM repo_disposition_history").fetchall()
        for row in rows:
            slug = current.get(row["github_url"]) or _url_to_slug(row["github_url"])
            conn.execute(
                "UPDATE repo_disposition_history SET entity_slug = ? WHERE id = ?",
                (slug, row["id"]),
            )
        log.info("registry: backfilled repo_disposition_history.entity_type/entity_slug")

    def _search_path_schema(self) -> str:
        """Schema named by the connection URL's `options=-csearch_path=<name>`
        query parameter; `resource_explorer` when the URL does not pin one."""
        from urllib.parse import parse_qs, unquote, urlsplit
        opts = parse_qs(urlsplit(self.database_url).query).get("options", [])
        for opt in opts:
            for part in unquote(opt).split():
                if part.startswith("-csearch_path="):
                    name = part.split("=", 1)[1].split(",")[0].strip().strip('"')
                    if name and name.replace("_", "").isalnum():
                        return name
        return "resource_explorer"

    def _table_names(self) -> set[str]:
        """Table names in this registry's schema: information_schema for the
        pinned schema on Postgres, sqlite_master on SQLite. One query."""
        with self._conn() as conn:
            if self.database_url.startswith("postgresql"):
                rows = conn.execute(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = ? AND table_type = 'BASE TABLE'",
                    (self._search_path_schema(),),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table' "
                    "AND name NOT LIKE 'sqlite_%'"
                ).fetchall()
        return {r[0] for r in rows}

    # ── TR-112b: schema apply, the version marker, RE_SCHEMA_MODE ─────────────────────────────────────────────
    _SCHEMA_ADVISORY_LOCK = 7_112_002

    def _schema_at_start(self) -> bool:
        """What construction does about the schema: True when it ran the setup."""
        if self.schema_mode == "auto":
            self._run_schema_setup()
            return True
        if self.schema_mode == "external":
            self._require_schema_marker()
        return False

    @classmethod
    def schema_fingerprint(cls) -> str:
        """Hash of the schema-defining code, including what `_init_schema` imports (see schema_fingerprint.py)."""
        cached = cls.__dict__.get("_schema_fingerprint_cache")
        if cached:
            return cached
        from resource_explorer.schema_fingerprint import fingerprint
        digest = fingerprint(__name__, cls.__name__)
        cls._schema_fingerprint_cache = digest
        return digest

    _MARKER_DDL = ("CREATE TABLE IF NOT EXISTS schema_version ("
                   "id INTEGER PRIMARY KEY, schema_hash TEXT NOT NULL, statements INTEGER NOT NULL, applied_at TEXT NOT NULL)")

    def _read_schema_marker(self):
        """(hash, statements) from the marker row, or None when the table or row is missing."""
        try:
            with self._conn() as conn:
                if self.database_url.startswith("postgresql"):
                    found = conn.execute(
                        "SELECT 1 FROM information_schema.tables WHERE table_schema = ? AND table_name = 'schema_version'",
                        (self._search_path_schema(),)).fetchone()
                    if not found:
                        return None
                row = conn.execute("SELECT schema_hash, statements FROM schema_version WHERE id = 1").fetchone()
        except Exception:  # noqa: BLE001 - SQLite without the table
            return None
        return (row[0], int(row[1])) if row else None

    def _require_schema_marker(self) -> None:
        marker = self._read_schema_marker()
        if marker is None or marker[0] != self.schema_fingerprint():
            raise SchemaNotReady(
                "the RE schema is not at this version: run `resource-explorer schema apply` (the chart's schema Job) first. "
                + ("No schema-version marker was found." if marker is None else "The marker is for other code.")
                + " RE_SCHEMA_MODE=external never runs DDL.")

    def schema_apply(self) -> tuple[int, float]:
        """Run the schema setup once, write the marker, and return (statements, seconds). When the marker already
        matches this code nothing is sent but the marker read, and the stored statement count is returned. A
        Postgres advisory lock makes concurrent Jobs take turns, so the second finds the marker and does nothing."""
        import time as _t
        t0 = _t.perf_counter()
        lock_conn = None
        if self.database_url.startswith("postgresql"):
            lock_conn = self.engine.raw_connection()
            lock_conn.cursor().execute("SELECT pg_advisory_lock(%s)", (self._SCHEMA_ADVISORY_LOCK,))
        try:
            marker = self._read_schema_marker()
            if marker is not None and marker[0] == self.schema_fingerprint():
                return marker[1], _t.perf_counter() - t0
            self._statement_counter = [0]
            try:
                self._run_schema_setup()
                with self._conn() as conn:
                    conn.execute(self._MARKER_DDL)
                setup_statements = self._statement_counter[0] + 1
            finally:
                self._statement_counter = None
            from datetime import datetime, timezone
            with self._conn() as conn:
                conn.execute("DELETE FROM schema_version WHERE id = 1")
                conn.execute("INSERT INTO schema_version (id, schema_hash, statements, applied_at) VALUES (1, ?, ?, ?)",
                             (self.schema_fingerprint(), setup_statements, datetime.now(timezone.utc).isoformat()))
            return setup_statements, _t.perf_counter() - t0
        finally:
            if lock_conn is not None:
                lock_conn.cursor().execute("SELECT pg_advisory_unlock(%s)", (self._SCHEMA_ADVISORY_LOCK,))
                lock_conn.close()

    def _run_schema_setup(self) -> None:
        """Run `_init_schema` and log exactly one INFO line saying what it
        changed. Only called where setup actually runs (once per URL per
        process on Postgres), never per request. The introspection can never
        fail start-up, and a failure is reported as "not checked", never as
        "no schema change"."""
        log = logging.getLogger(__name__)
        try:
            before = self._table_names()
        except Exception as exc:  # noqa: BLE001 - introspection must not block start-up
            before = None
            check_error = type(exc).__name__
        self._init_schema()
        if before is None:
            log.info("registry: schema change not checked (%s)", check_error)
            return
        try:
            created = sorted(self._table_names() - before)
        except Exception as exc:  # noqa: BLE001
            log.info("registry: schema change not checked (%s)", type(exc).__name__)
            return
        if created:
            log.info("registry: created %d tables: %s", len(created), ", ".join(created))
        else:
            log.info("registry: no schema change")

    def _init_schema(self) -> None:
        with self._conn() as conn:
            if self.database_url.startswith("postgresql"):
                # A fresh database has no `resource_explorer` schema, and the
                # connection URL pins search_path to it, so every CREATE TABLE
                # below fails with "no schema has been selected to create in"
                # (found on trevor's first deployment, 2026-09-04). The vector
                # store already guards its schema the same way (trellis-vectorstore
                # pg.py); the registry now does too. The schema name is whatever
                # search_path resolves to for this connection.
                conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{self._search_path_schema()}"')
            conn.execute("""
                CREATE TABLE IF NOT EXISTS projects (
                    slug TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL,
                    github_url TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    homepage_url TEXT DEFAULT '',
                    docs_url TEXT DEFAULT '',
                    github_token_encrypted TEXT DEFAULT '',
                    collections TEXT DEFAULT '[]',
                    status TEXT DEFAULT 'active',
                    last_indexed_at TEXT DEFAULT '',
                    last_stats_fetched_at TEXT DEFAULT '',
                    last_commit_sha TEXT DEFAULT '',
                    last_surveyed_at TEXT DEFAULT '',
                    last_profiled_at TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    error_message TEXT DEFAULT '',
                    subproject_path TEXT DEFAULT '',
                    parent_slug TEXT DEFAULT '',
                    extra_docs_paths TEXT DEFAULT '[]',
                    egeria_asset_guid TEXT DEFAULT NULL,
                    governance_state TEXT DEFAULT 'certified',
                    group_slug TEXT DEFAULT ''
                )
            """)
            # Migrations: add new columns to existing databases
            existing = self._get_table_columns(conn, "projects")
            for col, defn in [
                ("last_commit_sha", "TEXT DEFAULT ''"),
                ("last_surveyed_at", "TEXT DEFAULT ''"),
                ("last_profiled_at", "TEXT DEFAULT ''"),
                ("subproject_path", "TEXT DEFAULT ''"),
                ("parent_slug", "TEXT DEFAULT ''"),
                ("extra_docs_paths", "TEXT DEFAULT '[]'"),
                ("egeria_asset_guid", "TEXT DEFAULT NULL"),
                ("governance_state", "TEXT DEFAULT 'certified'"),
                ("group_slug", "TEXT DEFAULT ''"),
            ]:
                if col not in existing:
                    conn.execute(f"ALTER TABLE projects ADD COLUMN {col} {defn}")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS project_groups (
                    slug TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS project_stats (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_slug TEXT NOT NULL,
                    fetched_at TEXT NOT NULL,
                    stars INTEGER,
                    forks INTEGER,
                    watchers INTEGER,
                    open_issues INTEGER,
                    contributors_count INTEGER,
                    commits_30d INTEGER,
                    commits_90d INTEGER,
                    releases_count INTEGER,
                    latest_release TEXT,
                    latest_release_at TEXT,
                    avg_release_interval_days INTEGER,
                    lines_of_code INTEGER,
                    file_count INTEGER,
                    repo_size_kb INTEGER,
                    primary_language TEXT,
                    language_breakdown TEXT DEFAULT '{}',
                    license TEXT DEFAULT '',
                    topics TEXT DEFAULT '',
                    repo_created_at TEXT DEFAULT '',
                    last_pushed_at TEXT DEFAULT '',
                    FOREIGN KEY (project_slug) REFERENCES projects(slug)
                )
            """)
            # Migrations: add new columns to existing databases
            existing_stats = self._get_table_columns(conn, "project_stats")
            for col, defn in [
                ("avg_release_interval_days", "INTEGER DEFAULT 0"),
                ("repo_size_kb", "INTEGER DEFAULT 0"),
                ("license", "TEXT DEFAULT ''"),
                # SPDX identifier (e.g. "MIT", "GPL-3.0", "Apache-2.0") — from
                # the same repo.get_license() call `license` (the human-
                # readable name) already comes from, so this is genuinely
                # free (no new API call). Added for LicenseClassifierSurveyor
                # (Assessment expansion plan B1) — a stable, well-known id is
                # far more reliable to classify against than free-text name
                # matching (e.g. "GNU General Public License v3.0" vs "GPL").
                ("license_spdx_id", "TEXT DEFAULT ''"),
                ("topics", "TEXT DEFAULT ''"),
                ("repo_created_at", "TEXT DEFAULT ''"),
                ("last_pushed_at", "TEXT DEFAULT ''"),
                ("ingestion_file_count", "INTEGER DEFAULT NULL"),
                ("ingestion_lines_of_code", "INTEGER DEFAULT NULL"),
                ("commits_365d", "INTEGER DEFAULT NULL"),
                # Lifecycle/repo-config flags — all free (already on the same
                # `repo` object StatsFetcher already has, zero extra API
                # calls), previously fetched but never persisted. Not all
                # are surfaced in Scouting's UI today, but kept for future
                # calculated attributes (per 2026-08-10 decision) — e.g. an
                # "actually still maintained" score could weight archived/
                # disabled/is_fork without a schema change later.
                ("archived", "INTEGER DEFAULT 0"),
                ("disabled", "INTEGER DEFAULT 0"),
                ("is_fork", "INTEGER DEFAULT 0"),
                ("is_template", "INTEGER DEFAULT 0"),
                ("default_branch", "TEXT DEFAULT ''"),
                ("has_issues", "INTEGER DEFAULT 1"),
                ("has_wiki", "INTEGER DEFAULT 1"),
                ("has_discussions", "INTEGER DEFAULT 0"),
                ("has_projects", "INTEGER DEFAULT 1"),
                ("has_pages", "INTEGER DEFAULT 0"),
                ("network_count", "INTEGER DEFAULT 0"),
                ("subscribers_count", "INTEGER DEFAULT 0"),
                ("visibility", "TEXT DEFAULT 'public'"),
                ("is_private", "INTEGER DEFAULT 0"),
                ("homepage", "TEXT DEFAULT ''"),
                ("mirror_url", "TEXT DEFAULT ''"),
                ("parent_full_name", "TEXT DEFAULT ''"),  # fork source, e.g. "torvalds/linux" — "" if not a fork
                ("allow_merge_commit", "INTEGER DEFAULT 1"),
                ("allow_squash_merge", "INTEGER DEFAULT 1"),
                ("allow_rebase_merge", "INTEGER DEFAULT 1"),
                ("allow_auto_merge", "INTEGER DEFAULT 0"),
                ("allow_update_branch", "INTEGER DEFAULT 0"),
                ("delete_branch_on_merge", "INTEGER DEFAULT 0"),
                # security_and_analysis: 7 boolean-ish feature toggles
                # (secret scanning, push protection, Dependabot updates,
                # etc.) — GitHub's own reported *configuration* state, not
                # findings. Stored as one JSON blob (mirrors
                # language_breakdown's existing convention) rather than 7
                # more columns, since it's always read/written as a unit.
                ("security_and_analysis_json", "TEXT DEFAULT '{}'"),
                # Deployments/environments — each its own extra API call
                # (get_environments()/get_deployments()), unlike everything
                # above. environments_json is a JSON list of environment
                # names; the rest describe only the single most recent
                # deployment, not full history (that's what the *_json
                # trend tables are for elsewhere in this codebase, and
                # deployment history isn't needed for a scouting-tier read).
                ("environments_json", "TEXT DEFAULT '[]'"),
                ("deployments_count", "INTEGER DEFAULT 0"),
                ("latest_deployment_at", "TEXT DEFAULT ''"),
                ("latest_deployment_environment", "TEXT DEFAULT ''"),
                ("latest_deployment_ref", "TEXT DEFAULT ''"),
            ]:
                if col not in existing_stats:
                    conn.execute(f"ALTER TABLE project_stats ADD COLUMN {col} {defn}")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS project_commits (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_slug TEXT NOT NULL,
                    sha TEXT NOT NULL,
                    message TEXT DEFAULT '',
                    author_name TEXT DEFAULT '',
                    author_email TEXT DEFAULT '',
                    committed_at TEXT NOT NULL,
                    UNIQUE(project_slug, sha),
                    FOREIGN KEY (project_slug) REFERENCES projects(slug)
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS project_code_symbols (
                    id             INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_slug   TEXT NOT NULL,
                    file_path      TEXT NOT NULL,
                    language       TEXT NOT NULL,
                    kind           TEXT NOT NULL,
                    name           TEXT NOT NULL,
                    qualified_name TEXT NOT NULL,
                    signature      TEXT DEFAULT '',
                    docstring      TEXT DEFAULT '',
                    summary        TEXT DEFAULT '',
                    start_line     INTEGER DEFAULT 0,
                    end_line       INTEGER DEFAULT 0,
                    parent_class   TEXT DEFAULT '',
                    return_type    TEXT DEFAULT '',
                    is_private     INTEGER DEFAULT 0,
                    is_async       INTEGER DEFAULT 0,
                    complexity     INTEGER DEFAULT 0,
                    UNIQUE(project_slug, file_path, qualified_name),
                    FOREIGN KEY (project_slug) REFERENCES projects(slug)
                )
            """)
            # Migrations: add new columns to existing databases (AST-ownership-
            # transfer plan Phase 3 — these five didn't exist before)
            existing_symbol_cols = self._get_table_columns(conn, "project_code_symbols")
            for col, defn in [
                ("parent_class", "TEXT DEFAULT ''"),
                ("return_type", "TEXT DEFAULT ''"),
                ("is_private", "INTEGER DEFAULT 0"),
                ("is_async", "INTEGER DEFAULT 0"),
                ("complexity", "INTEGER DEFAULT 0"),
            ]:
                if col not in existing_symbol_cols:
                    conn.execute(f"ALTER TABLE project_code_symbols ADD COLUMN {col} {defn}")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_symbols_slug_kind "
                "ON project_code_symbols(project_slug, kind)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_symbols_name "
                "ON project_code_symbols(project_slug, name)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_symbols_parent_class "
                "ON project_code_symbols(project_slug, parent_class)"
            )
            # project_code_markers — DESIGN-INTERFACE-SURFACE-IMPLEMENTED-
            # RUNG.md §3.1/Decisions §2. A separate table from
            # project_code_symbols, not columns on it: that table's key is
            # UNIQUE(project_slug, file_path, qualified_name), one row per
            # symbol, and a single handler can carry several registrations
            # (`@app.get(...)` and `@app.post(...)` on one function is
            # ordinary FastAPI) — columns would force a lossy flattening on
            # day one. A marker is a fact ABOUT a symbol, the same
            # relationship project_code_relationships already models with
            # its own table.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS project_code_markers (
                    id             INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_slug   TEXT NOT NULL,
                    file_path      TEXT NOT NULL,
                    start_line     INTEGER DEFAULT 0,
                    language       TEXT NOT NULL,
                    marker_kind    TEXT NOT NULL,
                    framework      TEXT DEFAULT '',
                    interface_kind TEXT NOT NULL,
                    detail         TEXT DEFAULT '',
                    qualified_name TEXT DEFAULT '',
                    FOREIGN KEY (project_slug) REFERENCES projects(slug)
                )
            """)
            # (project_slug, interface_kind) — how interface_surface reads;
            # (project_slug, qualified_name) — the join back to
            # project_code_symbols.
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_markers_slug_interface_kind "
                "ON project_code_markers(project_slug, interface_kind)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_markers_slug_qualified_name "
                "ON project_code_markers(project_slug, qualified_name)"
            )
            conn.execute("""
                CREATE TABLE IF NOT EXISTS project_code_relationships (
                    id                INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_slug      TEXT NOT NULL,
                    relationship_type TEXT NOT NULL DEFAULT 'inherits_from',
                    source_name       TEXT NOT NULL,
                    target_name       TEXT NOT NULL,
                    UNIQUE(project_slug, relationship_type, source_name, target_name),
                    FOREIGN KEY (project_slug) REFERENCES projects(slug)
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_relationships_source "
                "ON project_code_relationships(project_slug, source_name)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_relationships_target "
                "ON project_code_relationships(project_slug, target_name)"
            )
            conn.execute("""
                CREATE TABLE IF NOT EXISTS project_aliases (
                    alias        TEXT PRIMARY KEY,
                    project_slug TEXT NOT NULL,
                    confirmed_by TEXT DEFAULT 'user',
                    created_at   TEXT NOT NULL,
                    FOREIGN KEY (project_slug) REFERENCES projects(slug)
                )
            """)
            # Migrations: add additions / deletions to existing project_commits rows
            existing_commits = self._get_table_columns(conn, "project_commits")
            for col, defn in [
                ("additions", "INTEGER DEFAULT NULL"),
                ("deletions", "INTEGER DEFAULT NULL"),
            ]:
                if col not in existing_commits:
                    conn.execute(f"ALTER TABLE project_commits ADD COLUMN {col} {defn}")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS project_contributor_stats (
                    id            INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_slug  TEXT NOT NULL,
                    period_start  TEXT NOT NULL,
                    period_end    TEXT NOT NULL,
                    author_email  TEXT NOT NULL,
                    author_name   TEXT NOT NULL,
                    commits       INTEGER DEFAULT 0,
                    additions     INTEGER DEFAULT 0,
                    deletions     INTEGER DEFAULT 0,
                    tier          TEXT DEFAULT '',
                    UNIQUE(project_slug, period_start, period_end, author_email),
                    FOREIGN KEY (project_slug) REFERENCES projects(slug)
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_contributor_stats_slug "
                "ON project_contributor_stats(project_slug, period_start)"
            )
            # `user_id` (2026-09-04, plan §4 — "RE's conversation memory, keyed
            # by session_id with no owner, gains user_id the same way"). The
            # plan's isolation matrix is explicit that history is read only by
            # its owner while RAG retrieval stays shared, because the corpus is
            # shared by design and a person's own questions are not.
            #
            # No primary-key change needed here: the key is a surrogate id, so
            # this is a plain ADD COLUMN.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS conversation_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    turn_idx INTEGER NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    project_slug TEXT DEFAULT '',
                    user_id TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                )
            """)
            existing_ch = self._get_table_columns(conn, "conversation_history")
            if "user_id" not in existing_ch:
                conn.execute(
                    "ALTER TABLE conversation_history ADD COLUMN user_id TEXT NOT NULL DEFAULT ''"
                )
            # compile_id links a turn to the context_compiles row that shaped
            # the answer (2026-09-08, context-compilation-design.md §13). NULL
            # means "no compile behind this turn" — the RAG fallback path, an
            # EXAMPLES intent, or a turn written before the column existed.
            # Those three are the same absence for every consumer of the link
            # (there is no compile to join to), so one NULL is honest here where
            # a sentinel string would invent a distinction nothing can recover.
            if "compile_id" not in existing_ch:
                conn.execute(
                    "ALTER TABLE conversation_history ADD COLUMN compile_id TEXT DEFAULT NULL"
                )
            # Every compile the apps run, keyed by a content hash of its inputs
            # (spec, version, budget, target model, resolved candidates), so the
            # same inputs land on the same row and `hits` counts the repeats —
            # which doubles as the replayability measurement the design asks
            # for (§9): a compile_id that repeats is a compile that replayed.
            # manifest/derivation are stored verbatim as JSON; feedback and
            # conversation turns point here rather than carrying copies.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS context_compiles (
                    compile_id    TEXT PRIMARY KEY,
                    project_slug  TEXT NOT NULL,
                    question      TEXT NOT NULL DEFAULT '',
                    spec_id       TEXT NOT NULL DEFAULT '',
                    budget        INTEGER NOT NULL DEFAULT 0,
                    used          INTEGER NOT NULL DEFAULT 0,
                    manifest      TEXT NOT NULL,
                    derivation    TEXT NOT NULL,
                    user_id       TEXT NOT NULL DEFAULT '',
                    session_id    TEXT NOT NULL DEFAULT '',
                    hits          INTEGER NOT NULL DEFAULT 1,
                    created_at    TEXT NOT NULL,
                    last_seen_at  TEXT NOT NULL
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_context_compiles_slug "
                "ON context_compiles(project_slug, created_at)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_conv_session "
                "ON conversation_history(session_id, turn_idx)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_conv_user "
                "ON conversation_history(user_id, session_id)"
            )
            conn.execute("""
                CREATE TABLE IF NOT EXISTS project_dependencies (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_slug TEXT NOT NULL,
                    dep_name TEXT NOT NULL,
                    dep_version TEXT DEFAULT '',
                    dep_type TEXT DEFAULT 'runtime',
                    ecosystem TEXT DEFAULT '',
                    source_file TEXT DEFAULT '',
                    indexed_at TEXT NOT NULL,
                    FOREIGN KEY (project_slug) REFERENCES projects(slug)
                )
            """)
            # Migration: add dep_version_source if not present (existing databases).
            #
            # This is the provenance for `dep_version`, added 2026-09-01 alongside
            # DependencyParser's Gradle version resolution — see
            # ingestion/dependency_parser.py's `_dep()` docstring for the full
            # rationale. Vocabulary:
            #   "declared"               — the manifest wrote this version at the
            #                              dependency's own declaration site.
            #   "variable_interpolation" — substituted from a same-file variable
            #                              (Gradle `ext { xVersion = '...' }`).
            #   "version_catalog"        — substituted from `gradle/libs.versions.toml`.
            #   ""                       — either no version was recorded at all
            #                              (dep_version is also '') or, for rows
            #                              written before this column existed,
            #                              unknown provenance for a version that
            #                              IS present. Never treat '' + a non-empty
            #                              dep_version as "declared" — that is
            #                              exactly the substituted-reused-as-
            #                              declared confusion this column exists
            #                              to prevent. A backfill would need to
            #                              re-run the parser, not guess.
            existing_deps = self._get_table_columns(conn, "project_dependencies")
            if "dep_version_source" not in existing_deps:
                conn.execute(
                    "ALTER TABLE project_dependencies ADD COLUMN dep_version_source TEXT DEFAULT ''"
                )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_deps_slug "
                "ON project_dependencies(project_slug)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_deps_name "
                "ON project_dependencies(dep_name)"
            )
            conn.execute("""
                CREATE TABLE IF NOT EXISTS project_file_type_counts (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_slug TEXT NOT NULL,
                    surveyed_at  TEXT NOT NULL,
                    type_label   TEXT NOT NULL,
                    file_count   INTEGER NOT NULL,
                    source       TEXT DEFAULT 'extension',
                    details_json TEXT DEFAULT NULL,
                    FOREIGN KEY (project_slug) REFERENCES projects(slug)
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_file_type_slug "
                "ON project_file_type_counts(project_slug)"
            )
            # Migration: add details_json if not present (existing databases)
            existing_ftc = self._get_table_columns(conn, "project_file_type_counts")
            if "details_json" not in existing_ftc:
                conn.execute(
                    "ALTER TABLE project_file_type_counts ADD COLUMN details_json TEXT DEFAULT NULL"
                )
            conn.execute("""
                CREATE TABLE IF NOT EXISTS project_file_inventory (
                    id               INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_slug     TEXT NOT NULL,
                    file_path        TEXT NOT NULL,
                    file_size_bytes  BIGINT DEFAULT 0,
                    indexed_at       TEXT NOT NULL,
                    UNIQUE(project_slug, file_path),
                    FOREIGN KEY (project_slug) REFERENCES projects(slug)
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_file_inventory_slug "
                "ON project_file_inventory(project_slug)"
            )
            # file_mode: the git tree entry's mode bits ("100644" regular,
            # "100755" executable, "120000" symlink) — free data already in
            # the get_git_tree() response this table's writer already calls,
            # just never captured before (Assessment sub-resource cataloging
            # plan, D9 Tier 1). Default '' (unknown/never refreshed since
            # this column existed), not a fabricated mode.
            existing_fi = self._get_table_columns(conn, "project_file_inventory")
            if "file_mode" not in existing_fi:
                conn.execute(
                    "ALTER TABLE project_file_inventory ADD COLUMN file_mode TEXT DEFAULT ''"
                )
            conn.execute("""
                CREATE TABLE IF NOT EXISTS project_egeria_surveys (
                    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_slug       TEXT NOT NULL,
                    surveyed_at        TEXT NOT NULL,
                    egeria_report_guid TEXT NOT NULL,
                    published_at       TEXT NOT NULL,
                    annotation_count   INTEGER DEFAULT NULL,
                    UNIQUE(project_slug, surveyed_at),
                    FOREIGN KEY (project_slug) REFERENCES projects(slug)
                )
            """)
            # Migration: add annotation_count if not present (existing databases)
            existing_es = self._get_table_columns(conn, "project_egeria_surveys")
            if "annotation_count" not in existing_es:
                conn.execute(
                    "ALTER TABLE project_egeria_surveys ADD COLUMN annotation_count INTEGER DEFAULT NULL"
                )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_egeria_surveys_slug "
                "ON project_egeria_surveys(project_slug)"
            )
            # Per-annotation-type publish history (2026-08-24 — direct
            # feedback: the Survey Results dashboards had no publish/status
            # signal per card at all, and "we should already have all of
            # that information if it's been published to Egeria" is right —
            # EgeriaPublisher already knows exactly which annotation_types
            # went into each publish, in-memory, at the moment it happens.
            # This just persists that instead of discarding it. One row per
            # distinct annotation_type per publish (not one row per
            # individual annotation instance — a repo can emit dozens of
            # QualityScoreAnnotation rows in one survey, only "was this
            # *type* published, and when" matters for the dashboard badge).
            # analysis_catalog.yaml's own `annotation_types` field per
            # analysis_id is the join key back to a specific Results
            # dashboard — see get_last_published_annotation_types() and
            # GET /api/projects/{slug}/survey-results's use of it.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS project_published_annotation_types (
                    id               INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_slug     TEXT NOT NULL,
                    annotation_type  TEXT NOT NULL,
                    published_at     TEXT NOT NULL,
                    egeria_report_guid TEXT NOT NULL DEFAULT ''
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_published_annotation_types_slug "
                "ON project_published_annotation_types(project_slug, annotation_type)"
            )
            # Migration 2026-09-11: two AnnotationType values were shortened
            # forms of the Egeria type name ("SchemaAnalysis",
            # "RequestForAction") while the catalog declared the full names.
            # Rows written under the short names are renamed so the
            # declared-vs-received join reads them.
            #
            # Guarded by a read, and placed AFTER the index. The first version
            # ran the UPDATE unconditionally, before CREATE INDEX IF NOT
            # EXISTS, and deadlocked every process that opened the registry
            # concurrently: an UPDATE takes RowExclusiveLock even when it
            # matches no rows, CREATE INDEX wants ShareLock, and two openers
            # each held the first while waiting for the second. The answer
            # layer opens one registry per question, sixteen at a time, so
            # the Dashboard by question hit it on every load. Now a process
            # that finds nothing to rename takes no write lock at all, which
            # is every process after the first.
            for short, full in (
                ("SchemaAnalysis", "SchemaAnalysisAnnotation"),
                ("RequestForAction", "RequestForActionAnnotation"),
            ):
                stale = conn.execute(
                    "SELECT 1 FROM project_published_annotation_types WHERE annotation_type = ? LIMIT 1",
                    (short,),
                ).fetchone()
                if stale:
                    conn.execute(
                        "UPDATE project_published_annotation_types SET annotation_type = ? "
                        "WHERE annotation_type = ?",
                        (full, short),
                    )
            # Which ANALYSES a publish covered, recorded directly.
            #
            # project_published_annotation_types above answers the same
            # question by inference — join a publish's annotation types against
            # each analysis's declared ones — and that only worked while every
            # type had exactly one producer. It stopped being true the moment a
            # second analysis produced a QualityScoreAnnotation, after which NO
            # analysis could earn an attributable publish and every card showed
            # the hedged "Repo published". The inference was always going to
            # break that way; nothing prevented a second producer.
            #
            # The publishing side knows the answer outright — SurveyOrchestrator
            # records the step keys it ran on SurveyResult.steps_run — so this
            # stores it instead of re-deriving it afterwards.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS project_published_analyses (
                    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_slug       TEXT NOT NULL,
                    analysis_id        TEXT NOT NULL,
                    published_at       TEXT NOT NULL,
                    egeria_report_guid TEXT NOT NULL DEFAULT ''
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_published_analyses_slug "
                "ON project_published_analyses(project_slug, analysis_id)"
            )
            conn.execute("""
                CREATE TABLE IF NOT EXISTS project_data_profiles (
                    id               INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_slug     TEXT NOT NULL,
                    file_path        TEXT NOT NULL,
                    profiled_at      TEXT NOT NULL,
                    format           TEXT NOT NULL,
                    row_count        BIGINT DEFAULT NULL,
                    col_count        INTEGER DEFAULT NULL,
                    schema_json      TEXT DEFAULT NULL,
                    null_summary     TEXT DEFAULT '',
                    file_size_bytes  BIGINT DEFAULT 0,
                    UNIQUE(project_slug, file_path),
                    FOREIGN KEY (project_slug) REFERENCES projects(slug)
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_data_profiles_slug "
                "ON project_data_profiles(project_slug)"
            )
            # Analysis results reduce to exactly two real shapes — "list of
            # typed findings" and "aggregate snapshot metric(s)" — so every
            # analysis kind registers into ONE of these two generic tables
            # via a `kind` discriminator instead of getting its own bespoke
            # table. Four per-kind tables (project_security_findings,
            # project_documentation_findings, project_data_profile_snapshots,
            # project_api_structure_snapshots) preceded them; their rows were
            # migrated forward on 2026-08-08 and the tables were dropped on
            # 2026-08-31 after a soak period.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS project_analysis_findings (
                    id           INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_slug TEXT NOT NULL,
                    kind         TEXT NOT NULL,
                    surveyed_at  TEXT NOT NULL,
                    check_name   TEXT NOT NULL,
                    label        TEXT NOT NULL,
                    summary      TEXT DEFAULT '',
                    confidence   INTEGER DEFAULT 100,
                    detail_json  TEXT DEFAULT NULL,
                    scope_locator TEXT DEFAULT '',
                    FOREIGN KEY (project_slug) REFERENCES projects(slug)
                )
            """)
            # Migration: add scope_locator to project_analysis_findings for
            # DBs created before the repo scope-narrowing funnel plan
            # (docs/repo-scope-narrowing-funnel.md), D5/D6 — '' = whole-
            # resource, matching every pre-existing row unchanged.
            # Migration (2026-09-11): the inventory records whether a file is
            # the repository's own or somebody else's library checked in.
            # DEFAULT 0 = own, matching every pre-existing row until its
            # project is re-indexed; readers exclude vendored rows by default.
            inv_cols = self._get_table_columns(conn, "project_file_inventory")
            if "vendored" not in inv_cols:
                conn.execute("ALTER TABLE project_file_inventory ADD COLUMN vendored INTEGER DEFAULT 0")
            # TR-62b provenance (Architect ruling 2026-11-19): the Prefect flow run that wrote these rows, so "which
            # run replaced the inventory" is read, not inferred from timestamps (hedwig, run 0065c765). NULL for a
            # write from no flow run (in-process, CLI) and for every row written before this column; no backfill.
            if "flow_run_id" not in inv_cols:
                conn.execute("ALTER TABLE project_file_inventory ADD COLUMN flow_run_id TEXT DEFAULT NULL")
            existing_findings_cols = self._get_table_columns(conn, "project_analysis_findings")
            if "scope_locator" not in existing_findings_cols:
                conn.execute(
                    "ALTER TABLE project_analysis_findings ADD COLUMN scope_locator TEXT DEFAULT ''"
                )
            # Migration: add egeria_annotation_guid for
            # docs/annotation-linking-plan.md Phase 1 — the Egeria Annotation
            # GUID this finding row was published as, when known.
            #
            # DEFAULT NULL, not '': every pre-existing row (~68,000 measured
            # 2026-08-31) gets NULL, same as a brand-new row that has not been
            # published yet — both genuinely mean "no known GUID" (plan Q3)
            # and this migration does not claim to know more than that. NULL
            # is used rather than '' specifically so this column never writes
            # an empty string as if it were a real (if empty) capture attempt
            # — see mark_finding_guid's docstring for why a failed publish
            # must not look like a completed one here. This mirrors the
            # existing `projects.egeria_asset_guid TEXT DEFAULT NULL` column
            # above (line ~486), not the `TEXT DEFAULT ''` convention used for
            # scope_locator, deliberately: scope_locator's '' is itself a
            # meaningful value ("whole resource"); this column has no such
            # meaningful empty state.
            if "egeria_annotation_guid" not in existing_findings_cols:
                conn.execute(
                    "ALTER TABLE project_analysis_findings "
                    "ADD COLUMN egeria_annotation_guid TEXT DEFAULT NULL"
                )
            # Migration: add superseded_at — "a run that finds nothing
            # retires the previous run's findings" (docs/Backlog.md,
            # 2026-09-13 cve_scan defect). NULL = still current, matching
            # every pre-existing row (nothing was ever superseded before
            # this column existed). Set only by upsert_finding() when a
            # caller opts in with supersedes_previous=True; see that
            # method's docstring. query_findings() (the "current answer"
            # reader) excludes rows where this is set; query_findings_
            # history_raw() and query_findings_all_runs() do not — a
            # superseded row is never deleted, only stopped being served
            # as current.
            if "superseded_at" not in existing_findings_cols:
                conn.execute(
                    "ALTER TABLE project_analysis_findings "
                    "ADD COLUMN superseded_at TEXT DEFAULT NULL"
                )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_analysis_findings_slug_kind "
                "ON project_analysis_findings(project_slug, kind)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_analysis_findings_scope "
                "ON project_analysis_findings(project_slug, kind, scope_locator)"
            )
            conn.execute("""
                CREATE TABLE IF NOT EXISTS project_analysis_metrics (
                    id           INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_slug TEXT NOT NULL,
                    kind         TEXT NOT NULL,
                    surveyed_at  TEXT NOT NULL,
                    metric_name  TEXT NOT NULL,
                    metric_value REAL NOT NULL,
                    detail_json  TEXT DEFAULT NULL,
                    scope_locator TEXT DEFAULT '',
                    FOREIGN KEY (project_slug) REFERENCES projects(slug)
                )
            """)
            existing_metrics_cols = self._get_table_columns(conn, "project_analysis_metrics")
            if "scope_locator" not in existing_metrics_cols:
                conn.execute(
                    "ALTER TABLE project_analysis_metrics ADD COLUMN scope_locator TEXT DEFAULT ''"
                )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_analysis_metrics_slug_kind "
                "ON project_analysis_metrics(project_slug, kind, metric_name)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_analysis_metrics_scope "
                "ON project_analysis_metrics(project_slug, kind, metric_name, scope_locator)"
            )
            # ── step_runs — one row per step execution (design §17.2) ──────
            #
            # What a step actually COST, as a vector, replacing the
            # `<step>_elapsed`/`<step>_connects` metrics scattered across
            # project_analysis_metrics rows. Those measured one axis, seconds,
            # which is the axis the funnel argument is not really about: a
            # step that waits on the network is cheap in CPU and slow in wall
            # time, and for repositories the scarce resource is the GitHub
            # rate budget rather than either.
            #
            # **No FOREIGN KEY on `slug`, deliberately.** Every other table
            # here keys to `projects(slug)`, and this one records runs for
            # repositories, databases AND filesystems — three different
            # parent tables. A FK to one of them would reject two thirds of
            # the rows; `entity_type` carries which one instead.
            #
            # **`metrics`/`declared` are TEXT holding JSON, not `jsonb`.**
            # §17.2 writes `jsonb`, and this registry runs on Postgres in
            # production and SQLite as a fallback (CLAUDE.md's tech-stack
            # table) with one DDL for both — `PostgresCursorWrapper.
            # _translate_sql` translates AUTOINCREMENT and GROUP_CONCAT and
            # has no jsonb story, and every other JSON column in this file is
            # TEXT (`detail_json`, `survey_data`, the `_json` suffix the
            # detail-table reader keys off). One backend-specific column type
            # here would mean two read paths — psycopg2 hands back a dict,
            # sqlite3 a string — for a table whose whole purpose is to be
            # queried uniformly. Recorded as a knowing deviation.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS step_runs (
                    id            INTEGER PRIMARY KEY AUTOINCREMENT,
                    slug          TEXT NOT NULL,
                    entity_type   TEXT NOT NULL DEFAULT 'repo',
                    step_key      TEXT NOT NULL,
                    surveyed_at   TEXT NOT NULL,
                    source        TEXT NOT NULL DEFAULT 'local',
                    executor      TEXT NOT NULL DEFAULT 'local',
                    executor_ref  TEXT DEFAULT '',
                    demanded_by   TEXT DEFAULT '',
                    metrics       TEXT DEFAULT '{}',
                    declared      TEXT DEFAULT '{}',
                    disagreement  TEXT DEFAULT '',
                    surveyed_as   TEXT DEFAULT '',
                    flow_run_id   TEXT DEFAULT '',
                    dispatch_failed TEXT DEFAULT '',
                    engine_action_guid        TEXT DEFAULT '',
                    engine_action_status      TEXT DEFAULT '',
                    engine_action_message     TEXT DEFAULT '',
                    engine_action_read_at     TEXT DEFAULT '',
                    engine_action_read_error  TEXT DEFAULT '',
                    survey_report_guid        TEXT DEFAULT '',
                    survey_report_at          TEXT DEFAULT '',
                    report_read_at            TEXT DEFAULT '',
                    report_annotation_count    INTEGER DEFAULT NULL,
                    submit_error              TEXT DEFAULT '',
                    submitted_by              TEXT DEFAULT ''
                )
            """)
            # `entity_type` and `executor_ref` post-date the first shape this
            # table shipped in during development — the same seam
            # `_DB_FS_DETAIL_TABLE_MIGRATIONS` exists for, and for the same
            # reason: CREATE TABLE IF NOT EXISTS is a no-op against a table
            # that already exists in the shared registry.
            _step_run_cols = self._get_table_columns(conn, "step_runs")
            for _col, _ddl in (
                ("entity_type", "TEXT NOT NULL DEFAULT 'repo'"),
                ("executor_ref", "TEXT DEFAULT ''"),
                ("demanded_by", "TEXT DEFAULT ''"),
                # design REPLY-DATABASE-CREDENTIAL-CAPABILITY-VISIBILITY.md
                # §4 — which credential identity this run executed as;
                # `source`/`executor` already say WHO ran it.
                ("surveyed_as", "TEXT DEFAULT ''"),
                # Prefect dispatch honesty (2026-09-28,
                # PREFECT-DISPATCH-HONESTY-IMPLEMENTED.md).
                # ADD-only, existing rows untouched: `executor`/`executor_ref`
                # keep their exact prior meaning ('local'/'prefect' strings).
                # `flow_run_id` is the real Prefect flow-run id, populated
                # only when `executor='prefect'` genuinely dispatched —
                # checkable against Prefect's own `POST /api/flow_runs/filter`
                # rather than merely asserted. `dispatch_failed` is the
                # exception text when a Prefect dispatch was ATTEMPTED and
                # fell back to local execution, so a row can distinguish
                # "never tried Prefect" (both empty, `executor='local'` by
                # design) from "tried Prefect and it failed" (`dispatch_failed`
                # non-empty, `executor='local'` because the work still ran,
                # just not through Prefect).
                ("flow_run_id", "TEXT DEFAULT ''"),
                ("dispatch_failed", "TEXT DEFAULT ''"),
                # Native Egeria survey launch (2026-09-30,
                # NATIVE-EGERIA-SURVEY-LAUNCH-IMPLEMENTED.md).
                # ADD-only and entirely separate from the Prefect columns
                # above: a whole-definition run still stores `flow_run_id`
                # and never touches these. These are the PROOF a native
                # survey row's status words derive from --
                # `engine_action_guid` (Egeria accepted the submission),
                # `engine_action_status`/`_message`/`_read_at` (Egeria's OWN
                # status word, message and the moment RE read them back),
                # `survey_report_guid`/`survey_report_at` (the report Egeria
                # says the action originated), `report_read_at`/
                # `report_annotation_count` (the report was read into RE).
                # `submit_error` is a submission that never got a GUID.
                ("engine_action_guid", "TEXT DEFAULT ''"),
                ("engine_action_status", "TEXT DEFAULT ''"),
                ("engine_action_message", "TEXT DEFAULT ''"),
                ("engine_action_read_at", "TEXT DEFAULT ''"),
                ("engine_action_read_error", "TEXT DEFAULT ''"),
                ("survey_report_guid", "TEXT DEFAULT ''"),
                ("survey_report_at", "TEXT DEFAULT ''"),
                ("report_read_at", "TEXT DEFAULT ''"),
                ("report_annotation_count", "INTEGER DEFAULT NULL"),
                ("submit_error", "TEXT DEFAULT ''"),
                ("submitted_by", "TEXT DEFAULT ''"),
            ):
                if _step_run_cols and _col not in _step_run_cols:
                    conn.execute(f"ALTER TABLE step_runs ADD COLUMN {_col} {_ddl}")
            # Migration: Egeria's own request and start times for a native survey's engine action (owner,
            # 2026-10-12, "yes on the start time"). ISO UTC strings, nullable, no default: an ADD COLUMN
            # that rewrites nothing; NULL = Egeria did not state it (or the row predates the column).
            # IF NOT EXISTS on Postgres so two processes starting together cannot fail each other; lock_timeout
            # as the created_by / BIGINT migrations, so a held table fails fast instead of queueing readers.
            for _col in ("engine_action_requested_at", "engine_action_started_at"):
                if _step_run_cols and _col not in _step_run_cols:
                    if conn.is_postgres:
                        conn.execute("SET LOCAL lock_timeout = '10s'")
                    try:
                        conn.execute(f"ALTER TABLE step_runs ADD COLUMN IF NOT EXISTS {_col} TEXT"
                                     if conn.is_postgres else f"ALTER TABLE step_runs ADD COLUMN {_col} TEXT")
                    except Exception as exc:
                        if getattr(exc, "pgcode", None) == "55P03" or "lock timeout" in str(exc).lower():
                            raise RuntimeError(
                                f"Could not add step_runs.{_col}: another process holds a lock on "
                                "step_runs; stop other Resource Explorer processes and restart.") from exc
                        raise
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_step_runs_step "
                "ON step_runs(step_key, surveyed_at)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_step_runs_slug "
                "ON step_runs(slug, surveyed_at)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_step_runs_engine_action "
                "ON step_runs(engine_action_guid)"
            )
            # ── native_survey_annotations — the annotations of an Egeria
            # SurveyReport read back into RE (native Egeria survey launch).
            #
            # **Idempotent by the key that survives a re-read: the report's
            # own GUID plus the annotation's GUID.** Reading the same report
            # twice (a retried refresh, a second browser polling) must never
            # write a second copy, and a count keyed on anything Egeria can
            # merge would be blind to a collision (reference: egeria dedup
            # and link patterns). A SECOND RUN produces a NEW report with new
            # GUIDs, so its rows sit beside the first run's, dated by
            # `report_at` -- the same append-and-read-the-latest shape
            # `database_surveys` and `query_findings` already use.
            # No FOREIGN KEY on the slug: databases and filesystems are
            # different parent tables (same reasoning as `step_runs`).
            conn.execute("""
                CREATE TABLE IF NOT EXISTS native_survey_annotations (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    entity_type     TEXT NOT NULL,
                    slug            TEXT NOT NULL,
                    process_qualified_name TEXT NOT NULL DEFAULT '',
                    engine_action_guid TEXT NOT NULL DEFAULT '',
                    report_guid     TEXT NOT NULL,
                    report_at       TEXT NOT NULL DEFAULT '',
                    annotation_guid TEXT NOT NULL,
                    annotation_type TEXT DEFAULT '',
                    analysis_step   TEXT DEFAULT '',
                    summary         TEXT DEFAULT '',
                    explanation     TEXT DEFAULT '',
                    confidence      INTEGER DEFAULT NULL,
                    detail_json     TEXT DEFAULT '{}',
                    read_at         TEXT NOT NULL DEFAULT '',
                    UNIQUE (report_guid, annotation_guid)
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_native_survey_annotations_res "
                "ON native_survey_annotations(entity_type, slug, report_at)"
            )
            # ── board_summary — one row per (entity_type, slug, board_id):
            # the persisted headline/state/COUNTS a By-analysis board fetch
            # reads, instead of recomputing on every GET
            # (BOARD-SUMMARY-READ-COST-IMPLEMENTED.md).
            #
            # The problem this exists for: `build_survey_results(board_id=…)`
            # measured 10-26s PER BOARD on adventureworks discovery boards,
            # read fresh on every By-analysis pane load, with 7 boards firing
            # in parallel against the same registry — nothing settled within
            # 60+s on a real gate check even after PR #346's progressive
            # render made the ORDER of that wait bearable.
            #
            # Written once, at run completion, by the same code path that
            # already has the run's results in hand
            # (`execute_and_record_database_analysis`,
            # `execute_and_record_analysis` — see workflows/analysis.py's
            # `_persist_board_summary`). Additive: a registry with no rows
            # here just always falls back to the pre-existing expensive read
            # path (`build_survey_results`'s own recompute), so this table
            # shipping empty is invisible until a writer populates it — no
            # migration of historical data, no behavior change until the
            # first run after this lands.
            #
            # `summary_json` is the EXACT dashboard dict `build_survey_
            # results(..., board_id=X)` would return for this one board — not
            # a redesigned shape — so the read path can hand it back verbatim
            # instead of re-deriving a smaller projection that then has to be
            # kept in sync with the full shape by hand.
            #
            # `source_run_at` is the `last_run_at` of the analysis run that
            # produced this summary (from `get_analysis_last_run`), NOT
            # `computed_at` (when this row was written) — staleness compares
            # against the former: a summary is stale when the analysis has a
            # NEWER run than the one this summary reflects, regardless of how
            # recently the row itself was written (a lazy-recompute-and-
            # persist on a stale read writes a fresh row whose `computed_at`
            # is "just now" but whose `source_run_at` is still the old run,
            # if that old run is genuinely the latest one on record).
            conn.execute("""
                CREATE TABLE IF NOT EXISTS board_summary (
                    entity_type   TEXT NOT NULL,
                    slug          TEXT NOT NULL,
                    board_id      TEXT NOT NULL,
                    summary_json  TEXT NOT NULL DEFAULT '{}',
                    source_run_at TEXT DEFAULT '',
                    computed_at   TEXT NOT NULL,
                    PRIMARY KEY (entity_type, slug, board_id)
                )
            """)
            # One-time repair for project_dependencies rows written before
            # this Phase B change: upsert_dependencies() used to compute
            # datetime.utcnow() inside its per-row list comprehension, so
            # every row in what was conceptually one ingest run got its own
            # microsecond-distinct indexed_at. That breaks
            # query_dependencies()'s new MAX(indexed_at) latest-batch filter
            # down to "1 row" for any repo with legacy data. Provably safe
            # to collapse: before this fix, upsert_dependencies() always did
            # DELETE-then-INSERT, so at any point in time every existing row
            # for one project_slug WAS genuinely one batch — not a guess.
            # Self-limiting: COUNT(DISTINCT indexed_at) == COUNT(*) is the
            # exact signature of "every row uniquely timestamped" (the bug);
            # once collapsed onto one shared timestamp that's no longer true
            # (unless the project only ever had 1 dependency — a harmless
            # no-op), so this never touches legitimate future multi-batch
            # history and is safe to run unconditionally on every startup.
            dep_groups = conn.execute(
                "SELECT project_slug, COUNT(*) as n, COUNT(DISTINCT indexed_at) as d, MAX(indexed_at) as max_ts "
                "FROM project_dependencies GROUP BY project_slug"
            ).fetchall()
            for g in dep_groups:
                if g["n"] > 1 and g["n"] == g["d"]:
                    conn.execute(
                        "UPDATE project_dependencies SET indexed_at = ? WHERE project_slug = ?",
                        (g["max_ts"], g["project_slug"]),
                    )
            # Database entities table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS databases (
                    slug TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL,
                    db_type TEXT NOT NULL,
                    host TEXT NOT NULL,
                    port INTEGER NOT NULL,
                    database_name TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    connection_ref TEXT DEFAULT '',
                    status TEXT DEFAULT 'active',
                    registered_at TEXT NOT NULL,
                    last_surveyed_at TEXT DEFAULT '',
                    egeria_asset_guid TEXT DEFAULT '',
                    error_message TEXT DEFAULT '',
                    db_user TEXT DEFAULT '',
                    db_password TEXT DEFAULT '',
                    egeria_host TEXT DEFAULT '',
                    egeria_url TEXT DEFAULT '',
                    egeria_server TEXT DEFAULT '',
                    egeria_user TEXT DEFAULT '',
                    egeria_password TEXT DEFAULT '',
                    schema_count INTEGER DEFAULT 0,
                    table_count INTEGER DEFAULT 0,
                    column_count INTEGER DEFAULT 0,
                    governance_state TEXT DEFAULT 'certified',
                    group_slug TEXT DEFAULT ''
                )
            """)
            # Migration: add credential/egeria/survey-count columns to existing databases tables
            existing_db = self._get_table_columns(conn, "databases")
            for col, defval in [
                ("db_user", "''"),
                ("db_password", "''"),
                ("egeria_host", "''"),
                ("egeria_url", "''"),
                ("egeria_server", "''"),
                ("egeria_user", "''"),
                ("egeria_password", "''"),
                ("server_slug", "''"),
                ("schema_count", "0"),
                ("table_count", "0"),
                ("column_count", "0"),
                ("governance_state", "'certified'"),
                ("group_slug", "''"),
            ]:
                if col not in existing_db:
                    deftype = "INTEGER" if defval == "0" else "TEXT"
                    conn.execute(f"ALTER TABLE databases ADD COLUMN {col} {deftype} DEFAULT {defval}")
            self._add_credential_changed_at_column(conn)
            # Database servers table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS db_servers (
                    slug TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL,
                    db_type TEXT NOT NULL DEFAULT 'postgresql',
                    host TEXT NOT NULL,
                    port INTEGER NOT NULL DEFAULT 5432,
                    description TEXT DEFAULT '',
                    db_user TEXT DEFAULT '',
                    db_password TEXT DEFAULT '',
                    egeria_host TEXT DEFAULT '',
                    egeria_url TEXT DEFAULT '',
                    egeria_server TEXT DEFAULT '',
                    egeria_user TEXT DEFAULT '',
                    egeria_password TEXT DEFAULT '',
                    status TEXT DEFAULT 'active',
                    registered_at TEXT NOT NULL,
                    error_message TEXT DEFAULT '',
                    group_slug TEXT DEFAULT ''
                )
            """)
            # Migration: add group_slug to db_servers
            existing_srv = self._get_table_columns(conn, "db_servers")
            if "group_slug" not in existing_srv:
                conn.execute("ALTER TABLE db_servers ADD COLUMN group_slug TEXT DEFAULT ''")
            self._add_server_last_run_columns(conn)
            # Database survey results table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS database_surveys (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    database_slug TEXT NOT NULL,
                    surveyed_at TEXT NOT NULL,
                    egeria_report_guid TEXT DEFAULT '',
                    schema_count INTEGER DEFAULT 0,
                    table_count INTEGER DEFAULT 0,
                    column_count INTEGER DEFAULT 0,
                    survey_data TEXT DEFAULT '{}',
                    source TEXT DEFAULT 'local',
                    surveyed_as TEXT DEFAULT '',
                    FOREIGN KEY (database_slug) REFERENCES databases(slug)
                )
            """)
            # Migration: add source column to existing database_surveys tables
            existing_ds = self._get_table_columns(conn, "database_surveys")
            if "source" not in existing_ds:
                conn.execute("ALTER TABLE database_surveys ADD COLUMN source TEXT DEFAULT 'local'")
            # Migration: add surveyed_as (design REPLY-DATABASE-CREDENTIAL-
            # CAPABILITY-VISIBILITY.md §4 — "the credential identity is
            # recorded on every survey row"; `source` already distinguishes
            # WHO ran it (egeria/resource-explorer/local), this is WHICH
            # CREDENTIAL it ran as).
            if "surveyed_as" not in existing_ds:
                conn.execute("ALTER TABLE database_surveys ADD COLUMN surveyed_as TEXT DEFAULT ''")
            # Migration: soft-invalid marker (false-zero publish hotfix,
            # 2026-09-30). Follows project_analysis_findings.superseded_at:
            # a row that is not a real measurement is MARKED, never deleted,
            # and every reader excludes it. `published_at` is where a publish
            # records its outcome ON the measured row it published, instead of
            # writing a new survey row (a publish measures nothing).
            for _col, _ddl in (
                ("invalid_at", "TEXT DEFAULT NULL"),
                ("invalid_reason", "TEXT DEFAULT ''"),
                ("published_at", "TEXT DEFAULT NULL"),
            ):
                if _col not in existing_ds:
                    conn.execute(f"ALTER TABLE database_surveys ADD COLUMN {_col} {_ddl}")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_database_surveys_slug "
                "ON database_surveys(database_slug)"
            )
            # File system entities table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS file_systems (
                    slug TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL,
                    local_mount_point TEXT NOT NULL,
                    canonical_mount_point TEXT DEFAULT '',
                    description TEXT DEFAULT '',
                    status TEXT DEFAULT 'active',
                    registered_at TEXT NOT NULL,
                    last_surveyed_at TEXT DEFAULT '',
                    egeria_asset_guid TEXT DEFAULT '',
                    error_message TEXT DEFAULT '',
                    egeria_url TEXT DEFAULT '',
                    egeria_server TEXT DEFAULT '',
                    egeria_user TEXT DEFAULT '',
                    egeria_password TEXT DEFAULT '',
                    file_count INTEGER DEFAULT NULL,
                    data_file_count INTEGER DEFAULT NULL,
                    governance_state TEXT DEFAULT 'certified',
                    group_slug TEXT DEFAULT ''
                )
            """)
            # Migration: add new columns to existing file_systems tables
            existing_fs = self._get_table_columns(conn, "file_systems")
            for col, defval in [
                ("egeria_url", "''"),
                ("egeria_server", "''"),
                ("egeria_user", "''"),
                ("egeria_password", "''"),
                ("file_count", "0"),
                ("data_file_count", "0"),
                ("governance_state", "'certified'"),
                ("group_slug", "''"),
            ]:
                if col not in existing_fs:
                    deftype = "INTEGER" if defval == "0" else "TEXT"
                    conn.execute(f"ALTER TABLE file_systems ADD COLUMN {col} {deftype} DEFAULT {defval}")

            # Remote reach columns (S3 slice): their own block, additive and idempotent.
            self._apply_filesystem_remote_reach_columns(conn)
            # Reach provenance and the lab flag: the same additive, idempotent shape.
            self._apply_filesystem_reach_provenance_columns(conn)
            # Mount source (detected): the same additive, idempotent shape.
            self._apply_filesystem_mount_source_columns(conn)

            # File system survey results table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS filesystem_surveys (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    filesystem_slug TEXT NOT NULL,
                    surveyed_at TEXT NOT NULL,
                    egeria_report_guid TEXT DEFAULT '',
                    file_count INTEGER DEFAULT 0,
                    data_file_count INTEGER DEFAULT 0,
                    total_size_bytes BIGINT DEFAULT 0,
                    survey_data TEXT DEFAULT '{}',
                    source TEXT DEFAULT 'local',
                    FOREIGN KEY (filesystem_slug) REFERENCES file_systems(slug)
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_filesystem_surveys_slug "
                "ON filesystem_surveys(filesystem_slug)"
            )

            # ── Structured DB/FS detail tables ──────────────────────────────
            #
            # multi-resource-questions-design.md §5.7 (database) and §6 (file
            # system). Until these existed, every per-object question ("which
            # tables have no primary key?"), every diff and every change
            # detector had to re-parse the `survey_data` JSON blob — which
            # `web/routes/databases.py`'s get_database_diff did literally.
            # The blob stays as the raw record; these are the queryable form.
            #
            # Every row is keyed by (slug, surveyed_at, source) per the design
            # doc's rule D: RE keeps a local copy of every result whoever ran
            # the survey, so a native Egeria run and an RE-local run of the
            # same day must not overwrite each other. `source` is 'local' for
            # RE's own surveyors (matching database_surveys.source's existing
            # default) and 'egeria' for rows materialised back out of a native
            # survey report by surveyors/result_materializer.py.
            #
            # `state` on every row, and the per-type coverage tables
            # below, exist because absence is a result. The Java connector
            # docs are explicit that MISSING schemas/tables/columns in a
            # native Postgres survey mean the survey userId lacks permission,
            # not that there are none; an empty pg_stats means ANALYZE never
            # ran, not that the column has no values. Those must never render
            # as "measured, and there was nothing" — see STATE_* below.
            for _ddl in _DB_FS_DETAIL_TABLE_DDL:
                conn.execute(_ddl)
            for _idx in _DB_FS_DETAIL_TABLE_INDEXES:
                conn.execute(_idx)
            # Migrations: these tables were added together, so a checkout that
            # already has them from an earlier point in this branch's life
            # gets any later-added column here rather than silently missing
            # it. Same (col, defn) shape as the projects/file_systems blocks.
            for _table, _cols in _DB_FS_DETAIL_TABLE_MIGRATIONS:
                _existing = self._get_table_columns(conn, _table)
                for _col, _defn in _cols:
                    if _col not in _existing:
                        conn.execute(f"ALTER TABLE {_table} ADD COLUMN {_col} {_defn}")
            self._widen_int4_size_columns(conn)

            conn.execute("""
                CREATE TABLE IF NOT EXISTS activity_log (
                    id               TEXT PRIMARY KEY,
                    ts               TEXT NOT NULL,
                    operation        TEXT NOT NULL,
                    intent           TEXT NOT NULL,
                    entity_type      TEXT NOT NULL,
                    entity_slug      TEXT NOT NULL,
                    entity_name      TEXT DEFAULT '',
                    entity_location  TEXT DEFAULT '',
                    status           TEXT NOT NULL DEFAULT 'ok',
                    summary          TEXT DEFAULT '',
                    detail           TEXT DEFAULT '',
                    items_json       TEXT DEFAULT '[]',
                    annotations_json TEXT DEFAULT '[]'
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_activity_log_ts "
                "ON activity_log(ts DESC)"
            )
            # publish_run_id: the outbox run_id (the annotation qualified_name
            # prefix — see egeria_publisher.py's _create_annotations) a
            # background/deferred run's activity row was tagged with when it
            # reported `published: "queued"`. Lets
            # complete_publish_run_if_done() find, by exact match, the one
            # activity row to flip to `published: True` once every outbox row
            # of that run (and its `::links` companion) has landed — without
            # this, that lookup would have to scan every row's `detail` JSON.
            # Empty for every row that never went through the deferred path.
            existing_activity = self._get_table_columns(conn, "activity_log")
            if "publish_run_id" not in existing_activity:
                conn.execute("ALTER TABLE activity_log ADD COLUMN publish_run_id TEXT DEFAULT ''")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_activity_log_publish_run_id "
                "ON activity_log(publish_run_id)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_activity_log_entity "
                "ON activity_log(entity_slug, entity_type)"
            )
            conn.execute("""
                CREATE TABLE IF NOT EXISTS resource_context (
                    entity_type  TEXT NOT NULL,
                    entity_slug  TEXT NOT NULL,
                    ts           TEXT NOT NULL,
                    context_json TEXT NOT NULL DEFAULT '{}',
                    PRIMARY KEY (entity_type, entity_slug)
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS resource_tags (
                    entity_type  TEXT NOT NULL,
                    entity_slug  TEXT NOT NULL,
                    tag          TEXT NOT NULL,
                    created_at   TEXT NOT NULL,
                    PRIMARY KEY (entity_type, entity_slug, tag)
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_resource_tags_tag ON resource_tags(tag)"
            )
            self._add_author_column(conn, "resource_tags")
            # ── Catalogue scope (Curate for a database: what gets catalogued) ──
            #
            # A declared, signed, dated choice stored in RE, not in Egeria.
            # Slice A of CURATE-CATALOGUE-SCOPE: nothing here is ever sent to
            # Egeria. Two APPEND-ONLY tables, additive and idempotent (CREATE
            # TABLE IF NOT EXISTS), no foreign keys, no colons in this text
            # because the Postgres translator rewrites colon-name tokens.
            #
            # catalogue_scope_events: one row per change. The current state of
            # a node is its newest row (highest id); a cleared choice is a row
            # with choice = '' so who cleared it and when is kept. node_kind is
            # schema, table or depth (a depth change carries the depth id in
            # choice). source is person, or the id of the proposal rule that
            # was confirmed; proposal_rule/proposal_choice/reason/measured_at/
            # measured_json keep the proposal and the measurement under it, so
            # an overridden proposal can still be shown struck through and a
            # survey that now disagrees can be detected.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS catalogue_scope_events (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    database_slug   TEXT NOT NULL,
                    node_kind       TEXT NOT NULL,
                    schema_name     TEXT NOT NULL DEFAULT '',
                    table_name      TEXT NOT NULL DEFAULT '',
                    choice          TEXT NOT NULL DEFAULT '',
                    action          TEXT NOT NULL DEFAULT 'set',
                    source          TEXT NOT NULL DEFAULT 'person',
                    proposal_rule   TEXT NOT NULL DEFAULT '',
                    proposal_choice TEXT NOT NULL DEFAULT '',
                    reason          TEXT NOT NULL DEFAULT '',
                    measured_at     TEXT NOT NULL DEFAULT '',
                    measured_json   TEXT NOT NULL DEFAULT '{}',
                    author          TEXT NOT NULL,
                    changed_at      TEXT NOT NULL
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_catalogue_scope_events_node "
                "ON catalogue_scope_events(database_slug, node_kind, schema_name, table_name, id)"
            )
            # catalogue_scope_baselines: the set of schema and table node keys
            # the latest survey knew when the scope was first declared and on
            # each re-declaration. The newest row is the baseline "new since
            # your scope was declared" is measured against.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS catalogue_scope_baselines (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    database_slug   TEXT NOT NULL,
                    kind            TEXT NOT NULL DEFAULT 'first',
                    baseline_json   TEXT NOT NULL DEFAULT '{}',
                    survey_at       TEXT NOT NULL DEFAULT '',
                    declared_by     TEXT NOT NULL,
                    declared_at     TEXT NOT NULL
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_catalogue_scope_baselines_slug "
                "ON catalogue_scope_baselines(database_slug, id)"
            )
            # catalogue_commit_proofs: what a catalogue commit READ BACK from
            # Egeria, one row per observation, append-only. Slice B of the
            # catalogue-scope work. Every state word the scope tree shows after
            # a commit (catalogued, attached and waiting, failed, removed,
            # archived) derives from these rows plus the outbox rows, never
            # from the branch the code took. Additive, no foreign keys, and no
            # colons in this text because the Postgres translator rewrites
            # colon-name tokens. proof names the observation; element_guid and
            # target_guid are what was read back; read_at is when Egeria was
            # read, not when the commit was pressed.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS catalogue_commit_proofs (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    database_slug   TEXT NOT NULL,
                    curation_id     TEXT NOT NULL DEFAULT '',
                    node_kind       TEXT NOT NULL DEFAULT 'schema',
                    schema_name     TEXT NOT NULL DEFAULT '',
                    table_name      TEXT NOT NULL DEFAULT '',
                    proof           TEXT NOT NULL,
                    element_guid    TEXT NOT NULL DEFAULT '',
                    target_guid     TEXT NOT NULL DEFAULT '',
                    qualified_name  TEXT NOT NULL DEFAULT '',
                    outbox_id       INTEGER DEFAULT NULL,
                    detail_json     TEXT NOT NULL DEFAULT '{}',
                    recorded_by     TEXT NOT NULL DEFAULT '',
                    read_at         TEXT NOT NULL
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_catalogue_commit_proofs_node "
                "ON catalogue_commit_proofs(database_slug, node_kind, schema_name, table_name, id)"
            )
            # group_changes: who put a resource in which group, and when. Append-only history of what
            # HAPPENED (Curate's "saved · who · when" for the group line), additive, no foreign keys; the
            # resource's current group stays where it was (the group_slug column on its own table).
            conn.execute("""
                CREATE TABLE IF NOT EXISTS group_changes (
                    id           INTEGER PRIMARY KEY AUTOINCREMENT,
                    entity_type  TEXT NOT NULL,
                    entity_slug  TEXT NOT NULL,
                    group_slug   TEXT NOT NULL DEFAULT '',
                    author       TEXT NOT NULL,
                    changed_at   TEXT NOT NULL
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_group_changes_entity "
                "ON group_changes(entity_type, entity_slug, id)"
            )
            # resource_scope_events: ONE additive, idempotent block (see RESOURCE_SCOPE_EVENTS_DDL below).
            for _ddl in RESOURCE_SCOPE_EVENTS_DDL:
                conn.execute(_ddl)
            # filesystem_walk_files: ONE additive, idempotent block (see FILESYSTEM_WALK_FILES_DDL; proposed, owner's word).
            for _ddl in FILESYSTEM_WALK_FILES_DDL:
                conn.execute(_ddl)
            # filesystem_file_columns: ONE additive, idempotent statement (see FILESYSTEM_FILE_COLUMNS_DDL; owner's go 2026-10-23).
            for _ddl in FILESYSTEM_FILE_COLUMNS_DDL:
                conn.execute(_ddl)
            # repo_branch_runs: ONE additive, idempotent block (see REPO_BRANCH_RUNS_DDL; TR-132 C1).
            for _ddl in REPO_BRANCH_RUNS_DDL:
                conn.execute(_ddl)
            # step_annotations: ONE additive, idempotent block (see STEP_ANNOTATIONS_DDL).
            for _ddl in STEP_ANNOTATIONS_DDL:
                conn.execute(_ddl)
            # analysis_table_rows: ONE additive, idempotent block (see ANALYSIS_TABLE_ROWS_DDL; B1, owner's go 2026-11-02).
            for _ddl in ANALYSIS_TABLE_ROWS_DDL:
                conn.execute(_ddl)
            # layout_findings_runs: ONE additive, idempotent block (see LAYOUT_FINDINGS_RUNS_DDL; RE layout L3).
            for _ddl in LAYOUT_FINDINGS_RUNS_DDL:
                conn.execute(_ddl)
            # layout_comparisons: ONE additive, idempotent block (see LAYOUT_COMPARISONS_DDL; RE layout L5).
            for _ddl in LAYOUT_COMPARISONS_DDL:
                conn.execute(_ddl)
            # api_reference_*: ONE additive, idempotent block (see API_REFERENCE_DDL).
            for _ddl in API_REFERENCE_DDL:
                conn.execute(_ddl)
            # project_contributors: ONE additive, idempotent block (see PROJECT_CONTRIBUTORS_DDL; owner's go 2026-10-23).
            for _ddl in PROJECT_CONTRIBUTORS_DDL:
                conn.execute(_ddl)
            # egeria_resets: ONE additive, idempotent statement (see EGERIA_RESETS_DDL; owner's word 2026-10-23).
            for _ddl in EGERIA_RESETS_DDL:
                conn.execute(_ddl)
            # ── doc_sources — declared documentation sources (Enrichment) ──
            #
            # `BRIEF-DATABASE-DOCUMENTATION-SOURCES.md`, slice 1 ("Declare
            # and probe"). One row per URL a person points RE at for a
            # database (or filesystem) — a wiki page, a data dictionary, a
            # runbook — plus the last read-only reachability probe against
            # it. Keyed the same way `resource_tags`/`egeria_linkage_status`
            # are (`entity_type`/`entity_slug`, no FK) because it spans two
            # parent tables (`databases`, `filesystems`) and neither a
            # cross-table FK nor two near-identical tables was worth it for
            # what is, at this slice, five declared fields and four probe
            # fields.
            #
            # `id` is a short random token (see `add_doc_source`), not an
            # AUTOINCREMENT int — it is used in URL paths
            # (`DELETE /api/doc-sources/{entity_type}/{slug}/{source_id}`)
            # and as the tag on the pgvector rows Slice 2 will write, so it
            # needs to be stable and opaque rather than reused across
            # entities the way a small int would invite.
            #
            # Ingestion fields (`ingested_pages`/`ingested_bytes`/
            # `ingested_at`) are declared now, ahead of Slice 2, so that
            # slice is an ADD-only migration rather than a second pass over
            # this table — same reasoning as `step_runs`' `flow_run_id`
            # above. Nothing in Slice 1 writes them.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS doc_sources (
                    id                    TEXT PRIMARY KEY,
                    entity_type           TEXT NOT NULL,
                    entity_slug           TEXT NOT NULL,
                    url                   TEXT NOT NULL,
                    label                 TEXT NOT NULL DEFAULT '',
                    source_type           TEXT NOT NULL DEFAULT 'other',
                    added_at              TEXT NOT NULL,
                    added_by              TEXT DEFAULT '',
                    probe_state           TEXT DEFAULT '',
                    probe_status_code     INTEGER DEFAULT NULL,
                    probe_ms              INTEGER DEFAULT NULL,
                    probe_title           TEXT DEFAULT '',
                    probe_byte_count      BIGINT DEFAULT NULL,
                    probe_error           TEXT DEFAULT '',
                    probed_at             TEXT DEFAULT '',
                    egeria_external_ref_guid TEXT DEFAULT '',
                    egeria_link_relationship_guid TEXT DEFAULT '',
                    origin                TEXT NOT NULL DEFAULT 'local',
                    ingested_pages        INTEGER DEFAULT NULL,
                    ingested_bytes        BIGINT DEFAULT NULL,
                    ingested_at           TEXT DEFAULT ''
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_doc_sources_entity "
                "ON doc_sources(entity_type, entity_slug)"
            )
            conn.execute("""
                CREATE TABLE IF NOT EXISTS resource_feedback (
                    id           TEXT PRIMARY KEY,
                    entity_type  TEXT NOT NULL,
                    entity_slug  TEXT NOT NULL,
                    rating       INTEGER DEFAULT NULL,
                    category     TEXT DEFAULT '',
                    message      TEXT NOT NULL DEFAULT '',
                    created_at   TEXT NOT NULL
                )
            """)
            # See conversation_history.compile_id above for what NULL means.
            if "compile_id" not in self._get_table_columns(conn, "resource_feedback"):
                conn.execute(
                    "ALTER TABLE resource_feedback ADD COLUMN compile_id TEXT DEFAULT NULL"
                )
            self._add_author_column(conn, "resource_feedback")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_resource_feedback_entity "
                "ON resource_feedback(entity_type, entity_slug)"
            )
            conn.execute("""
                CREATE TABLE IF NOT EXISTS resource_curator_notes (
                    id           TEXT PRIMARY KEY,
                    entity_type  TEXT NOT NULL,
                    entity_slug  TEXT NOT NULL,
                    note         TEXT NOT NULL,
                    created_at   TEXT NOT NULL
                )
            """)
            self._add_author_column(conn, "resource_curator_notes")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_resource_curator_notes_entity "
                "ON resource_curator_notes(entity_type, entity_slug)"
            )
            # resource_curation: the record of each Catalogue press and each
            # report (curate_plan.Curations). Moved here from curate_plan's
            # per-call _ensure_schema, which ran this DDL on every GET (and
            # failed under a read-only session). Column order is the order
            # the real registry already has (the original 11, then the seven
            # later ADDs), so applying this there is a no-op. `kind`/`name`/
            # `report` (REPORT-RECORD-AND-TWO-CALLS C1), `uses`/`corrects`/
            # `corrected_by` (REPORT-ACTS) and `layer2_offer` (2026-09-15)
            # were added after the table shipped; the guarded ALTERs below
            # carry a registry that still has the original shape.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS resource_curation (
                    id            TEXT PRIMARY KEY,
                    entity_type   TEXT NOT NULL,
                    entity_slug   TEXT NOT NULL,
                    author        TEXT NOT NULL,
                    requested_at  TEXT NOT NULL,
                    selection     TEXT NOT NULL DEFAULT '{}',
                    manifest      TEXT NOT NULL DEFAULT '{}',
                    state         TEXT NOT NULL DEFAULT 'queued',
                    steps         TEXT NOT NULL DEFAULT '[]',
                    finished_at   TEXT NOT NULL DEFAULT '',
                    activity_id   TEXT NOT NULL DEFAULT '',
                    kind          TEXT NOT NULL DEFAULT 'catalogue',
                    name          TEXT NOT NULL DEFAULT '',
                    report        TEXT NOT NULL DEFAULT '{}',
                    uses          TEXT NOT NULL DEFAULT '[]',
                    corrects      TEXT NOT NULL DEFAULT '',
                    corrected_by  TEXT NOT NULL DEFAULT '{}',
                    layer2_offer  TEXT NOT NULL DEFAULT '{}'
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_resource_curation_entity "
                "ON resource_curation(entity_type, entity_slug, requested_at)"
            )
            existing_curation = self._get_table_columns(conn, "resource_curation")
            for col, defn in [
                ("kind", "TEXT NOT NULL DEFAULT 'catalogue'"),
                ("name", "TEXT NOT NULL DEFAULT ''"),
                ("report", "TEXT NOT NULL DEFAULT '{}'"),
                ("uses", "TEXT NOT NULL DEFAULT '[]'"),
                ("corrects", "TEXT NOT NULL DEFAULT ''"),
                ("corrected_by", "TEXT NOT NULL DEFAULT '{}'"),
                ("layer2_offer", "TEXT NOT NULL DEFAULT '{}'"),
            ]:
                if col not in existing_curation:
                    conn.execute(f"ALTER TABLE resource_curation ADD COLUMN {col} {defn}")
            # resource_journal: the append-only curator journal (journal.Journal).
            # Moved here from journal.py's per-call _ensure_schema, which ran
            # this DDL on every read and write. Shape is the real registry's
            # (7 columns; compile_id, note and turn_json are added below), so applying it there is a no-op.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS resource_journal (
                    id            TEXT PRIMARY KEY,
                    entity_type   TEXT NOT NULL,
                    entity_slug   TEXT NOT NULL,
                    author        TEXT NOT NULL,
                    written_at    TEXT NOT NULL,
                    body          TEXT NOT NULL,
                    suggested_to  TEXT NOT NULL DEFAULT '[]'
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_resource_journal_entity "
                "ON resource_journal(entity_type, entity_slug, written_at)"
            )
            # The chat turn's compile an entry was written from (context_compiles.compile_id); NULL when the entry
            # was not made from a chat turn or the turn recorded no compile.
            journal_cols = self._get_table_columns(conn, "resource_journal")
            if "compile_id" not in journal_cols:
                conn.execute("ALTER TABLE resource_journal ADD COLUMN compile_id TEXT")
            # An entry made from a chat turn (owner 2026-10-22, "add the column"): `note` is the person's optional
            # free text, kept apart from the derived `body`; `turn_json` is the derived turn (question, evidence ids,
            # as-of, confidence, scope, compile id, dedupe key). Same pattern as `_add_author_column`: nullable TEXT,
            # NULL (never '') for an entry that has neither, the column list read first so a second start is a no-op,
            # the same SQL on SQLite and Postgres (metadata-only on Postgres).
            for col in ("note", "turn_json"):
                if col not in journal_cols:
                    conn.execute(f"ALTER TABLE resource_journal ADD COLUMN {col} TEXT DEFAULT NULL")
            # Work lists (work_lists.WorkLists). Moved here from work_lists.py's
            # per-method _ensure_schema, which ran this DDL on every read and
            # write. Shapes are the real registry's (no later ADDs), so applying
            # this there is a no-op.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS work_lists (
                    slug            TEXT PRIMARY KEY,
                    display_name    TEXT NOT NULL,
                    description     TEXT NOT NULL DEFAULT '',
                    entity_type     TEXT NOT NULL DEFAULT 'repo',
                    investigation   TEXT NOT NULL DEFAULT '',
                    created_by      TEXT NOT NULL DEFAULT '',
                    created_at      TEXT NOT NULL,
                    derived_from    TEXT NOT NULL DEFAULT '',
                    egeria_guid     TEXT NOT NULL DEFAULT '',
                    published_at    TEXT NOT NULL DEFAULT ''
                )
            """)
            # `entity_type` is the MEMBER's kind (DESIGN-WORK-LISTS-WINNOWING-AND-MIXED-KINDS §5: one column set
            # per view, not one kind per list). Last in the column list so a fresh table and a migrated one have
            # the same shape on Postgres, where ADD COLUMN appends; part of the key, since a repository and a
            # database may share a slug. `_migrate_work_list_members_to_member_kind` brings an older table here.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS work_list_members (
                    work_list_slug  TEXT NOT NULL,
                    entity_slug     TEXT NOT NULL,
                    rationale       TEXT NOT NULL DEFAULT '',
                    confidence      INTEGER,
                    added_at        TEXT NOT NULL,
                    entity_type     TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY (work_list_slug, entity_type, entity_slug)
                )
            """)
            self._migrate_work_list_members_to_member_kind(conn)
            # W38: a person's own view preference for a work list (hidden from their sidebar). Same shape as
            # `resource_working_set`: per person, reversible, writes nothing to Egeria and nothing for anyone else.
            # `''` is the signed-out bucket. Additive and self-contained.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS work_list_view (
                    work_list_slug  TEXT NOT NULL,
                    user_id         TEXT NOT NULL DEFAULT '',
                    hidden          INTEGER NOT NULL DEFAULT 0,
                    updated_at      TEXT NOT NULL,
                    PRIMARY KEY (work_list_slug, user_id)
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS work_list_runs (
                    set_id          TEXT NOT NULL,
                    run_id          TEXT NOT NULL,
                    work_list_slug  TEXT NOT NULL DEFAULT '',
                    entity_slug     TEXT NOT NULL,
                    analysis_id     TEXT NOT NULL,
                    enqueued_at     TEXT NOT NULL,
                    PRIMARY KEY (set_id, run_id)
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_work_list_runs_set "
                "ON work_list_runs(set_id)"
            )
            # A shortlist's saved filter (DESIGN-WORK-LISTS-WINNOWING-AND-MIXED-KINDS §2): `filter_json` is the
            # checked expression with its three buckets (`winnowing.check_filter`), `filter_as_of` when the cut was
            # made. NULL for a list that was not cut by a filter (every list before this, and a hand-picked
            # promote). Nullable TEXT, the column list read first so a second start is a no-op, the same SQL on
            # SQLite and Postgres (metadata-only on Postgres).
            work_list_cols = self._get_table_columns(conn, "work_lists")
            for col in ("filter_json", "filter_as_of"):
                if col not in work_list_cols:
                    conn.execute(f"ALTER TABLE work_lists ADD COLUMN {col} TEXT")
            # Per-resource sampling settings (design §5.8's "per resource" scope), one row per resource.
            # Its own table rather than a column on `databases`, so a file system can carry one too and
            # DatabaseEntity is untouched. Read by sampling.scoped_settings; never a measurement.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS resource_sampling_settings (
                    entity_type    TEXT NOT NULL,
                    slug           TEXT NOT NULL,
                    settings_json  TEXT NOT NULL,
                    updated_at     TEXT NOT NULL,
                    updated_by     TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY (entity_type, slug)
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS architecture_component_verdicts (
                    id             TEXT PRIMARY KEY,
                    entity_type    TEXT NOT NULL,
                    entity_slug    TEXT NOT NULL,
                    scope_locator  TEXT NOT NULL,
                    verdict        TEXT NOT NULL,   -- 'accepted' | 'rejected' | 'retyped'
                    retyped_to     TEXT NOT NULL DEFAULT '',
                    note           TEXT NOT NULL DEFAULT '',
                    -- Who recorded this verdict (2026-09-04, plan §4). Read by
                    -- workflows/curate.owner_of as the local mirror of the
                    -- element's Egeria `Ownership`, so an authorization
                    -- decision can still be made when Egeria is unreachable
                    -- and for a proposal that has not been materialized yet.
                    -- '' is the shared/legacy bucket: every verdict recorded
                    -- before this column existed, curatable by any signed-in
                    -- user (see may_curate).
                    decided_by     TEXT NOT NULL DEFAULT '',
                    created_at     TEXT NOT NULL
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_architecture_component_verdicts_scope "
                "ON architecture_component_verdicts(entity_type, entity_slug, scope_locator)"
            )
            # A person's verdict on a proposed quality check (DESIGN-VALUE-
            # PROFILE-AND-QUALITY-CHECKS.md §5), the same shape as
            # architecture_component_verdicts: append-only, the latest row per
            # check_key wins, `decided_by` is attribution. `params_json` is the
            # parameters AS ACCEPTED (a person may edit a threshold first);
            # run_quality_checks reads them. Not a structured detail table (no
            # surveyed_at/source), so it lives here rather than in
            # _DB_FS_DETAIL_TABLE_DDL, and remove_database deletes it by name.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS database_quality_verdicts (
                    id            INTEGER PRIMARY KEY AUTOINCREMENT,
                    database_slug TEXT NOT NULL,
                    check_key     TEXT NOT NULL,
                    verdict       TEXT NOT NULL,   -- 'accepted' | 'rejected' | 'retired'
                    params_json   TEXT NOT NULL,
                    proposal_id   INTEGER,
                    note          TEXT DEFAULT '',
                    decided_by    TEXT NOT NULL,
                    created_at    TEXT NOT NULL
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_database_quality_verdicts_key "
                "ON database_quality_verdicts(database_slug, check_key)"
            )
            # database_quality_rule_proofs (Quality Q5, DESIGN-QUALITY-Q5-DATA-QUALITY-RULE.md §6.3): what Publish
            # READ BACK of each accepted check's DataQualityRule. Append-only; the latest row per check_key is the
            # rule's state. `read_at` is when Egeria was read, never when Publish was pressed. `re_proof_hash` is
            # sha256 of the properties RE sent (egeria_rules.proof_hash): "unchanged" is decided from this row, not a
            # re-read. `detail_json.sent` holds the compared fields RE last wrote, so a rule edited in Egeria is told
            # from one RE changed. No foreign keys; remove_database deletes it by name.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS database_quality_rule_proofs (
                    id             INTEGER PRIMARY KEY AUTOINCREMENT,
                    database_slug  TEXT NOT NULL,
                    check_key      TEXT NOT NULL,
                    rule_guid      TEXT NOT NULL DEFAULT '',
                    qualified_name TEXT NOT NULL DEFAULT '',
                    governed_guid  TEXT NOT NULL DEFAULT '',
                    governed_kind  TEXT NOT NULL DEFAULT '',
                    outcome        TEXT NOT NULL,
                    re_proof_hash  TEXT NOT NULL DEFAULT '',
                    detail_json    TEXT NOT NULL DEFAULT '{}',
                    recorded_by    TEXT NOT NULL DEFAULT '',
                    read_at        TEXT NOT NULL DEFAULT '',
                    created_at     TEXT NOT NULL
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_database_quality_rule_proofs_key "
                "ON database_quality_rule_proofs(database_slug, check_key, id)"
            )
            conn.execute("""
                CREATE TABLE IF NOT EXISTS architecture_materialized_components (
                    id             TEXT PRIMARY KEY,
                    entity_type    TEXT NOT NULL,
                    entity_slug    TEXT NOT NULL,
                    scope_locator  TEXT NOT NULL,
                    qualified_name TEXT NOT NULL,
                    guid           TEXT NOT NULL,
                    materialized_at TEXT NOT NULL
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_architecture_materialized_components_scope "
                "ON architecture_materialized_components(entity_type, entity_slug, scope_locator)"
            )
            # Migration: verdict_target — distinguishes a single-component
            # verdict row ('component', the only shape this table held until
            # now) from a blueprint verdict row ('blueprint'), added for
            # docs/blueprint-materialization-plan.md's Decision 3: a
            # blueprint verdict reuses this same table rather than a parallel
            # one, since get_component_verdicts/list_component_verdict_history/
            # the append-only-history convention/_ENTITY_SLUG_TABLES rename
            # wiring are all already correct for this shape too. For a
            # blueprint row, scope_locator is repurposed to hold
            # f"{perspective}::{cluster_name}" — a candidate_blueprint finding
            # has no scope_locator of its own (clustering.py's findings all
            # share scope_locator="", distinguished by label), so this reuses
            # the column rather than adding a second identity to keep in sync.
            # Same ALTER TABLE ... ADD COLUMN pattern as the last_run_status/
            # target_kind migrations on resource_schedules above.
            existing_verdicts = self._get_table_columns(conn, "architecture_component_verdicts")
            if "verdict_target" not in existing_verdicts:
                conn.execute(
                    "ALTER TABLE architecture_component_verdicts ADD COLUMN "
                    "verdict_target TEXT NOT NULL DEFAULT 'component'"
                )
            if "decided_by" not in existing_verdicts:
                conn.execute(
                    "ALTER TABLE architecture_component_verdicts ADD COLUMN "
                    "decided_by TEXT NOT NULL DEFAULT ''"
                )
            # New table: architecture_materialized_blueprints — parallel in
            # shape to architecture_materialized_components (Decision 4), but
            # keyed by (entity_type, entity_slug, perspective, cluster_name)
            # rather than scope_locator, since a blueprint has no scope_locator
            # of its own (same reason the verdict row above repurposes that
            # column instead of reusing it directly here).
            conn.execute("""
                CREATE TABLE IF NOT EXISTS architecture_materialized_blueprints (
                    id              TEXT PRIMARY KEY,
                    entity_type     TEXT NOT NULL,
                    entity_slug     TEXT NOT NULL,
                    perspective     TEXT NOT NULL,
                    cluster_name    TEXT NOT NULL,
                    qualified_name  TEXT NOT NULL,
                    guid            TEXT NOT NULL,
                    materialized_at TEXT NOT NULL
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_architecture_materialized_blueprints_scope "
                "ON architecture_materialized_blueprints(entity_type, entity_slug, perspective, cluster_name)"
            )
            # New table: architecture_materialized_ports — same parallel shape
            # again, this time for PortMaterializer's temporary SolutionPort
            # workaround (Backlog.md item 8 / egeria-python ISSUE-85:
            # SolutionArchitect has no create_solution_port, confirmed live
            # against the actual OpenAPI spec — no create endpoint anywhere).
            # Keyed by (entity_type, entity_slug, scope_locator, port_name)
            # rather than scope_locator alone, since one component can
            # legitimately have more than one port (e.g. an HTTP port and a
            # metrics port on the same deployed service).
            conn.execute("""
                CREATE TABLE IF NOT EXISTS architecture_materialized_ports (
                    id              TEXT PRIMARY KEY,
                    entity_type     TEXT NOT NULL,
                    entity_slug     TEXT NOT NULL,
                    scope_locator   TEXT NOT NULL,
                    port_name       TEXT NOT NULL,
                    qualified_name  TEXT NOT NULL,
                    guid            TEXT NOT NULL,
                    materialized_at TEXT NOT NULL
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_architecture_materialized_ports_scope "
                "ON architecture_materialized_ports(entity_type, entity_slug, scope_locator, port_name)"
            )
            conn.execute("""
                CREATE TABLE IF NOT EXISTS resource_schedules (
                    entity_type  TEXT NOT NULL,
                    entity_slug  TEXT NOT NULL,
                    analysis_id  TEXT NOT NULL,
                    schedule     TEXT NOT NULL DEFAULT 'manual',
                    enabled      INTEGER NOT NULL DEFAULT 1,
                    last_run     TEXT DEFAULT '',
                    next_run     TEXT DEFAULT '',
                    PRIMARY KEY (entity_type, entity_slug, analysis_id)
                )
            """)
            # Migration: last_run_status/last_run_activity_id — added so the
            # Admin Schedules overview can show success/error at a glance
            # without scanning activity_log. Populated by
            # update_schedule_after_run(), written by scheduler.py's
            # _run_due(), which now also writes a real ActivityEntry for
            # every scheduled run (previously only logged to Python's own
            # logger — a real gap, not by design; see scheduler.py).
            existing_sched = self._get_table_columns(conn, "resource_schedules")
            if "last_run_status" not in existing_sched:
                conn.execute("ALTER TABLE resource_schedules ADD COLUMN last_run_status TEXT DEFAULT ''")
            if "last_run_activity_id" not in existing_sched:
                conn.execute("ALTER TABLE resource_schedules ADD COLUMN last_run_activity_id TEXT DEFAULT ''")
            # Migration: target_kind — what `analysis_id` refers to.
            #
            # A schedule could only ever name an analysis, so scheduling a
            # SURVEY had nowhere to go, which is what blocked Automate's survey
            # section (docs/granularity-pass.md). `analysis_id` now holds either
            # an analysis id or a Survey Definition's qualified name, and this
            # column says which.
            #
            # The column is added rather than the key rebuilt on purpose: the
            # primary key (entity_type, entity_slug, analysis_id) stays correct
            # either way, because the two namespaces cannot collide — a survey
            # reference is always "GovActionProcess::…" and no analysis id
            # contains "::". Rebuilding a primary key to express something the
            # existing one already distinguishes would be migration risk bought
            # for nothing.
            if "target_kind" not in existing_sched:
                conn.execute(
                    "ALTER TABLE resource_schedules ADD COLUMN target_kind "
                    "TEXT NOT NULL DEFAULT 'analysis'")
            # Migration: created_by — who created (or last enabled) the schedule. Brief Z2 round 3; the
            # project owner approved the column in chat on 2026-10-11 ("Yes to column"). A timer run runs as
            # this person (scheduler._run_due), so the run-time access re-check judges THEM; NULL (every
            # schedule from before) follows the no-requester rule (open only with no zone in use).
            # Nullable, no default: an ADD COLUMN that rewrites nothing. lock_timeout as the BIGINT widening:
            # a table another process holds fails fast instead of queueing every later reader behind it.
            if "created_by" not in existing_sched:
                if conn.is_postgres:
                    conn.execute("SET LOCAL lock_timeout = '10s'")
                try:
                    # IF NOT EXISTS on Postgres (round 4): two processes starting together both see the column
                    # missing; the second must not fail. SQLite has no IF NOT EXISTS here (single writer).
                    conn.execute("ALTER TABLE resource_schedules ADD COLUMN IF NOT EXISTS created_by TEXT"
                                 if conn.is_postgres else
                                 "ALTER TABLE resource_schedules ADD COLUMN created_by TEXT")
                except Exception as exc:
                    if getattr(exc, "pgcode", None) == "55P03" or "lock timeout" in str(exc).lower():
                        raise RuntimeError(
                            "Could not add resource_schedules.created_by: another process holds a lock on "
                            "resource_schedules; stop other Resource Explorer processes and restart.") from exc
                    raise
            conn.execute("""
                CREATE TABLE IF NOT EXISTS survey_definition_cache (
                    entity_type            TEXT NOT NULL,
                    entity_slug            TEXT NOT NULL,
                    technology_type        TEXT NOT NULL,
                    process_guid           TEXT NOT NULL,
                    process_qualified_name TEXT DEFAULT '',
                    cached_at              TEXT NOT NULL,
                    PRIMARY KEY (entity_type, entity_slug, technology_type)
                )
            """)
            # Egeria linkage health, per entity, across all three resource
            # types. RE caches Egeria GUIDs (egeria_asset_guid, and per-report /
            # per-file GUIDs beneath them) and trusted them unconditionally: if
            # Egeria's repository was reset independently of RE's registry, the
            # next survey or publish failed with an opaque SERVER_ERROR_500 that
            # reached the UI verbatim and named nothing actionable.
            #
            # Its own table rather than a column on each of projects/databases/
            # filesystems: the condition and its three resolutions are identical
            # for all three, and each egeria_*_surveyor.py already reimplements
            # its own GUID caching — one more per-type copy is the direction that
            # produced the drift in _build_annotation_props.
            #
            # A row exists only once a divergence has been detected. No row means
            # "nothing has gone wrong", which is the overwhelmingly common case
            # and should cost nothing to represent.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS egeria_linkage_status (
                    entity_type    TEXT NOT NULL,
                    entity_slug    TEXT NOT NULL,
                    status         TEXT NOT NULL DEFAULT 'stale',
                    stale_guid     TEXT DEFAULT '',
                    detected_at    TEXT NOT NULL DEFAULT '',
                    last_checked_at TEXT NOT NULL DEFAULT '',
                    detail         TEXT DEFAULT '',
                    PRIMARY KEY (entity_type, entity_slug)
                )
            """)
            # Migration: add last_checked_at to existing databases.
            # `detected_at` is the FIRST detection and must never move while a
            # row stays stale (mark_egeria_linkage_stale's ON CONFLICT below
            # preserves it) — found live 2026-09-26: `recheck_all_linkages`
            # re-confirming a still-stale link overwrote `detected_at` to
            # today, so the header read "link stale since 2026-09-26" for a
            # link that had actually been stale since 2026-09-22.
            # `last_checked_at` is the new column that DOES move on every
            # recheck, so "how long has this been broken" and "how fresh is
            # this reading" are two separate, both-honest facts.
            if "last_checked_at" not in self._get_table_columns(conn, "egeria_linkage_status"):
                conn.execute(
                    "ALTER TABLE egeria_linkage_status ADD COLUMN last_checked_at TEXT NOT NULL DEFAULT ''")
            # Pending Egeria writes, one row per ELEMENT (asset, report,
            # each annotation, each relationship) — docs/outbox-publishing-
            # design.md, D1, settled per-element 2026-08-31.
            #
            # Why per element and not per publish() call: the failure
            # granularity that already exists IS per element. annotation_props
            # .publish_annotations() logs a failed annotation and continues, so
            # a SurveyReport is reported published even when every annotation
            # under it failed to write. One row per call could only record
            # "that publish failed", never how far it got — and "no half-
            # published blueprint" is a claim about elements, not calls.
            #
            # qualified_name is the idempotency key and is NOT NULL: the apply
            # step looks it up before creating (the behaviour
            # _find_or_create_asset and publish_annotations already have) so a
            # replay after a crash between Egeria's write and our recording of
            # it adopts the existing element instead of duplicating it.
            # egeria_guid, once recorded, is the primary identity and makes
            # even that search unnecessary on later retries.
            #
            # depends_on_id is what makes ordering enforceable rather than
            # aspirational: a row is eligible only when its dependency is
            # 'done', so annotations cannot be attempted before their report.
            #
            # Volume, measured 2026-08-31: every publish ever performed comes
            # to 831 rows at this granularity. One future proposal publish on
            # egeria_git is ~2,100 rows at the largest run observed (the
            # 13,813 scoped findings that figure was first taken from are
            # ALL-history, over 14 runs — a correct count of the wrong
            # population) — which is why purge_outbox_completed() exists rather
            # than being left for later, and why scheduler.py calls it on the
            # same loop that drains: retention nobody invokes is not retention.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS egeria_outbox (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    entity_type     TEXT NOT NULL,
                    entity_slug     TEXT NOT NULL,
                    run_id          TEXT NOT NULL DEFAULT '',
                    element_kind    TEXT NOT NULL,
                    qualified_name  TEXT NOT NULL,
                    payload_json    TEXT NOT NULL,
                    depends_on_id   INTEGER DEFAULT NULL,
                    status          TEXT NOT NULL DEFAULT 'pending',
                    attempts        INTEGER NOT NULL DEFAULT 0,
                    next_attempt_at TEXT NOT NULL DEFAULT '',
                    last_error      TEXT DEFAULT '',
                    egeria_guid     TEXT DEFAULT '',
                    created_at      TEXT NOT NULL,
                    completed_at    TEXT DEFAULT ''
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_egeria_outbox_due "
                "ON egeria_outbox(status, next_attempt_at)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_egeria_outbox_run "
                "ON egeria_outbox(run_id)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_egeria_outbox_entity "
                "ON egeria_outbox(entity_type, entity_slug)"
            )
            # When a drainer took this row. Set with status='running' in the
            # same transaction as the select, so a second drainer cannot take
            # it. Nullable because every pre-existing row predates claiming.
            existing_outbox = self._get_table_columns(conn, "egeria_outbox")
            for col, defn in [
                ("claimed_at", "TEXT DEFAULT ''"),
                # Doc-sources self-heal fix, round 6 (2026-09-29): a `done`
                # row can be REOPENED (rather than a fresh row minted
                # alongside it) once its proof no longer holds — see
                # `reopen_outbox_row` below. These two columns are the
                # audit trail for that: when it last happened and why,
                # kept distinct from `last_error` (a drain failure) and
                # `completed_at` (which a reopen clears, since the row is
                # no longer done).
                ("reopened_at", "TEXT DEFAULT ''"),
                ("reopen_reason", "TEXT DEFAULT ''"),
            ]:
                if col not in existing_outbox:
                    conn.execute(f"ALTER TABLE egeria_outbox ADD COLUMN {col} {defn}")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS rfa_actions (
                    id                TEXT PRIMARY KEY,
                    entry_id          TEXT NOT NULL,
                    annotation_index  INTEGER NOT NULL,
                    rfa_status        TEXT NOT NULL DEFAULT 'open',
                    assignee          TEXT DEFAULT '',
                    defer_until       TEXT DEFAULT '',
                    resolution_note   TEXT DEFAULT '',
                    updated_at        TEXT NOT NULL DEFAULT ''
                )
            """)
            # Migration: docs/rfa-egeria-todo-followup.md's "one model, not
            # one location" decision — rfa_actions mirrors ToDoProperties
            # directly (activity_status/due_time/start_time/priority, using
            # Egeria's own ACTIVITY_STATUS vocabulary) alongside rfa_status/
            # defer_until (RE's own friendly verbs — still the API/frontend's
            # wire contract, unchanged; see activity.py's
            # _STATUS_TO_ACTIVITY_STATUS for the one translation seam).
            existing_rfa = self._get_table_columns(conn, "rfa_actions")
            if "activity_status" not in existing_rfa:
                conn.execute("ALTER TABLE rfa_actions ADD COLUMN activity_status TEXT NOT NULL DEFAULT 'REQUESTED'")
            if "due_time" not in existing_rfa:
                conn.execute("ALTER TABLE rfa_actions ADD COLUMN due_time TEXT DEFAULT ''")
            if "start_time" not in existing_rfa:
                conn.execute("ALTER TABLE rfa_actions ADD COLUMN start_time TEXT DEFAULT ''")
            if "priority" not in existing_rfa:
                conn.execute("ALTER TABLE rfa_actions ADD COLUMN priority INTEGER DEFAULT 0")
            if "egeria_todo_guid" not in existing_rfa:
                conn.execute("ALTER TABLE rfa_actions ADD COLUMN egeria_todo_guid TEXT DEFAULT ''")
            if "synced_at" not in existing_rfa:
                conn.execute("ALTER TABLE rfa_actions ADD COLUMN synced_at TEXT DEFAULT ''")
            if "sync_error" not in existing_rfa:
                conn.execute("ALTER TABLE rfa_actions ADD COLUMN sync_error TEXT DEFAULT ''")
            # Real bug found during a live smoke test (2026-08-16): the
            # drawer's "Record answer" button never persisted anything — it
            # only called a purely client-side, in-memory logOp() (capped at
            # 200 entries, lost on reload), never a backend call. `notes` is
            # a real, persisted free-text field, addable independent of any
            # status change (unlike resolution_note, which is specifically
            # the note recorded when completing an RFA).
            if "notes" not in existing_rfa:
                conn.execute("ALTER TABLE rfa_actions ADD COLUMN notes TEXT DEFAULT ''")
            # Notes -> Egeria ActivityEntry sync (2026-08-16, per direct
            # decision): a note is only pushed to Egeria once the RFA
            # already has a real ToDo (egeria_todo_guid) — a note with
            # nothing to link against isn't synced yet, and picks up on the
            # next reconciliation pass once a status action creates one.
            # egeria_notelog_guid caches the NoteLog created on the ToDo
            # (reused across edits, not recreated); notes_synced_value is
            # the last note text actually pushed, so an unchanged note
            # doesn't get re-synced as a duplicate ActivityEntry.
            if "egeria_notelog_guid" not in existing_rfa:
                conn.execute("ALTER TABLE rfa_actions ADD COLUMN egeria_notelog_guid TEXT DEFAULT ''")
            if "notes_synced_value" not in existing_rfa:
                conn.execute("ALTER TABLE rfa_actions ADD COLUMN notes_synced_value TEXT DEFAULT ''")
            if "notes_sync_error" not in existing_rfa:
                conn.execute("ALTER TABLE rfa_actions ADD COLUMN notes_sync_error TEXT DEFAULT ''")
            # RFA dismissals — "this finding is not actionable here", recorded
            # as a ROW, never as a deletion.
            #
            # Dan, direct feedback (2026-08-31): "it seems that another option
            # should be Ignore (or Not Applicable) because the user, generally
            # can't do something about no SECURITY.md file found on repos they
            # don't control". Followed by: "suppress with visibility - do both -
            # there may be a future admin setting that allows you to reset or
            # clear some of these decisions in the future (for example, you
            # become a maintainer)". Hence `cleared_at`/`cleared_by`: reversing
            # a dismissal is an UPDATE that leaves the original judgement
            # legible, not an undelete of something that was thrown away.
            #
            # Why this is NOT a new rfa_status on rfa_actions, which already
            # carries open/deferred/reassigned/completed:
            #
            #  1. rfa_actions is keyed by rfa_id = "{entry_id}::{index}" — an
            #     identity for ONE OCCURRENCE in ONE activity-log entry. Every
            #     survey run writes a new entry, so a dismissal recorded there
            #     would be forgotten the next time the same survey ran. The
            #     whole point of "not applicable" is that the finding WILL
            #     recur (nobody is going to add SECURITY.md to a repo they
            #     don't own) and must stay suppressed when it does. So the key
            #     has to be the finding's CONTENT, not its occurrence.
            #  2. rfa_actions rows sync to real Egeria ToDos
            #     (rfa_egeria_sync.sync_rfa_action). "We are not going to act
            #     on this" is a local judgement about our own view, not a
            #     governance task for anyone to carry out — putting it in that
            #     table would push a ToDo into Egeria for every dismissal.
            #
            # The content key is (entity_type, entity_slug, analysis_name,
            # summary_key), deliberately the SAME tuple the drawer already
            # groups same-finding occurrences by (index.html's `byFinding`
            # map, analysis_name + summary within an entity) — one dismissal
            # therefore suppresses exactly one rendered group, including the
            # occurrences a future run has not produced yet.
            #
            # Known limit, disclosed rather than designed around: a summary
            # carrying a changing measurement ("...: 209.7 MB across 699
            # files") produces a different key each run, so a dismissal
            # against it stops matching. That is correct behaviour for a
            # measurement — the number changed, so the judgement may need
            # revisiting — and wrong-feeling for a finding that is really the
            # same one. Real RFA summaries measured 2026-09-01 are stable
            # text ("No SECURITY.md found"), so this bites nothing today; if a
            # measurement-bearing RFA appears later, the fix is a normalised
            # key on that annotation, not a looser match here.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS rfa_dismissals (
                    id            TEXT PRIMARY KEY,
                    entity_type   TEXT NOT NULL DEFAULT '',
                    entity_slug   TEXT NOT NULL,
                    analysis_name TEXT NOT NULL DEFAULT '',
                    summary_key   TEXT NOT NULL DEFAULT '',
                    reason        TEXT NOT NULL,
                    note          TEXT DEFAULT '',
                    created_by    TEXT DEFAULT '',
                    created_at    TEXT NOT NULL,
                    cleared_at    TEXT DEFAULT '',
                    cleared_by    TEXT DEFAULT ''
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_rfa_dismissals_entity "
                "ON rfa_dismissals(entity_slug)"
            )
            # A finding about the ANALYSIS, not the repository — a
            # disagreement between two measures, or a check that could not be
            # established — belongs in a gaps list the project owns rather
            # than on the resource's own findings (SPEC-ACTIONABLE-AND-HONEST.md
            # §3, "the missing half is whose absence it is"). Upserted, keyed
            # on (project_slug, analysis_id, gap_kind, check_name) — a repeat
            # sighting of the same gap bumps last_seen_at rather than
            # duplicating (see collect_gaps/upsert_gap in gaps.py), matching
            # the finding rows it is derived from, which are themselves
            # replaced per run rather than accumulated forever.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS analysis_gaps (
                    id               INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_slug     TEXT NOT NULL,
                    analysis_id      TEXT NOT NULL,
                    gap_kind         TEXT NOT NULL,
                    check_name       TEXT NOT NULL DEFAULT '',
                    sentence         TEXT NOT NULL DEFAULT '',
                    evidence_json    TEXT DEFAULT NULL,
                    first_seen_at    TEXT NOT NULL,
                    last_seen_at     TEXT NOT NULL,
                    resolved_at      TEXT DEFAULT NULL,
                    rfa_activity_id  TEXT DEFAULT NULL,
                    FOREIGN KEY (project_slug) REFERENCES projects(slug)
                )
            """)
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_analysis_gaps_identity "
                "ON analysis_gaps(project_slug, analysis_id, gap_kind, check_name)"
            )
            conn.execute("""
                CREATE TABLE IF NOT EXISTS annotation_types (
                    annotation_type TEXT PRIMARY KEY,
                    display_name    TEXT NOT NULL,
                    description     TEXT DEFAULT '',
                    properties      TEXT DEFAULT '[]',
                    egeria_type     TEXT DEFAULT '',
                    python_class    TEXT DEFAULT ''
                )
            """)
            count = conn.execute("SELECT COUNT(*) FROM annotation_types").fetchone()[0]
            if count == 0:
                from resource_explorer.surveyors.survey_report import ANNOTATION_TYPES_REGISTRY
                for item in ANNOTATION_TYPES_REGISTRY:
                    conn.execute(
                        """INSERT INTO annotation_types (
                            annotation_type, display_name, description, properties, egeria_type, python_class
                        ) VALUES (?, ?, ?, ?, ?, ?)""",
                        (
                            item["type"],
                            item["display_name"],
                            item["description"],
                            json.dumps(item["properties"]),
                            item["egeria_type"],
                            item["python_class"],
                        ),
                    )
            # Generic runtime-settings key-value store — the first one in this
            # codebase (everything else is .env/Pydantic, loaded once at process
            # start). Reusable for any future runtime setting, not GitHub-specific
            # ("Discover repos to scout" plan, D1).
            conn.execute("""
                CREATE TABLE IF NOT EXISTS app_settings (
                    key        TEXT PRIMARY KEY,
                    value      TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)
            # Per-call Egeria timing (owner's ruling, 2026-09-15): every
            # measured RunCost/depth-offer price in this codebase so far has
            # been per ANALYSIS RUN, never per individual Egeria API call --
            # the layer-2 catalogue-depth offer wants "1.5s median" for one
            # write, which nothing recorded. `kind` distinguishes write from
            # query, deliberately: the owner's own point is that insert/
            # update cost and query cost are different populations, and a
            # query's cost is itself sensitive to its own parameters (graph
            # depth, page size) -- `params_json` carries those, so a reader
            # can bucket by them rather than averaging a shallow lookup
            # together with a deep graph walk. `call_name` is the pyegeria
            # method name (`create_solution_component`, `find_assets`, …),
            # not a higher-level label -- the same method can move between
            # call sites without losing its own history.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS egeria_call_timings (
                    id           INTEGER PRIMARY KEY AUTOINCREMENT,
                    call_name    TEXT NOT NULL,
                    kind         TEXT NOT NULL,
                    seconds      REAL NOT NULL,
                    params_json  TEXT NOT NULL DEFAULT '{}',
                    recorded_at  TEXT NOT NULL
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_egeria_call_timings_call "
                "ON egeria_call_timings(call_name, kind)"
            )
            # Resource triage disposition — undecided (default) / tracking /
            # investigating / recommended / using / abandoned / ignored.
            # `recommended` and `using` are both positive terminal states,
            # sitting alongside the negative terminal states
            # abandoned/ignored — `recommended` added once real use showed
            # the original four-state vocabulary had no "decided for it"
            # counterpart to "decided against it"; `using` added later for
            # the stronger signal that the org is already actively using
            # the resource or knows of its use elsewhere in the org.
            #
            # Keyed by (entity_type, entity_slug) — generalized 2026-09-22
            # (Backlog.md, "Disposition is NOT fixed here") from a
            # github_url-only PK, joining the same convention every other
            # entity-family table already uses (see `_ENTITY_SLUG_TABLES`
            # below). `github_url` stays as a plain column, kept for
            # entity_type='repo' rows only — it is still how a repo's
            # disposition gets set/read (see `set_disposition`), just no
            # longer the identity the table is keyed on; database/
            # filesystem rows leave it ''.
            #
            # entity_slug for a repo is its Project's real slug once
            # imported (which can legitimately differ from a github_url-
            # derived guess — a manual slug override, or a collision-
            # avoidance rename), or a github_url-derived slug for a
            # never-imported discovery-search candidate ("Discover repos to
            # scout" plan, D10) — same derivation `org_importer._url_to_slug`
            # already uses for a candidate's entity_slug elsewhere
            # (resource_working_set/activity_log). `add()` reconciles a
            # candidate's disposition row onto the real slug at import time,
            # for the rarer case where they differ (see `add()`'s docstring
            # / `_reconcile_disposition_on_import`).
            #
            # One row per (entity_type, entity_slug) — upsert, not
            # append-only, since there's only ever one *current* decision.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS repo_dispositions (
                    entity_type  TEXT NOT NULL DEFAULT 'repo',
                    entity_slug  TEXT NOT NULL,
                    github_url   TEXT DEFAULT '',
                    disposition  TEXT NOT NULL DEFAULT 'undecided',
                    reason       TEXT DEFAULT '',
                    decided_by   TEXT DEFAULT '',
                    decided_at   TEXT NOT NULL,
                    project_slug TEXT DEFAULT '',
                    PRIMARY KEY (entity_type, entity_slug)
                )
            """)
            self._migrate_repo_dispositions_to_entity_key(conn)
            # Append-only companion to repo_dispositions above — that table
            # is upsert-only (one row per entity, only the *current*
            # decision), so it can't answer "what was the history of
            # decisions on this resource." Every set_disposition() call
            # writes here too, in addition to upserting the current-state
            # row (Scouting workflow redesign plan, D3/D6 — the Disposition
            # sub-tab's timeline view reads this).
            conn.execute("""
                CREATE TABLE IF NOT EXISTS repo_disposition_history (
                    id           INTEGER PRIMARY KEY AUTOINCREMENT,
                    entity_type  TEXT NOT NULL DEFAULT 'repo',
                    entity_slug  TEXT NOT NULL DEFAULT '',
                    github_url   TEXT DEFAULT '',
                    disposition  TEXT NOT NULL,
                    reason       TEXT DEFAULT '',
                    decided_by   TEXT DEFAULT '',
                    decided_at   TEXT NOT NULL
                )
            """)
            self._migrate_repo_disposition_history_to_entity_key(conn)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_disposition_history_url "
                "ON repo_disposition_history(github_url, decided_at)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_disposition_history_entity "
                "ON repo_disposition_history(entity_type, entity_slug, decided_at)"
            )
            # DepthOffer (designer, 2026-09-13): the outcome of the /next
            # pane's "run these never-run analyses" offer, recorded on the
            # LATEST repo_disposition_history row for the url — once per
            # verdict (record_depth_offer() enforces "once" by refusing a
            # second write once this is non-null). NULL until offered.
            if "depth_offer" not in self._get_table_columns(conn, "repo_disposition_history"):
                conn.execute(
                    "ALTER TABLE repo_disposition_history ADD COLUMN depth_offer TEXT DEFAULT NULL"
                )
            # Locally-tracked sub-resources — the "Catalog" stage of the
            # repo scope-narrowing funnel (docs/repo-scope-narrowing-funnel.md,
            # D2). Built generically across resource types from the start,
            # even though only 'repo' has a UI/route wired up in Phase 1.
            # `locator`'s meaning is resource-type-specific: a relative path
            # for repo/filesystem, a 'schema' or 'schema.table' reference for
            # database. '' = the resource root itself. This table only
            # records THAT something is a tracked target — "what's been
            # surveyed against it" lives on project_analysis_findings/
            # _metrics via their own scope_locator column, not here.
            # `detail_json` is a denormalized snapshot of the source
            # finding's detail at catalog time (owners/dates/etc) so
            # publish_sub_resources() doesn't need to re-join back to
            # findings that might have been superseded by a later survey.
            # Idempotent catalog (D4 — repeatable, never clobbers
            # egeria_guid on re-catalog of an already-tracked locator).
            conn.execute("""
                CREATE TABLE IF NOT EXISTS sub_resources (
                    id             INTEGER PRIMARY KEY AUTOINCREMENT,
                    resource_type  TEXT NOT NULL,
                    resource_slug  TEXT NOT NULL,
                    locator        TEXT NOT NULL,
                    kind           TEXT NOT NULL,
                    cataloged_at   TEXT NOT NULL,
                    source_finding TEXT DEFAULT '',
                    detail_json    TEXT DEFAULT '',
                    egeria_guid    TEXT DEFAULT '',
                    UNIQUE(resource_type, resource_slug, locator)
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_sub_resources_resource "
                "ON sub_resources(resource_type, resource_slug)"
            )
            # Named, reusable discovery sources — a saved search (org/
            # language/license/... filters) or a manually-curated list of
            # github_urls (for foundations like Eclipse that spread projects
            # across hundreds of orgs, or a user's own enterprise repos) —
            # Scouting workflow redesign plan, D1.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS discovery_sources (
                    slug         TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL,
                    source_type  TEXT NOT NULL,
                    config_json  TEXT NOT NULL,
                    created_at   TEXT NOT NULL
                )
            """)
            # Personal "do I want this in front of me right now" view filter
            # — deliberately separate from repo_dispositions (a canonical
            # judgment about the resource). Its own table precisely so a
            # `user_id` column could be added later without touching
            # disposition's model (D4) — **and it has been** (2026-09-04, plan
            # §4): the row is now per person, and the primary key carries
            # `user_id` because two people hiding the same repo are two facts,
            # not one that overwrites the other.
            #
            # `''` is the shared/legacy bucket: every row written before this
            # change, and anything an unauthenticated path writes. Reads take
            # the caller's own row when there is one and fall back to `''`, so
            # nobody's existing view filters vanished when the column appeared.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS resource_working_set (
                    entity_type TEXT NOT NULL,
                    entity_slug TEXT NOT NULL,
                    user_id     TEXT NOT NULL DEFAULT '',
                    hidden      INTEGER NOT NULL DEFAULT 0,
                    updated_at  TEXT NOT NULL,
                    PRIMARY KEY (entity_type, entity_slug, user_id)
                )
            """)
            self._add_user_id_to_keyed_table(
                conn, "resource_working_set",
                columns="entity_type TEXT NOT NULL, entity_slug TEXT NOT NULL, "
                        "user_id TEXT NOT NULL DEFAULT '', hidden INTEGER NOT NULL DEFAULT 0, "
                        "updated_at TEXT NOT NULL",
                column_names=("entity_type", "entity_slug", "user_id", "hidden", "updated_at"),
                pk=("entity_type", "entity_slug", "user_id"),
            )
            # Egeria Project context — the "uber intent" from
            # docs/discovery-automate-project-context-plan.md Part 5. Always
            # say "Egeria Project" in code/UI — RE's own Project class above
            # (a registered repo/resource) is an unrelated concept that
            # happens to share the word. `status`: unset (default, nothing
            # decided yet) | personal (explicit "just exploring," local-only
            # — no Egeria PersonalProject element created for this alone) |
            # linked (associated with a real, already-existing Egeria
            # Project — egeria_project_guid/qualified_name populated) |
            # deferred (a free-text project name typed now, correlation to
            # a real Egeria Project GUID resolved later, e.g. at Curate) |
            # declined (explicit "no association," a deliberate choice, not
            # the same as never having answered). One row per resource —
            # upsert, not append-only, since there's only ever one *current*
            # context (mirrors resource_working_set's exact shape above).
            # `user_id` for the same reason and on the same terms as
            # resource_working_set above (2026-09-04, plan §4): the Egeria
            # Project a person is working under is *their* answer, and two
            # people surveying one repo under two different Projects is a
            # legitimate state rather than a conflict to resolve by last-write.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS entity_egeria_project_context (
                    entity_type                   TEXT NOT NULL,
                    entity_slug                   TEXT NOT NULL,
                    user_id                        TEXT NOT NULL DEFAULT '',
                    status                         TEXT NOT NULL DEFAULT 'unset',
                    egeria_project_guid            TEXT DEFAULT '',
                    egeria_project_qualified_name  TEXT DEFAULT '',
                    free_text_name                 TEXT DEFAULT '',
                    decided_at                     TEXT DEFAULT '',
                    PRIMARY KEY (entity_type, entity_slug, user_id)
                )
            """)
            self._add_user_id_to_keyed_table(
                conn, "entity_egeria_project_context",
                columns="entity_type TEXT NOT NULL, entity_slug TEXT NOT NULL, "
                        "user_id TEXT NOT NULL DEFAULT '', "
                        "status TEXT NOT NULL DEFAULT 'unset', "
                        "egeria_project_guid TEXT DEFAULT '', "
                        "egeria_project_qualified_name TEXT DEFAULT '', "
                        "free_text_name TEXT DEFAULT '', decided_at TEXT DEFAULT ''",
                column_names=("entity_type", "entity_slug", "user_id", "status",
                              "egeria_project_guid", "egeria_project_qualified_name",
                              "free_text_name", "decided_at"),
                pk=("entity_type", "entity_slug", "user_id"),
            )
            # Investigations — the framing step ahead of Scouting
            # (docs/investigation-framing-design.md §1). An Investigation is
            # one body of work: the context every other analysis runs inside,
            # and the thing that answers "why does this set of work exist at
            # all", which neither intent (what kind of work) nor perspective
            # (whose concerns) can say.
            #
            # ONE local row in all three of §1's starting modes — bind to an
            # existing Egeria Project, create a new one, or purely local with
            # no Egeria write. `egeria_project_guid` is nullable and that is
            # the single most important structural decision in the design: it
            # makes promotion to Egeria a fill-in rather than a migration.
            #
            # `purposes` is `ProjectCharter.purposes` (§2) — deliberately NOT
            # a new RE vocabulary. Stored as a JSON array of purpose values, or
            # (2026-10-13, owner ruling) `{"values": [...], "free_text": "..."}`
            # when free text was given, so it stays apart from the values. The
            # list itself is Egeria's (`investigation_purposes.py`), suggestive.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS investigations (
                    slug                           TEXT PRIMARY KEY,
                    display_name                   TEXT NOT NULL,
                    description                    TEXT DEFAULT '',
                    purposes_json                  TEXT DEFAULT '[]',
                    egeria_project_guid            TEXT DEFAULT '',
                    egeria_project_qualified_name  TEXT DEFAULT '',
                    -- The Egeria binding is the investigation's, not a
                    -- separate session-wide setting. §1 makes binding to an
                    -- Egeria Project one of the three ways to START an
                    -- investigation, so a second parallel control would be two
                    -- answers to one question. Carries the full context shape
                    -- (unset/personal/declined/linked/deferred + free text) so
                    -- publishes read it unchanged.
                    -- §1's mode 2 carries a classification. Kept on the local
                    -- row even for a local-only investigation, so promoting one
                    -- later does not have to ask again for something the user
                    -- already decided.
                    project_classification         TEXT DEFAULT 'StudyProject',
                    -- The second axis (see EGERIA_BINDINGS): whether this
                    -- investigation has, or is meant to have, an Egeria
                    -- Project. `local` is the ad-hoc case.
                    egeria_binding                 TEXT DEFAULT 'egeria',
                    -- Experiment's defining attribute. Empty for every other
                    -- classification, and required for that one.
                    hypothesis                     TEXT DEFAULT '',
                    -- F56: creator-only | shared (VISIBILITIES). Its own
                    -- axis; the kind only supplies the default at creation.
                    -- Existing registries gain it in
                    -- `_migrate_investigation_visibility` (docs/ddl-investigation-visibility.md).
                    visibility                     TEXT NOT NULL DEFAULT 'shared',
                    -- Whose investigation this is. `SHARED_USER_ID` ('') is a
                    -- real value meaning shared/legacy, not a null-shaped
                    -- unknown — same convention as resource_working_set.
                    -- Who `visibility = creator-only` is visible to.
                    created_by                     TEXT DEFAULT '',
                    egeria_project_status          TEXT DEFAULT 'unset',
                    egeria_free_text_name          TEXT DEFAULT '',
                    status                         TEXT NOT NULL DEFAULT 'open',
                    created_at                     TEXT NOT NULL,
                    updated_at                     TEXT DEFAULT ''
                )
            """)
            # Migration: the Egeria binding columns were added when the
            # session-wide project control was folded into the investigation
            # (§1 — binding is one of the three ways to START one, so a second
            # parallel control was two answers to one question). CREATE TABLE
            # IF NOT EXISTS does nothing for a table that already exists, so a
            # registry created before that change needs them added here.
            inv_cols = self._get_table_columns(conn, "investigations")
            for col, defn in [
                ("egeria_project_status", "TEXT DEFAULT 'unset'"),
                ("egeria_free_text_name", "TEXT DEFAULT ''"),
                ("project_classification", "TEXT DEFAULT 'StudyProject'"),
                # Backfills to 'egeria' rather than 'local', and that is a
                # judgement worth stating. Before this column existed, ad-hoc
                # was not a choice anyone could make: every investigation was
                # headed for Egeria eventually, whether or not it had got
                # there. Defaulting the existing rows to 'local' would invent a
                # deliberate decision nobody took and would hide them from
                # anything that keys on the binding. 'egeria' says what was
                # actually true of them.
                ("egeria_binding", "TEXT DEFAULT 'egeria'"),
                ("hypothesis", "TEXT DEFAULT ''"),
                # Backfills to '' — the shared bucket — and that is the least
                # bad of two bad options, so it is written down rather than
                # left to look obvious.
                #
                # These rows genuinely have no owner: nothing recorded one, so
                # nothing can recover it. A Personal investigation among them
                # is therefore visible to everyone, which is uncomfortable —
                # but it has ALWAYS been visible to everyone, so this changes
                # nothing about who can see it. The alternative, hiding
                # ownerless private rows from all callers, would make somebody's
                # own work vanish from them with no way to get it back, and
                # would be a NEW loss rather than a persisting one.
                #
                # `get_investigation` marks these rows `visibility_note` so the
                # gap is visible instead of merely tolerated, and a person can
                # claim one.
                ("created_by", "TEXT DEFAULT ''"),
            ]:
                if col not in inv_cols:
                    conn.execute(f"ALTER TABLE investigations ADD COLUMN {col} {defn}")

            # Membership follows Egeria's real two-hop shape rather than a flat
            # link, so promotion stays a replay:
            #
            #   Project --ResourceList--> WorkingSet (a Collection)
            #           --CollectionMembership--> Repo / DB / FS
            #
            # An earlier pass here (and design §6's own sketch) linked the
            # Project straight to each resource. The two-hop form is better and
            # is what Egeria actually offers: the working set becomes a nameable,
            # reusable thing in its own right, `ResourceList.resourceUse` describes
            # how the investigation uses it, and `CollectionMembership` carries a
            # per-resource rationale that a direct link has nowhere to put.
            #
            # All three tables mirror their Egeria counterparts and carry a
            # nullable GUID, so an investigation works with no Egeria at all and
            # promotion fills in rather than migrates.
            # A Collection per investigation-scoped grouping. TWO kinds, and the
            # distinction is the whole point:
            #
            #   folio        — everything in scope for the investigation. One per
            #                  investigation. Membership here is "this is part of
            #                  the body of work", nothing more.
            #   working_set  — resources carrying ONE disposition. A WorkingSet
            #                  has a single Disposition, so one per disposition
            #                  per investigation, created lazily.
            #
            # An earlier pass here made a single WorkingSet per investigation and
            # used it as the membership list. That was a category error: if a
            # WorkingSet carries one disposition it cannot hold the whole
            # investigation, and the grouping had no meaning of its own.
            #
            # Consequence worth stating: a resource's disposition WITHIN an
            # investigation is expressed by which working_set it belongs to, so
            # no separate per-investigation disposition table is needed. The
            # global repo_dispositions table stays as it is — that is a judgement
            # about the repo at large, not within a body of work.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS working_sets (
                    slug                              TEXT PRIMARY KEY,
                    display_name                      TEXT NOT NULL,
                    collection_kind                   TEXT NOT NULL DEFAULT 'folio',
                    disposition                       TEXT DEFAULT '',
                    egeria_collection_guid            TEXT DEFAULT '',
                    egeria_collection_qualified_name  TEXT DEFAULT '',
                    created_at                        TEXT NOT NULL
                )
            """)
            ws_cols = self._get_table_columns(conn, "working_sets")
            for col, defn in [
                ("collection_kind", "TEXT NOT NULL DEFAULT 'folio'"),
                ("disposition", "TEXT DEFAULT ''"),
            ]:
                if col not in ws_cols:
                    conn.execute(f"ALTER TABLE working_sets ADD COLUMN {col} {defn}")
            # The ResourceList relationship (0019) itself. `watch_resource`
            # mirrors its `watchResource` property — the flag Automate's
            # subscriptions should eventually ride on rather than a separate
            # local table (see the Backlog entry).
            conn.execute("""
                CREATE TABLE IF NOT EXISTS investigation_resource_lists (
                    investigation_slug  TEXT NOT NULL,
                    working_set_slug    TEXT NOT NULL,
                    resource_use        TEXT DEFAULT '',
                    watch_resource      INTEGER NOT NULL DEFAULT 0,
                    added_at            TEXT NOT NULL,
                    PRIMARY KEY (investigation_slug, working_set_slug)
                )
            """)
            # CollectionMembership (0021) — carries rationale and confidence in
            # Egeria; `state` keeps §7's candidate/in-scope/excluded, which
            # Remediate needs because its membership is outcome-driven.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS working_set_members (
                    working_set_slug      TEXT NOT NULL,
                    entity_type           TEXT NOT NULL,
                    entity_slug           TEXT NOT NULL,
                    membership_rationale  TEXT DEFAULT '',
                    state                 TEXT NOT NULL DEFAULT 'in-scope',
                    added_at              TEXT NOT NULL,
                    PRIMARY KEY (working_set_slug, entity_type, entity_slug)
                )
            """)
            # Automate — Part 4 of docs/discovery-automate-project-context-plan.md,
            # the 8th canonical intent (sustained *machine* attention,
            # parallel to Curate's sustained *human* attention). Local-first
            # by design decision (2026-08-13): Egeria's own real Notification
            # Manager (NotificationType + Link Monitored Resource + Link
            # Notification Subscriber) is the eventual catalog of record for
            # this, but its "Create Notification Type" command wraps the same
            # generic create_governance_definition() body-construction call
            # CLAUDE.md rule 12 warns against reimplementing untested — see
            # docs/automate-notification-manager-pyegeria-spec.md for what a
            # safe pyegeria convenience API would need to look like. Until
            # that lands, a subscription lives here, fully locally — RE's own
            # scheduler.py does the detection (comparing this analysis_id's
            # latest two findings/metrics batches), RFA does the delivery.
            # egeria_notification_type_guid/qualified_name are NULL/empty
            # until an Egeria-side element exists for this subscription —
            # every field below works without one.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS notification_subscriptions (
                    id                                        INTEGER PRIMARY KEY AUTOINCREMENT,
                    entity_type                                TEXT NOT NULL,
                    entity_slug                                TEXT NOT NULL,
                    analysis_id                                TEXT NOT NULL,
                    label                                       TEXT DEFAULT '',
                    active                                      INTEGER NOT NULL DEFAULT 1,
                    created_at                                  TEXT NOT NULL,
                    last_checked_at                             TEXT DEFAULT '',
                    last_notified_at                            TEXT DEFAULT '',
                    notification_count                          INTEGER NOT NULL DEFAULT 0,
                    egeria_notification_type_guid               TEXT DEFAULT '',
                    egeria_notification_type_qualified_name     TEXT DEFAULT ''
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_notification_subscriptions_entity "
                "ON notification_subscriptions(entity_type, entity_slug, analysis_id)"
            )

            # ── the run queue (docs/runtime-architecture-plan.md §2, step 2b) ──
            #
            # One row per backgrounded unit of work. Before this, a `web`
            # request spawned a `threading.Thread` and returned; the run then
            # existed only as a live thread in whichever uvicorn process
            # happened to serve the request, and as an `activity_log` row
            # claiming "running" with the owner's pid buried in `detail`.
            # That is what `run_reconciler.py` judges *after the fact*. This
            # table is the same ownership question asked *before* the work
            # starts: a claim, not a forensic reconstruction.
            #
            # Deliberately a NEW table rather than more columns on
            # `activity_log`. `activity_log` is the user-facing narrative of
            # everything that has happened — catalog writes, RFAs, scout
            # entries — and only a minority of its rows are queueable work.
            # Hanging state/claimed_by/heartbeat_at off all of them would put
            # queue semantics on rows that can never be claimed, and would
            # make "what is queued" a filtered scan of the largest table here.
            # The two stay joined by `result_ref`, which holds the
            # activity_log id the UI already polls — so the frontend contract
            # (POST returns an activity_id, poll GET /api/activity/{id}) is
            # unchanged by the queue existing.
            #
            # `claimed_by` is the human-readable "hostname:pid" the plan asks
            # for; `runner` is the machine-readable
            # `run_reconciler.process_identity()` (pid + process start time)
            # that reconciliation actually tests for liveness. Two fields
            # because pid alone is not an identity — pids are reused, which is
            # exactly the trap `run_reconciler._is_alive` documents.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS runs (
                    id            TEXT PRIMARY KEY,
                    kind          TEXT NOT NULL,
                    target        TEXT NOT NULL DEFAULT '{}',
                    requested_by  TEXT NOT NULL DEFAULT '',
                    state         TEXT NOT NULL DEFAULT 'queued',
                    claimed_by    TEXT NOT NULL DEFAULT '',
                    runner        TEXT NOT NULL DEFAULT '',
                    enqueued_at   TEXT NOT NULL,
                    claimed_at    TEXT NOT NULL DEFAULT '',
                    heartbeat_at  TEXT NOT NULL DEFAULT '',
                    started_at    TEXT NOT NULL DEFAULT '',
                    finished_at   TEXT NOT NULL DEFAULT '',
                    error         TEXT NOT NULL DEFAULT '',
                    result_ref    TEXT NOT NULL DEFAULT ''
                )
            """)
            # The claim's own ORDER BY, so a queue with a long terminal
            # history does not scan it to find the oldest queued row.
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_runs_state_enqueued "
                "ON runs(state, enqueued_at)"
            )
            # Per-user fairness reads this on every claim attempt.
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_runs_requested_by_state "
                "ON runs(requested_by, state)"
            )
            # GET /api/runs/{id} joins back from the activity id the UI holds.
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_runs_result_ref ON runs(result_ref)"
            )
        self._migrate_artifact_columns()
        self._migrate_profile_proof_columns()
        self._migrate_value_profile_columns()
        self._migrate_walk_file_columns()
        self._migrate_open_data_tables()
        self._migrate_investigation_visibility()
        self._migrate_file_systems_key_tail()
        self._migrate_feedback_routes_table()
        self._migrate_feedback_rfas_table()
        self._migrate_flow_run_results_table()

    #: Artifacts slice 1 (DESIGN-ARTIFACTS-VIEW-AND-DOC-LINKS.md §3; owner's go 2026-10-15; DDL record
    #: docs/ddl-artifact-columns.md). file_role: core | test | generated | vendored | docs from
    #: ingestion/file_role.py, set at extraction. survey_commit_sha: the commit of the zipball or clone a
    #: repo step run READ, written only for a step that completed (record_step_run's caller decides); never
    #: projects.last_commit_sha. NULL in either = "not recorded".
    ARTIFACT_COLUMNS = (("project_code_symbols", "file_role"),
                        ("project_code_markers", "file_role"),
                        ("step_runs", "survey_commit_sha"))

    def _migrate_artifact_columns(self) -> None:
        """Each ADD COLUMN in its OWN short transaction, after the main init has committed, so one
        table's ACCESS EXCLUSIVE lock is never held while waiting for the next table's (each wait is
        bounded by its own 10 s lock_timeout)."""
        for table, column in self.ARTIFACT_COLUMNS:
            with self._conn() as conn:
                self._add_nullable_text_column(conn, table, column, self._get_table_columns(conn, table))

    #: Profile publish reshape (BRIEF-PROFILE-PUBLISH-RESHAPE, owner's go 2026-10-23 "Profile reshape: 2 columns"):
    #: on RE's own proof row of a published value-profile annotation, the column path it measures (`item_key`,
    #: "schema.table.column") and the sha256 of its canonical measures (`content_hash`), so the next publish can
    #: re-link an unchanged measure to its new report instead of creating it again. NULL = a row from before the
    #: column existed, or a native Egeria read-back row (never compared).
    PROFILE_PROOF_COLUMNS = (("native_survey_annotations", "item_key"),
                             ("native_survey_annotations", "content_hash"))

    def _migrate_profile_proof_columns(self) -> None:
        """The same shape as `_migrate_artifact_columns`: additive, nullable TEXT, each in its own short
        transaction with a bounded lock wait, IF NOT EXISTS on Postgres."""
        for table, column in self.PROFILE_PROOF_COLUMNS:
            with self._conn() as conn:
                self._add_nullable_text_column(conn, table, column, self._get_table_columns(conn, table))

    #: Quality slice Q6 (DESIGN-QUALITY-Q6-RECENCY.md; DDL record docs/ddl-value-profile-q6.md): the whole-table
    #: measure Recency's date-branch inference reads. NULL = profiled before the column existed, or not a date
    #: column: "not measured", which every selection rule reads as not_established, never as 0.
    #: Profile 1b (DESIGN-QUALITY-PROFILE-1B.md; DDL record docs/ddl-value-profile-1b.md): thirteen more whole-table
    #: measures, and `database_quality_results.measure_text`. The same rule: NULL is "not measured", never 0.
    VALUE_PROFILE_COLUMNS = (
        ("database_value_profiles", "before_20yr_date_ct", "BIGINT"),
        ("database_value_profiles", "before_5yr_date_ct", "BIGINT"),
        ("database_value_profiles", "date_days_present", "BIGINT"),
        ("database_value_profiles", "min_length", "BIGINT"),
        ("database_value_profiles", "max_length", "BIGINT"),
        ("database_value_profiles", "avg_length", "DOUBLE PRECISION"),
        ("database_value_profiles", "zero_value_ct", "BIGINT"),
        ("database_value_profiles", "min_value", "DOUBLE PRECISION"),
        ("database_value_profiles", "max_value", "DOUBLE PRECISION"),
        ("database_value_profiles", "avg_value", "DOUBLE PRECISION"),
        ("database_value_profiles", "stdev_value", "DOUBLE PRECISION"),
        ("database_value_profiles", "fractional_sum", "TEXT"),
        ("database_value_profiles", "sum_value", "TEXT"),
        ("database_value_profiles", "boolean_true_ct", "BIGINT"),
        # Q4 port order step 6 (DESIGN-QUALITY-STEP-6-FUNCTIONAL-TYPE-INFERENCE.md; DDL record
        # docs/ddl-value-profile-step6.md): the inference's two results. NULL = not inferred (a row profiled before the
        # columns existed, or a column whose type the stored measures cannot settle): "type not inferred", never a
        # default type.
        ("database_value_profiles", "functional_data_type", "TEXT"),
        ("database_value_profiles", "functional_table_type", "TEXT"),
        # The exact percentiles Measurement Spike reads (percentiles.py); NULL = not measured, never 0.
        ("database_value_profiles", "percentile_25", "DOUBLE PRECISION"),
        ("database_value_profiles", "percentile_50", "DOUBLE PRECISION"),
        ("database_value_profiles", "percentile_75", "DOUBLE PRECISION"),
        # Q4 port order step 7 (DESIGN-QUALITY-STEP-7-SAMPLED-TEXT-SHAPE.md; DDL record docs/ddl-value-profile-step7.md):
        # a text column's four whole-table measures and its sampled text-shape measures (text_shape.py). NULL = not
        # measured (a row profiled before the columns existed, or a column whose statement did not run), never 0; a
        # column read on a sample also carries `sample_ratio`.
        ("database_value_profiles", "distinct_std_value_ct", "BIGINT"),
        ("database_value_profiles", "min_text", "TEXT"),
        ("database_value_profiles", "max_text", "TEXT"),
        ("database_value_profiles", "sample_value_ct", "BIGINT"),
        ("database_value_profiles", "sample_pattern_value_ct", "BIGINT"),
        ("database_value_profiles", "lead_space_ct", "BIGINT"),
        ("database_value_profiles", "quoted_value_ct", "BIGINT"),
        ("database_value_profiles", "includes_digit_ct", "BIGINT"),
        ("database_value_profiles", "upper_case_ct", "BIGINT"),
        ("database_value_profiles", "lower_case_ct", "BIGINT"),
        ("database_value_profiles", "non_alpha_ct", "BIGINT"),
        ("database_value_profiles", "non_printing_ct", "BIGINT"),
        ("database_value_profiles", "numeric_ct", "BIGINT"),
        ("database_value_profiles", "date_ct", "BIGINT"),
        ("database_value_profiles", "embedded_space_ct", "BIGINT"),
        ("database_value_profiles", "avg_embedded_spaces", "DOUBLE PRECISION"),
        ("database_value_profiles", "std_pattern_match", "TEXT"),
        ("database_value_profiles", "distinct_pattern_ct", "BIGINT"),
        ("database_value_profiles", "frequent_patterns", "TEXT"),
        # Q4 port order step 8 (DESIGN-QUALITY-STEP-8-HASHES-AND-FREQUENT-VALUES.md; DDL record docs/ddl-value-profile-step8.md): value hashes,
        # taken only when asked (off by default). Exact decimal text, NULL = not taken or not measured, never 0.
        ("database_value_profiles", "multiset_hash", "TEXT"),
        ("database_value_profiles", "epoch_sum", "TEXT"),
        ("database_value_profiles", "keyed_hash", "TEXT"),
        ("database_value_profiles", "key_column_name", "TEXT"),
        ("database_value_profiles", "hash_state", "TEXT"),
        # Port step 8b: frequency analysis (frequent_values.py); the values themselves are in the child table
        # database_value_profile_frequent_values. NULL = not eligible, not asked, or a row from before.
        ("database_value_profiles", "distinct_value_hash", "TEXT"),
        ("database_value_profiles", "frequency_state", "TEXT"),
        ("database_quality_results", "measure_text", "TEXT"),
    )

    def _migrate_value_profile_columns(self) -> None:
        """The same shape as `_migrate_artifact_columns`: additive, nullable, no default, each in its own short
        transaction with a bounded lock wait, IF NOT EXISTS on Postgres."""
        for table, column, sql_type in self.VALUE_PROFILE_COLUMNS:
            with self._conn() as conn:
                self._add_nullable_text_column(conn, table, column, self._get_table_columns(conn, table), sql_type)

    #: Files build step 6 (fs_activity, F8; DDL record docs/ddl-walk-files-accessed-at.md): each walked file's last
    #: access time as the walk's stat read it, BEFORE the walk opened the file to hash it. NULL = walked before the
    #: column existed: "access time not recorded on this walk", never "never accessed".
    WALK_FILE_COLUMNS = (("filesystem_walk_files", "accessed_at"),)

    def _migrate_walk_file_columns(self) -> None:
        """The same shape as `_migrate_artifact_columns`: additive, nullable TEXT, no default, each in its own short
        transaction with a bounded lock wait, IF NOT EXISTS on Postgres."""
        for table, column in self.WALK_FILE_COLUMNS:
            with self._conn() as conn:
                self._add_nullable_text_column(conn, table, column, self._get_table_columns(conn, table))

    #: The kinds the F56 backfill marks creator-only: exactly the pre-F56 `PRIVATE_CLASSIFICATIONS`, so nothing
    #: changes on day one. Frozen here rather than read from `DEFAULT_VISIBILITY_BY_KIND`: the backfill states what
    #: WAS true of the existing rows, and a later change to the defaults must not change what it would write.
    _VISIBILITY_BACKFILL_KINDS = ("PersonalProject", "Experiment")

    def _migrate_investigation_visibility(self) -> None:
        """F56 (docs/ddl-investigation-visibility.md): `investigations.visibility TEXT NOT NULL DEFAULT 'shared'`,
        then the rows whose kind made them private before F56 are set creator-only, IN THE SAME transaction — so
        the column is never observed with those rows reading shared. Runs only when the column is missing: the
        backfill is a one-time statement of the old rule, never re-applied (it would undo a person's later choice
        to share a PersonalProject). A fresh registry gets the column from CREATE TABLE and has no rows.

        Postgres 11+: a constant default is catalog-only, no table rewrite; ACCESS EXCLUSIVE on `investigations`
        for the ALTER and the UPDATE, bounded by the 10 s lock_timeout."""
        with self._conn() as conn:
            if "visibility" in self._get_table_columns(conn, "investigations"):
                return
            if not self._get_table_columns(conn, "investigations"):
                return
            if conn.is_postgres:
                conn.execute(f"SET LOCAL lock_timeout = '{self._DDL_LOCK_TIMEOUT}'")
            try:
                conn.execute("ALTER TABLE investigations ADD COLUMN IF NOT EXISTS visibility TEXT NOT NULL "
                             "DEFAULT 'shared'" if conn.is_postgres else
                             "ALTER TABLE investigations ADD COLUMN visibility TEXT NOT NULL DEFAULT 'shared'")
            except Exception as exc:
                if getattr(exc, "pgcode", None) == "55P03" or "lock timeout" in str(exc).lower():
                    raise RuntimeError(
                        "Could not add investigations.visibility: another process holds a lock on investigations; "
                        "stop other Resource Explorer processes and restart.") from exc
                raise
            placeholders = ",".join("?" * len(self._VISIBILITY_BACKFILL_KINDS))
            conn.execute(
                f"UPDATE investigations SET visibility = ? WHERE project_classification IN ({placeholders})",
                (self.VISIBILITY_CREATOR_ONLY, *self._VISIBILITY_BACKFILL_KINDS))

    #: Closed-loop step 2 (BRIEF-CLOSED-LOOP-STEP2-ROUTING.md §5; DDL record docs/ddl-feedback-routes.md): where each
    #: diagnosis of a rated answer was routed. One row per (item, cause); the key is what makes Save idempotent.
    FEEDBACK_ROUTES_DDL = (
        "CREATE TABLE IF NOT EXISTS feedback_routes ("
        " item_id TEXT NOT NULL,"
        " cause TEXT NOT NULL,"
        " consumer TEXT NOT NULL DEFAULT '',"
        " target TEXT NOT NULL DEFAULT '',"
        " reason TEXT NOT NULL DEFAULT '',"
        " routed_at TEXT NOT NULL,"
        " routed_by TEXT NOT NULL DEFAULT '',"
        " PRIMARY KEY (item_id, cause))"
    )

    def _migrate_feedback_routes_table(self) -> None:
        """Closed-loop step 2a (docs/ddl-feedback-routes.md): one new table, `CREATE TABLE IF NOT EXISTS` in its own
        short transaction. Nothing existing is altered."""
        with self._conn() as conn:
            conn.execute(self.FEEDBACK_ROUTES_DDL)

    #: Closed-loop step 2b (BRIEF-CLOSED-LOOP-STEP2-ROUTING.md §3; DDL record docs/ddl-feedback-rfas.md): the one RFA
    #: raised per question, cause and entity. The key is what keeps two Saves on one question to one RFA.
    FEEDBACK_RFAS_DDL = (
        "CREATE TABLE IF NOT EXISTS feedback_rfas ("
        " question_key TEXT NOT NULL,"
        " cause TEXT NOT NULL,"
        " entity_type TEXT NOT NULL,"
        " entity_slug TEXT NOT NULL,"
        " rfa_id TEXT NOT NULL DEFAULT '',"
        " created_at TEXT NOT NULL,"
        " PRIMARY KEY (question_key, cause, entity_type, entity_slug))"
    )

    def _migrate_feedback_rfas_table(self) -> None:
        """Closed-loop step 2b (docs/ddl-feedback-rfas.md): one new table, `CREATE TABLE IF NOT EXISTS` in its own
        short transaction. Nothing existing is altered."""
        with self._conn() as conn:
            conn.execute(self.FEEDBACK_RFAS_DDL)

    #: TR-21 (Architect ruling 2026-11-15; DDL record docs/ddl-flow-run-results.md): a dispatched step's OUTPUT, one row
    #: per Prefect flow run, written by the flow on the worker before it returns and read by RE by flow_run_id only.
    #: `output` is TEXT holding JSON, like every other JSON column here (one DDL for SQLite and Postgres; see
    #: step_runs' note), not jsonb.
    FLOW_RUN_RESULTS_DDL = (
        "CREATE TABLE IF NOT EXISTS flow_run_results ("
        " flow_run_id TEXT PRIMARY KEY,"
        " entity_type TEXT NOT NULL,"
        " slug TEXT NOT NULL,"
        " step_key TEXT NOT NULL,"
        " step_run_id INTEGER,"
        " output TEXT NOT NULL,"
        " norm_hash TEXT NOT NULL,"
        " written_at TEXT NOT NULL)"
    )
    #: Rows older than this are pruned by `prune_flow_run_results` (the Architect's default; change it only on the
    #: project owner's word).
    FLOW_RUN_RESULTS_KEEP_DAYS = 30

    def _migrate_flow_run_results_table(self) -> None:
        """TR-21 (docs/ddl-flow-run-results.md): one new table, `CREATE TABLE IF NOT EXISTS` in its own short
        transaction. Nothing existing is altered."""
        with self._conn() as conn:
            conn.execute(self.FLOW_RUN_RESULTS_DDL)

    def write_flow_run_result(self, flow_run_id: str, *, entity_type: str, slug: str, step_key: str,
                              step_run_id: int | None, output_json: str, norm_hash: str) -> bool:
        """Keep a flow run's output. True when this call wrote the row. Never overwrites: a second write for the same
        flow run is a no-op, and one that carries a DIFFERENT norm_hash is logged as an error (TR-21)."""
        if not flow_run_id:
            raise ValueError("a flow run result needs its flow_run_id")
        now = datetime.now(UTC).isoformat(timespec="microseconds")
        with self._conn() as conn:
            made = conn.execute(
                "INSERT INTO flow_run_results (flow_run_id, entity_type, slug, step_key, step_run_id, output, "
                "norm_hash, written_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (flow_run_id) DO NOTHING",
                (flow_run_id, entity_type, slug, step_key, step_run_id, output_json, norm_hash, now)).rowcount
            if made:
                return True
            row = conn.execute("SELECT norm_hash FROM flow_run_results WHERE flow_run_id = ?",
                               (flow_run_id,)).fetchone()
        if row is not None and row["norm_hash"] != norm_hash:
            log.error("flow_run_results: a second result for flow run %s with a different norm_hash (%s, kept %s) "
                      "was refused; the first is kept", flow_run_id, norm_hash, row["norm_hash"])
        return False

    def read_flow_run_result(self, flow_run_id: str) -> dict | None:
        """The output row a flow run wrote, by flow_run_id only, or None. `output` is decoded."""
        if not flow_run_id:
            return None
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM flow_run_results WHERE flow_run_id = ?", (flow_run_id,)).fetchone()
        if row is None:
            return None
        record = dict(row)
        record["output"] = json.loads(record["output"]) if record.get("output") else {}
        return record

    def prune_flow_run_results(self, keep_days: int | None = None, *, now: datetime | None = None) -> int:
        """Delete flow run results older than `keep_days` (default FLOW_RUN_RESULTS_KEEP_DAYS). Returns the count."""
        days = self.FLOW_RUN_RESULTS_KEEP_DAYS if keep_days is None else keep_days
        cutoff = ((now or datetime.now(UTC)) - timedelta(days=days)).isoformat(timespec="microseconds")
        with self._conn() as conn:
            return int(conn.execute("DELETE FROM flow_run_results WHERE written_at < ?", (cutoff,)).rowcount or 0)

    def step_run_ids_for_flow_run(self, flow_run_id: str) -> list[dict]:
        """The step_runs rows carrying this flow run id (id, step_key, executor, demanded_by), oldest first."""
        if not flow_run_id:
            return []
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, step_key, executor, demanded_by FROM step_runs WHERE flow_run_id = ? ORDER BY id",
                (flow_run_id,)).fetchall()
        return [dict(r) for r in rows]

    def claim_feedback_rfa(self, question_key: str, cause: str, entity_type: str, entity_slug: str) -> bool:
        """Claim the one RFA for (question, cause, entity) before raising it. True when this call made the row;
        False when it exists, raised by an earlier Save or one running at the same moment."""
        now = datetime.now(UTC).isoformat(timespec="microseconds")
        with self._conn() as conn:
            made = conn.execute(
                "INSERT INTO feedback_rfas (question_key, cause, entity_type, entity_slug, rfa_id, created_at) "
                "VALUES (?, ?, ?, ?, 'pending', ?) "
                "ON CONFLICT (question_key, cause, entity_type, entity_slug) DO NOTHING",
                (question_key, cause, entity_type, entity_slug, now)).rowcount
        return bool(made)

    def set_feedback_rfa(self, question_key: str, cause: str, entity_type: str, entity_slug: str,
                         rfa_id: str) -> None:
        with self._conn() as conn:
            conn.execute("UPDATE feedback_rfas SET rfa_id = ? WHERE question_key = ? AND cause = ? "
                         "AND entity_type = ? AND entity_slug = ?",
                         (rfa_id, question_key, cause, entity_type, entity_slug))

    def release_feedback_rfa(self, question_key: str, cause: str, entity_type: str, entity_slug: str) -> None:
        """Drop a claim whose RFA could not be written, so the next Save raises it."""
        with self._conn() as conn:
            conn.execute("DELETE FROM feedback_rfas WHERE question_key = ? AND cause = ? AND entity_type = ? "
                         "AND entity_slug = ? AND rfa_id = 'pending'",
                         (question_key, cause, entity_type, entity_slug))

    def get_feedback_rfa(self, question_key: str, cause: str, entity_type: str, entity_slug: str) -> str:
        """The RFA's activity id, 'pending' while it is being raised, or "" when there is none."""
        with self._conn() as conn:
            row = conn.execute("SELECT rfa_id FROM feedback_rfas WHERE question_key = ? AND cause = ? "
                               "AND entity_type = ? AND entity_slug = ?",
                               (question_key, cause, entity_type, entity_slug)).fetchone()
        return row["rfa_id"] if row else ""

    def add_activity_item(self, entry_id: str, item: dict) -> bool:
        """Append one structured pointer to an activity entry's `items` (an RFA that another answer joins). Returns
        False when the entry is gone. An item already there is not added twice.

        One transaction, and on Postgres the row is locked (`SELECT ... FOR UPDATE`, as `record_compile` does), so two
        answers joining the same RFA at once both land: a pointer that silently vanished would be an absence nobody
        could see (the architect's read-back of 4b522bc5). SQLite has no row lock; there, two joins at the same instant
        can still race, which only a test or a one-box dev registry would meet."""
        with self._conn() as conn:
            row = conn.execute("SELECT items_json FROM activity_log WHERE id = ?"
                               + (" FOR UPDATE" if conn.is_postgres else ""), (entry_id,)).fetchone()
            if not row:
                return False
            items = json.loads(row["items_json"] or "[]")
            if item not in items:
                items.append(item)
                conn.execute("UPDATE activity_log SET items_json = ? WHERE id = ?", (json.dumps(items), entry_id))
        return True

    def claim_feedback_route(self, item_id: str, cause: str, routed_by: str = "") -> bool:
        """Claim the route of one diagnosis before routing it. True when this call made the row; False when the
        (item, cause) was routed already, by an earlier Save or by a Save running at the same moment. The insert
        is the lock: a second Save cannot pass this point for the same pair."""
        # Microseconds, so routes saved within one second still list in the order they were made.
        now = datetime.now(UTC).isoformat(timespec="microseconds")
        with self._conn() as conn:
            made = conn.execute(
                "INSERT INTO feedback_routes (item_id, cause, consumer, routed_at, routed_by) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT (item_id, cause) DO NOTHING",
                (item_id, cause, "pending", now, routed_by)).rowcount
        return bool(made)

    def finish_feedback_route(self, item_id: str, cause: str, consumer: str, target: str = "",
                              reason: str = "") -> None:
        """Record what a claimed route did: the consumer (`gap`, `rfa`, `automate`, `none`), its target id, and,
        when nothing was routed, why."""
        with self._conn() as conn:
            conn.execute("UPDATE feedback_routes SET consumer = ?, target = ?, reason = ? "
                         "WHERE item_id = ? AND cause = ?", (consumer, target, reason, item_id, cause))

    def release_feedback_route(self, item_id: str, cause: str) -> None:
        """Drop a claimed route that failed for a passing reason (a registry error), so the next Save tries again.
        A route that could not be made for a lasting reason is finished as `none` instead, and stays."""
        with self._conn() as conn:
            conn.execute("DELETE FROM feedback_routes WHERE item_id = ? AND cause = ? AND consumer = 'pending'",
                         (item_id, cause))

    def drop_feedback_route(self, item_id: str, cause: str) -> int:
        """Remove one finished route so it can be routed again: an admin's explicit re-route (the architect's P2 on
        6c050de2). Never called by a Save, which leaves a finished route standing."""
        with self._conn() as conn:
            return conn.execute("DELETE FROM feedback_routes WHERE item_id = ? AND cause = ? AND consumer <> 'pending'",
                                (item_id, cause)).rowcount or 0

    def get_feedback_route(self, item_id: str, cause: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute("SELECT item_id, cause, consumer, target, reason, routed_at, routed_by "
                               "FROM feedback_routes WHERE item_id = ? AND cause = ?", (item_id, cause)).fetchone()
        return dict(row) if row else None

    def list_feedback_routes(self, item_ids: list[str]) -> dict[str, list[dict]]:
        """Every route of each item, oldest first: {item_id: [route, ...]}. Items with none are absent."""
        ids = [i for i in dict.fromkeys(item_ids) if i]
        if not ids:
            return {}
        out: dict[str, list[dict]] = {}
        with self._conn() as conn:
            for start in range(0, len(ids), 500):
                chunk = ids[start:start + 500]
                rows = conn.execute(
                    "SELECT item_id, cause, consumer, target, reason, routed_at, routed_by FROM feedback_routes "
                    f"WHERE item_id IN ({', '.join('?' * len(chunk))}) ORDER BY routed_at, cause", tuple(chunk)
                ).fetchall()
                for r in rows:
                    out.setdefault(r["item_id"], []).append(dict(r))
        return out

    def delete_feedback_routes(self, item_id: str) -> int:
        """Forget every route of one item, for when the item itself is deleted (the architect's A2). The gaps and
        RFAs a route made are left: they are work in their own right, and they say "feedback item deleted"."""
        with self._conn() as conn:
            return conn.execute("DELETE FROM feedback_routes WHERE item_id = ?", (item_id,)).rowcount or 0

    def set_gap_evidence(self, gap_id: int, evidence: dict) -> None:
        """Replace one gap's evidence WITHOUT counting a sighting. `upsert_gap` bumps `last_seen_at`, which is the
        count a curator acts on; linking a gap to another one is not a new sighting of it."""
        with self._conn() as conn:
            conn.execute("UPDATE analysis_gaps SET evidence_json = ? WHERE id = ?",
                         (json.dumps(evidence) if evidence else None, gap_id))

    def _migrate_file_systems_key_tail(self) -> None:
        """W42 (docs/ddl-file-systems-key-tail.md): `file_systems.access_key_id` keeps only the key id's last four
        characters as `…XXXX` (`reach_mechanisms.s3.key_tail`); the whole id never lands in the shared registry (the
        secret already does not). One UPDATE, idempotent: a row already holding a tail (starts with "…") or nothing is
        left alone; an id of four characters or fewer (not a real key id) is cleared rather than kept whole. The reach
        line already printed "key …XXXX (<ref>)" from the tail, so nothing a person reads changes. No DDL: a data
        migration in its own short transaction, run on every init (the WHERE makes a second run a no-op)."""
        with self._conn() as conn:
            if "access_key_id" not in self._get_table_columns(conn, "file_systems"):
                return
            if conn.is_postgres:
                conn.execute(f"SET LOCAL lock_timeout = '{self._DDL_LOCK_TIMEOUT}'")
            conn.execute(
                "UPDATE file_systems SET access_key_id = CASE WHEN length(access_key_id) > 4 "
                "THEN '…' || substr(access_key_id, length(access_key_id) - 3) ELSE '' END "
                "WHERE access_key_id <> '' AND access_key_id NOT LIKE '…%'")

    def _migrate_open_data_tables(self) -> None:
        """Open data OD1 (docs/ddl-open-data-od1.md): three new tables, each `CREATE TABLE IF NOT EXISTS` in its own
        short transaction. Nothing existing is altered, so no lock on a table another process is using is taken."""
        from datetime import datetime, timezone

        from resource_explorer.open_data.schema import (
            ADD_REPO_SLUG_COLUMN, REPOSITORY_API_KIND, REPOSITORY_PORTAL_ROW, REPOSITORY_PORTAL_SLUG, STATEMENTS)

        for statement in STATEMENTS:
            with self._conn() as conn:
                conn.execute(statement)
        # open_data.repo_slug (docs/ddl-open-data-repo-slug.md): the one existing table this slice alters. Nullable with
        # a constant default, so no row is rewritten; IF NOT EXISTS on Postgres, a bounded lock wait, as the other
        # additive columns here.
        with self._conn() as conn:
            if "repo_slug" not in self._get_table_columns(conn, "open_data"):
                if conn.is_postgres:
                    conn.execute(f"SET LOCAL lock_timeout = '{self._DDL_LOCK_TIMEOUT}'")
                    conn.execute(ADD_REPO_SLUG_COLUMN.replace("ADD COLUMN", "ADD COLUMN IF NOT EXISTS"))
                else:
                    conn.execute(ADD_REPO_SLUG_COLUMN)
        with self._conn() as conn:
            conn.execute(REPOSITORY_PORTAL_ROW, (REPOSITORY_PORTAL_SLUG, REPOSITORY_API_KIND,
                                                 datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                                 REPOSITORY_PORTAL_SLUG))

    # ── the run queue ─────────────────────────────────────────────────────────
    #
    # Row-level SQL only. The claim loop, the heartbeat and the dispatch to a
    # workflow function live in resource_explorer/run_queue.py — the same split
    # egeria_outbox.py keeps from claim_due_outbox_elements() above.

    #: Every state a `runs` row can be in. queued -> claimed -> running ->
    #: (succeeded | failed | cancelled). `claimed` and `running` are separate on
    #: purpose: a claim is taken in one transaction and the work starts after
    #: it, so a row stuck in `claimed` says "a worker took this and died before
    #: it began", which is a different fact from "it died mid-run".
    RUN_STATES = ("queued", "claimed", "running", "succeeded", "failed", "cancelled")

    #: The kinds the queue knows how to execute. Not a foreign key to anything —
    #: run_queue.py's dispatch table is the real registry of handlers, and a row
    #: whose kind has no handler fails loudly rather than sitting queued for ever.
    RUN_KINDS = (
        "analysis_run",
        "database_analysis_run",
        # One file system Analytic Library step (Files build step 6), run by run_queue._handle_filesystem_analysis_run.
        "filesystem_analysis_run",
        # One slow file system press (Survey, Measure beside, Read narrative files, Profile data files, Match data classes), TR-71 T71-1: run
        # by run_queue._handle_filesystem_press_run (filesystem_press.py). Only when the press body says `queued`.
        "filesystem_press_run",
        # A database's multi-step press on Start (its quick overview, Match data classes) as ONE run, its steps in turn
        # (T71-1 server chain runs): run by run_queue._handle_database_chain_run (database_chain.py).
        "database_chain_run",
        # A repository's one Publish (report, then the curate commit, then the architecture publish) as ONE run, its
        # parts in strict order (T71-6 S3b): run by run_queue._handle_repo_publish_chain (repo_publish_chain.py).
        "repo_publish_chain",
        # One analysis of one open data dataset (TR-54 B1), run by run_queue._handle_open_data_analysis_run. Stored, never published.
        "open_data_analysis_run",
        "survey_definition_run",
        "scouting_scan",
        "stage_batch",
        "discovery_expand",
        "curate_commit",
        "materialize_components",
        "publish_architecture",
        "catalogue_commit",
        # An Egeria engine action RE claimed as an engine host (engine_host.py). Run by
        # run_queue._handle_engine_action (E4 of DESIGN-RE-ENGINE-HOST-BY-EQUIVALENCE §5.1); never cancellable
        # from RE (run_queue.UNCANCELLABLE_KINDS).
        "engine_action",
        # A repository's first index for chat, queued by a person's yes (first_index.py, run by
        # run_queue._handle_first_index). Not a survey step: a refresh cannot make a first index.
        "first_index",
        # Rebuilding a repository's chat index from scratch, alongside the live one (reindex.py, R1b).
        "reindex",
    )

    #: States that occupy a user's one fairness slot.
    _RUN_ACTIVE_STATES = ("claimed", "running")

    def enqueue_run(
        self,
        kind: str,
        target: dict | None = None,
        *,
        requested_by: str = "",
        result_ref: str = "",
        run_id: str | None = None,
        now: str | None = None,
    ) -> str:
        """Add one unit of work to the queue and return its id.

        `requested_by` is the user id the run is attributed to. Since RE
        adopted trellis-auth (2026-09-04, plan §4) it is a real signed-in user
        id on every person-initiated path — `run_queue.requested_by()` reads
        it from the request/CLI caller. `""` now means the worker role's own
        service-account work (bootstrap heal, resync, outbox drain), which is
        the one bucket claim_next_run() exempts from per-user fairness.
        """
        if kind not in self.RUN_KINDS:
            raise ValueError(f"unknown run kind {kind!r} — expected one of {list(self.RUN_KINDS)}")
        run_id = run_id or str(uuid.uuid4())
        now = now or datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO runs (id, kind, target, requested_by, state,
                                     enqueued_at, result_ref)
                   VALUES (?, ?, ?, ?, 'queued', ?, ?)""",
                (run_id, kind, json.dumps(target or {}), requested_by, now, result_ref),
            )
        return run_id

    #: SQLite has no advisory lock; its check-and-insert is serialised in-process instead (tests, a dev box).
    _enqueue_once_lock = threading.Lock()

    def enqueue_run_once(
        self,
        kind: str,
        target: dict,
        *,
        lock_key: str,
        same: "Callable[[dict], bool]",
        stale_before: str,
        idempotency_key: str = "",
        before_insert: "Callable[[], str] | None" = None,
        requested_by: str = "",
        run_id: str | None = None,
        now: str | None = None,
    ) -> dict:
        """Enqueue one `kind` row unless the same work is already in flight (TR-1, ruling 2026-11-13).

        **In flight** = a `kind` row in queued, claimed or running whose decoded target `same()` accepts. A
        claimed or running row whose last sign of life (`heartbeat_at`, else `claimed_at`) is older than
        `stale_before` does NOT count: a worker that died must not lock the resource out. It is returned in
        `stale` so the caller can say so and point to the reconciler.

        **Atomic.** On Postgres the check and the insert share one transaction behind
        `pg_advisory_xact_lock(hashtext(lock_key))`, so two requests in the same millisecond cannot both pass;
        on SQLite an in-process lock does the same. No DDL: a unique partial index would be cleaner but is DDL
        on a shared table and needs the owner's word.

        `before_insert` runs only when the row will be inserted, under the lock, and returns the `result_ref`
        (the route's activity entry), so a refused request leaves no 'running' activity entry behind.

        Returns `{"created": True, "run_id", "result_ref"}`; or, when one is in flight, `{"created": False,
        "existing": <row>, "coalesced": bool}`, where `coalesced` is True only when the in-flight row was queued
        with the same non-empty `idempotency_key` (a true retry of the same press). Either way `stale` lists the
        rows that were ignored as stale.
        """
        if kind not in self.RUN_KINDS:
            raise ValueError(f"unknown run kind {kind!r} — expected one of {list(self.RUN_KINDS)}")
        run_id = run_id or str(uuid.uuid4())
        now = now or datetime.now(timezone.utc).isoformat()
        target = dict(target or {})
        if idempotency_key:
            target["idempotency_key"] = idempotency_key
        sqlite_lock = None if self.database_url.startswith("postgresql") else self._enqueue_once_lock
        if sqlite_lock is not None:
            sqlite_lock.acquire()
        try:
            with self._conn() as conn:
                if getattr(conn, "is_postgres", False):
                    conn.execute("SELECT pg_advisory_xact_lock(hashtext(?))", (lock_key,))
                rows = [dict(r) for r in conn.execute(
                    "SELECT id, kind, target, requested_by, state, claimed_by, enqueued_at, claimed_at, "
                    "heartbeat_at, result_ref FROM runs WHERE kind = ? AND state IN ('queued', 'claimed', 'running') "
                    "ORDER BY enqueued_at",
                    (kind,),
                ).fetchall()]
                live, stale = [], []
                for row in rows:
                    try:
                        row_target = json.loads(row.get("target") or "{}")
                    except (TypeError, ValueError):
                        continue
                    if not isinstance(row_target, dict) or not same(row_target):
                        continue
                    row["target_decoded"] = row_target
                    alive_at = row.get("heartbeat_at") or row.get("claimed_at") or ""
                    if row["state"] != "queued" and alive_at and alive_at < stale_before:
                        stale.append(row)
                    else:
                        live.append(row)
                if live:
                    existing = live[0]
                    coalesced = bool(idempotency_key) and (
                        existing["target_decoded"].get("idempotency_key") == idempotency_key)
                    return {"created": False, "existing": existing, "coalesced": coalesced, "stale": stale}
                result_ref = before_insert() if before_insert else ""
                try:
                    conn.execute(
                        """INSERT INTO runs (id, kind, target, requested_by, state,
                                             enqueued_at, result_ref)
                           VALUES (?, ?, ?, ?, 'queued', ?, ?)""",
                        (run_id, kind, json.dumps(target), requested_by, now, result_ref),
                    )
                except Exception as exc:
                    # The activity entry was opened for a run that now never exists: close it, or it is the TR-2
                    # phantom by another road (read-back advisory b). Its own connection: this transaction failed.
                    if result_ref:
                        try:
                            self.close_activity_if_running(
                                result_ref, "error", f"The run could not be queued, so nothing ran: {type(exc).__name__}.")
                        except Exception as close_exc:  # noqa: BLE001 - the original failure is the one raised
                            # Not swallowed: the raised error says the entry may still read 'running'.
                            exc.add_note(f"activity {result_ref} could not be closed after the failed enqueue "
                                         f"({type(close_exc).__name__}: {close_exc}); it may still read 'running'")
                            log.exception("could not close activity %s after a failed enqueue", result_ref)
                    raise
            return {"created": True, "run_id": run_id, "result_ref": result_ref, "stale": stale}
        finally:
            if sqlite_lock is not None:
                sqlite_lock.release()

    def claim_next_run(
        self,
        claimed_by: str,
        runner: dict | None = None,
        *,
        kinds: "list[str] | None" = None,
        engine_request_types: "Collection[str] | None" = None,
        now: str | None = None,
    ) -> dict | None:
        """Take the oldest queued row this worker is allowed to run, or None.

        **Engine actions this worker can run.** With `engine_request_types` given, an `engine_action` row is
        taken only when its target's `request_type` is one of them (the worker's own
        `engine_host.supported_request_types()`): a worker without an Analytic Library step's package leaves
        that row queued for a worker that has it, rather than claiming it and failing the action closed. A text
        prefilter on the target JSON narrows the candidates; the parsed target's TOP-LEVEL `request_type` then
        decides (a supported type mentioned inside `request_parameters`, which the requester controls, never
        makes a row claimable).

        **Concurrency.** Select-and-mark happen in one transaction, and on
        Postgres the SELECT carries `FOR UPDATE SKIP LOCKED` so a second
        claimer skips the row a first claimer has locked instead of blocking
        on it and then claiming it a moment later. Exactly the shape
        claim_due_outbox_elements() uses, and for the same reason: SQLite has
        neither clause but serialises writers itself, so the transaction alone
        is enough there.

        **Per-user fairness.** A user with a run already `claimed` or `running`
        does not get a second one; their next row waits.

        The rule is scoped to a NON-EMPTY `requested_by`, and **as of
        2026-09-04 that exemption finally means what it was written to mean.**
        Before trellis-auth landed, every row was attributed to `""`, so the
        exemption covered the entire queue and the fairness rule was inert —
        applying it to that bucket would have collapsed the queue to one run at
        a time for everybody, a visible regression against per-route threads.
        Now `run_queue.requested_by()` returns the signed-in user, so the rule
        applies to real people and `""` is left holding only what it should:
        **the worker's own service-account runs.** No change was needed here
        the moment real ids appeared, which is what the hook was for.
        """
        now = now or datetime.now(timezone.utc).isoformat()
        sql = (
            "SELECT r.id FROM runs r WHERE r.state = 'queued' "
            # NOT EXISTS rather than a join: Postgres refuses FOR UPDATE over
            # the nullable side of an outer join (the same trap
            # claim_due_outbox_elements documents), and this has to keep
            # working against the real backend, not only against SQLite.
            "  AND (r.requested_by = '' OR NOT EXISTS ("
            "        SELECT 1 FROM runs busy WHERE busy.requested_by = r.requested_by "
            f"        AND busy.state IN ({','.join('?' * len(self._RUN_ACTIVE_STATES))}))) "
        )
        params: list = list(self._RUN_ACTIVE_STATES)
        if kinds:
            sql += f"  AND r.kind IN ({','.join('?' * len(kinds))}) "
            params.extend(kinds)
        types: set[str] | None = None
        if engine_request_types is not None:
            types = set(engine_request_types)
            runnable = " OR ".join("r.target LIKE ?" for _ in sorted(types)) or "1 = 0"
            sql += f"  AND (r.kind <> 'engine_action' OR ({runnable})) "
            params.extend(f'%"request_type": {json.dumps(t)}%' for t in sorted(types))
        # With the request-type prefilter, a few candidates are read and the first exact one is taken.
        sql = sql.replace("SELECT r.id FROM", "SELECT r.id, r.kind, r.target FROM", 1)
        sql += f"ORDER BY r.enqueued_at ASC, r.id ASC LIMIT {self._CLAIM_CANDIDATES}"

        with self._conn() as conn:
            # NOT `FOR UPDATE SKIP LOCKED` on this candidate scan: a locking SELECT with LIMIT locks EVERY candidate
            # row it returns (up to `_CLAIM_CANDIDATES`), so a first claimer would hold all of them until it commits
            # and a second claimer would skip them all and get nothing. The lock is taken below, on the ONE row chosen.
            run_id = None
            alive_cache: dict = {}
            for row in conn.execute(sql, tuple(params)).fetchall():
                if types is not None and row["kind"] == "engine_action" \
                        and _target_request_type(row["target"]) not in types:
                    continue
                # Claim affinity: a pressed run holds its presser's session in ONE process's memory; any other live
                # process leaves the row for that holder (a dead holder's row is anyone's: it ends "sign-in expired").
                from resource_explorer import presser_hold

                if not presser_hold.claimable_by(_target_held_by(row["target"]), runner, alive_cache=alive_cache):
                    continue
                if conn.is_postgres and conn.execute(
                        "SELECT id FROM runs WHERE id = ? AND state = 'queued' FOR UPDATE SKIP LOCKED",
                        (row["id"],)).fetchone() is None:
                    continue        # locked by another claimer, or no longer queued: skip it, try the next candidate
                run_id = row["id"]
                break
            if run_id is None:
                return None
            cur = conn.execute(
                """UPDATE runs SET state='claimed', claimed_by=?, runner=?,
                                   claimed_at=?, heartbeat_at=?
                   WHERE id = ? AND state = 'queued'""",
                (claimed_by, json.dumps(runner or {}), now, now, run_id),
            )
            if getattr(cur, "rowcount", 1) == 0:
                return None         # another claimer took it between the select and the update (SQLite has no SKIP LOCKED)
            claimed = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        return dict(claimed) if claimed else None

    def mark_run_running(self, run_id: str, *, now: str | None = None) -> None:
        now = now or datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            conn.execute(
                "UPDATE runs SET state='running', started_at=?, heartbeat_at=? WHERE id=?",
                (now, now, run_id),
            )

    def heartbeat_run(self, run_id: str, *, now: str | None = None) -> bool:
        """Refresh a claimed/running row's heartbeat. False when the row is no
        longer active — which is how a heartbeat thread learns its run was
        reconciled or cancelled out from under it and stops."""
        now = now or datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            cur = conn.execute(
                f"UPDATE runs SET heartbeat_at=? WHERE id=? AND state IN "  # noqa: S608
                f"({','.join('?' * len(self._RUN_ACTIVE_STATES))})",
                (now, run_id, *self._RUN_ACTIVE_STATES),
            )
            return bool(getattr(cur, "rowcount", 0))

    def finish_run(
        self,
        run_id: str,
        state: str,
        *,
        error: str = "",
        result_ref: str | None = None,
        now: str | None = None,
    ) -> None:
        """Write a terminal state. `result_ref` is left alone when not given —
        the enqueueing route usually set it already."""
        if state not in ("succeeded", "failed", "cancelled"):
            raise ValueError(f"{state!r} is not a terminal run state")
        now = now or datetime.now(timezone.utc).isoformat()
        from resource_explorer.secret_redaction import scrub_text

        error = scrub_text(error)           # the stored run error is shown to people; scrub by shape at the boundary
        sql = "UPDATE runs SET state=?, finished_at=?, error=?"
        params: list = [state, now, error]
        if result_ref is not None:
            sql += ", result_ref=?"
            params.append(result_ref)
        sql += " WHERE id=?"
        params.append(run_id)
        with self._conn() as conn:
            conn.execute(sql, tuple(params))

    def get_run(self, run_id: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        return dict(row) if row else None

    def list_runs(
        self,
        *,
        state: str | None = None,
        kind: str | None = None,
        requested_by: str | None = None,
        limit: int = 100,
    ) -> list[dict]:
        sql = "SELECT * FROM runs"
        clauses, params = [], []
        if state:
            clauses.append("state = ?")
            params.append(state)
        if kind:
            clauses.append("kind = ?")
            params.append(kind)
        if requested_by is not None:
            clauses.append("requested_by = ?")
            params.append(requested_by)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY enqueued_at DESC, id DESC LIMIT ?"
        params.append(limit)
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(sql, tuple(params)).fetchall()]

    #: How many prefiltered candidates `claim_next_run` reads when it must confirm an engine action's request type.
    _CLAIM_CANDIDATES = 25

    def fail_queued_run(self, run_id: str, error: str, *, now: str | None = None) -> bool:
        """Mark a row that has NOT been claimed yet `failed`, with `error`. False when it is no longer queued
        (a worker claimed it meanwhile). The engine host's bound on an engine action no worker here can run."""
        now = now or datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            cur = conn.execute("UPDATE runs SET state='failed', finished_at=?, error=? WHERE id=? AND state='queued'",
                               (now, error, run_id))
            return bool(getattr(cur, "rowcount", 0))

    def cancel_queued_run(self, run_id: str, *, now: str | None = None, by: str | None = None,
                          activity_status: str = "cancelled", activity_summary: str = "") -> bool:
        """Cancel a row that has NOT been claimed yet. Returns False otherwise.

        **The run's activity entry closes in the same transaction** (TR-2, 2026-11-15). The route that queued
        the run opened that entry as 'running' and handed it over as `result_ref`; only a worker closes it,
        and a cancelled row never reaches one. Before this, every cancel left its entry 'running' for ever:
        381 phantom running entries on hedwig after one flood was cancelled. The entry is closed as
        `activity_status` ('cancelled' by default) with who and when, and only if it is still 'running', so an
        entry something else already finalised is never overwritten. `by` defaults to the signed-in caller
        (`current_user_id()`). A caller with its own words (first-index withdraw) passes them.

        A claimed or running row is deliberately not cancellable here: it owns a
        real Python thread inside some worker process, and Python threads cannot
        be interrupted. Pretending otherwise would write `cancelled` over work
        that is still running and still writing findings — the same
        answer-shaped-non-answer `run_reconciler.py` exists to remove. If that
        worker dies, reconciliation resolves the row as failed with the reason;
        if it lives, the run finishes normally.

        A row of an uncancellable kind (`run_queue.UNCANCELLABLE_KINDS`: `engine_action`, and any held kind)
        is refused too (False), whatever its state: it stands for an Egeria engine action RE has already
        claimed, and cancelling it here would leave that action claimed with nothing to complete it. Refused
        HERE so every caller (web, CLI) gets it.
        """
        from resource_explorer.run_queue import UNCANCELLABLE_KINDS

        now = now or datetime.now(timezone.utc).isoformat()
        held = sorted(UNCANCELLABLE_KINDS)
        held_clause = f" AND kind NOT IN ({','.join('?' * len(held))})" if held else ""
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE runs SET state='cancelled', finished_at=?, "
                "error='cancelled before it was claimed' "
                "WHERE id=? AND state='queued'" + held_clause,
                (now, run_id, *held),
            )
            cancelled = bool(getattr(cur, "rowcount", 0))
            if cancelled:
                ref = conn.execute("SELECT result_ref FROM runs WHERE id=?", (run_id,)).fetchone()
                result_ref = (ref["result_ref"] if ref else "") or ""
                if result_ref:
                    who = current_user_id() if by is None else by
                    summary = activity_summary or (
                        f"Cancelled before it was claimed, by {who or 'the service account'} at {now}; "
                        "nothing ran.")
                    conn.execute(
                        "UPDATE activity_log SET status = ?, summary = ? WHERE id = ? AND status = 'running'",
                        (activity_status, summary, result_ref),
                    )
        if cancelled:
            # A pressed run cancelled before any worker claimed it: the presser's held session ends with it.
            from resource_explorer import presser_hold

            presser_hold.release(run_id)
        return cancelled

    def set_activity_runner(self, entry_id: str, runner: dict) -> None:
        """Merge `_runner` into an activity entry's `detail`, leaving the rest
        of it alone.

        Called when a queue worker actually starts the work, not when a route
        enqueued it. The distinction is the whole point: before the queue, the
        process that handled the request was the process that ran the survey, so
        recording the enqueuer's pid was recording the owner. Now they are
        different processes, and stamping the web server would make restarting
        the web server look like every in-flight run had been interrupted.

        A merge rather than an overwrite because `detail` already carries the
        run's own join keys (`analysis_id`, `survey_definition_ref`) that other
        readers depend on.
        """
        with self._conn() as conn:
            row = conn.execute(
                "SELECT detail FROM activity_log WHERE id = ?", (entry_id,)
            ).fetchone()
            if row is None:
                return
            try:
                detail = json.loads(row["detail"] or "{}") or {}
            except (TypeError, ValueError):
                # An unparseable detail is someone else's format, not ours to
                # replace — recording ownership must never destroy content.
                return
            if not isinstance(detail, dict):
                return
            detail["_runner"] = runner
            conn.execute(
                "UPDATE activity_log SET detail = ? WHERE id = ?",
                (json.dumps(detail), entry_id),
            )

    def stale_active_runs(self, cutoff_iso: str) -> list[dict]:
        """Claimed/running rows whose heartbeat is older than `cutoff_iso`.

        Candidates for reconciliation, not conclusions: whether each one is
        actually dead is decided by pid liveness in run_reconciler.py, never by
        the heartbeat alone. A worker paused by a slow Egeria call is late, not
        gone.
        """
        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM runs WHERE state IN "  # noqa: S608
                f"({','.join('?' * len(self._RUN_ACTIVE_STATES))}) "
                f"AND heartbeat_at <> '' AND heartbeat_at < ? "
                f"ORDER BY enqueued_at ASC",
                (*self._RUN_ACTIVE_STATES, cutoff_iso),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_survey_definition_guid(
        self, entity_type: str, entity_slug: str, technology_type: str
    ) -> dict | None:
        """Return the cached {process_guid, process_qualified_name, cached_at} for a
        resource + technology type, or None if nothing is cached yet."""
        entity_slug = self._normalize_slug(entity_slug)
        with self._conn() as conn:
            row = conn.execute(
                """SELECT process_guid, process_qualified_name, cached_at
                   FROM survey_definition_cache
                   WHERE entity_type = ? AND entity_slug = ? AND technology_type = ?""",
                (entity_type, entity_slug, technology_type),
            ).fetchone()
        if row is None:
            return None
        return {
            "process_guid": row["process_guid"],
            "process_qualified_name": row["process_qualified_name"],
            "cached_at": row["cached_at"],
        }

    def set_survey_definition_guid(
        self,
        entity_type: str,
        entity_slug: str,
        technology_type: str,
        process_guid: str,
        process_qualified_name: str = "",
    ) -> None:
        """Cache the resolved GovernanceActionProcess GUID for a resource + technology type."""
        entity_slug = self._normalize_slug(entity_slug)
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO survey_definition_cache
                       (entity_type, entity_slug, technology_type, process_guid,
                        process_qualified_name, cached_at)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(entity_type, entity_slug, technology_type) DO UPDATE SET
                       process_guid = excluded.process_guid,
                       process_qualified_name = excluded.process_qualified_name,
                       cached_at = excluded.cached_at""",
                (
                    entity_type,
                    entity_slug,
                    technology_type,
                    process_guid,
                    process_qualified_name,
                    datetime.utcnow().isoformat(),
                ),
            )

    def delete_survey_definition_guid(self, entity_type: str, entity_slug: str, technology_type: str) -> int:
        """Drop one cached Survey Definition GUID (it pointed at nothing in Egeria); the next resolve is cold."""
        entity_slug = self._normalize_slug(entity_slug)
        with self._conn() as conn:
            cur = conn.execute(
                "DELETE FROM survey_definition_cache WHERE entity_type = ? AND entity_slug = ? AND technology_type = ?",
                (entity_type, entity_slug, technology_type))
            return cur.rowcount or 0

    # ── generic runtime settings ("Discover repos to scout" plan, D1) ──────────

    def get_setting(self, key: str, default: str | None = None) -> str | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT value FROM app_settings WHERE key = ?", (key,)
            ).fetchone()
        return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO app_settings (key, value, updated_at)
                       VALUES (?, ?, ?)
                   ON CONFLICT(key) DO UPDATE SET
                       value = excluded.value,
                       updated_at = excluded.updated_at""",
                (key, value, datetime.utcnow().isoformat()),
            )

    def add_setting_once(self, key: str, value: str) -> None:
        """Insert a setting that must never be updated: raises if the key exists. Used where each entry is
        its own key (an append-only trail), so two writers can never lose each other's entry."""
        with self._conn() as conn:
            conn.execute("INSERT INTO app_settings (key, value, updated_at) VALUES (?, ?, ?)",
                         (key, value, datetime.utcnow().isoformat()))

    def take_claim(self, key: str, holder: str, *, stale_after_seconds: int = 900) -> bool:
        """Take a short-lived claim on `key`: True when THIS holder now holds it, False when another does.
        One `INSERT ... ON CONFLICT DO NOTHING` in `app_settings` decides it (rowcount 1 = taken), so two
        processes can never both win. A claim older than `stale_after_seconds` (a crashed holder) is cleared
        first. No new table."""
        now = datetime.utcnow()
        cutoff = (now - timedelta(seconds=stale_after_seconds)).isoformat()
        with self._conn() as conn:
            conn.execute("DELETE FROM app_settings WHERE key = ? AND updated_at < ?", (key, cutoff))
            cur = conn.execute(
                """INSERT INTO app_settings (key, value, updated_at) VALUES (?, ?, ?)
                   ON CONFLICT(key) DO NOTHING""", (key, holder, now.isoformat()))
            return bool(getattr(cur, "rowcount", 0) == 1)

    def refresh_claim(self, key: str, holder: str) -> bool:
        """Heartbeat: re-stamp a claim's `updated_at` (its lease clock) ONLY while this holder still holds it.
        True when the claim is still ours and was renewed; False when it is gone or another holder took it
        (the caller must then stop writing). The lease rule is unchanged: a claim whose stamp is older than
        `stale_after_seconds` is reclaimable by `take_claim`; a live holder simply keeps the stamp fresh."""
        with self._conn() as conn:
            cur = conn.execute("UPDATE app_settings SET updated_at = ? WHERE key = ? AND value = ?",
                               (datetime.utcnow().isoformat(), key, holder))
            return bool(getattr(cur, "rowcount", 0) == 1)

    def get_claim(self, key: str) -> tuple[str, str] | None:
        """(holder, taken_at ISO) of a live claim, or None. Read-only."""
        with self._conn() as conn:
            row = conn.execute("SELECT value, updated_at FROM app_settings WHERE key = ?", (key,)).fetchone()
        return (row["value"], row["updated_at"]) if row else None

    def release_claim(self, key: str, holder: str) -> None:
        """Release a claim, ONLY if this holder still holds it."""
        with self._conn() as conn:
            conn.execute("DELETE FROM app_settings WHERE key = ? AND value = ?", (key, holder))

    def list_settings_with_prefix(self, prefix: str) -> list[tuple[str, str]]:
        """[(key, value)] for every setting whose key starts with `prefix`, ordered by key."""
        like = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT key, value FROM app_settings WHERE key LIKE ? ESCAPE '\\' ORDER BY key", (like,)
            ).fetchall()
        # SQLite's LIKE ignores case; a key is case-sensitive, so the prefix is matched again exactly.
        return [(r["key"], r["value"]) for r in rows if r["key"].startswith(prefix)]

    # ── per-call Egeria timing ────────────────────────────────────────────

    def record_egeria_call_timing(
        self, call_name: str, kind: str, seconds: float, params: dict | None = None,
    ) -> None:
        """One row per Egeria API call actually made — `kind` is `"write"`
        or `"query"`, never conflated (owner's ruling, 2026-09-15: an
        insert/update and a lookup are different cost populations, and
        averaging them under one number hides both). `params` is whatever
        the caller considers cost-relevant for THIS call (a query's
        `graph_query_depth`, a write's target type) -- stored, not
        interpreted here; `read_egeria_call_timing_stats` is what buckets by
        it. Best-effort by the caller's own convention throughout this
        module: never let a timing-recording failure fail the write it is
        timing (see `_publish_homepage_reference`'s docstring for the same
        argument made about a different best-effort site)."""
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO egeria_call_timings (call_name, kind, seconds, params_json, recorded_at)
                       VALUES (?, ?, ?, ?, ?)""",
                (call_name, kind, seconds, json.dumps(params or {}), datetime.utcnow().isoformat()),
            )

    def read_egeria_call_timing_stats(
        self, call_name: str, kind: str, *, param_filter: dict | None = None, sample: int = 500,
    ) -> dict:
        """`{count, median, p90}` (seconds) for `call_name`/`kind`, most
        recent `sample` rows. `param_filter` narrows to rows whose
        `params_json` matches every given key exactly (e.g.
        `{"graph_query_depth": 3}`) -- a query's cost depends on its own
        parameters, so mixing a depth-1 lookup with a depth-5 graph walk
        into one median would misprice both. `median`/`p90` are `None` when
        `count` is 0 -- never a fabricated number standing in for "nothing
        recorded yet"."""
        import statistics

        with self._conn() as conn:
            rows = conn.execute(
                """SELECT seconds, params_json FROM egeria_call_timings
                   WHERE call_name = ? AND kind = ?
                   ORDER BY id DESC LIMIT ?""",
                (call_name, kind, sample),
            ).fetchall()
        secs: list[float] = []
        for r in rows:
            if param_filter:
                try:
                    params = json.loads(r["params_json"] or "{}")
                except ValueError:
                    params = {}
                if any(params.get(k) != v for k, v in param_filter.items()):
                    continue
            secs.append(r["seconds"])
        if not secs:
            return {"count": 0, "median": None, "p90": None}
        secs.sort()
        p90_idx = min(len(secs) - 1, int(len(secs) * 0.9))
        return {"count": len(secs), "median": statistics.median(secs), "p90": secs[p90_idx]}

    def save_context(self, entity_type: str, entity_slug: str, context: dict) -> None:
        from datetime import timezone
        ts = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO resource_context (entity_type, entity_slug, ts, context_json)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(entity_type, entity_slug) DO UPDATE SET
                     ts=excluded.ts, context_json=excluded.context_json""",
                (entity_type, entity_slug, ts, json.dumps(context)),
            )

    def get_context(self, entity_type: str, entity_slug: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT context_json, ts FROM resource_context WHERE entity_type=? AND entity_slug=?",
                (entity_type, entity_slug),
            ).fetchone()
        if not row:
            return None
        ctx = json.loads(row["context_json"] or "{}")
        ctx["_saved_at"] = row["ts"]
        return ctx

    # ── Curate — tags, resource-level feedback, curator notes ──────────────────
    # Discoverability/reuse-readiness for a resource, distinct from Enrichment's
    # resource_context (facts about the resource). See web/routes/curate.py.

    #: Shown wherever a Curate row has no author. Rows written before
    #: 2026-10-01 carry NULL; the API says so in words instead of a blank.
    UNSIGNED_AUTHOR_LABEL = "unsigned · from before authors were recorded"

    @classmethod
    def _with_author(cls, row: dict) -> dict:
        """Normalise a Curate row's author: `author` is the user id or None
        (NULL and '' both mean unsigned), `authored` says which, and
        `author_label` is the text a UI shows (never blank)."""
        out = dict(row)
        author = out.get("author") or None
        out["author"] = author
        out["authored"] = author is not None
        out["author_label"] = author if author else cls.UNSIGNED_AUTHOR_LABEL
        return out

    def add_resource_tag(self, entity_type: str, entity_slug: str, tag: str,
                         *, author: str | None = None) -> None:
        """Add a tag. `author` is the signed-in user id (the route supplies it
        and refuses anonymous callers); None writes a legacy unsigned row.
        Re-adding an existing tag keeps the original author."""
        from datetime import timezone
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO resource_tags (entity_type, entity_slug, tag, created_at, author)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(entity_type, entity_slug, tag) DO NOTHING""",
                (entity_type, entity_slug, tag, datetime.now(timezone.utc).isoformat(),
                 author or None),
            )

    def list_resource_tags_with_authors(self, entity_type: str, entity_slug: str) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT tag, created_at, author FROM resource_tags "
                "WHERE entity_type=? AND entity_slug=? ORDER BY tag",
                (entity_type, entity_slug),
            ).fetchall()
        return [self._with_author(dict(r)) for r in rows]

    def remove_resource_tag(self, entity_type: str, entity_slug: str, tag: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "DELETE FROM resource_tags WHERE entity_type=? AND entity_slug=? AND tag=?",
                (entity_type, entity_slug, tag),
            )

    def list_resource_tags(self, entity_type: str, entity_slug: str) -> list[str]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT tag FROM resource_tags WHERE entity_type=? AND entity_slug=? ORDER BY tag",
                (entity_type, entity_slug),
            ).fetchall()
        return [r["tag"] for r in rows]

    def list_all_tags(self) -> list[dict]:
        """Distinct tags across all resources with their usage count — backs
        autocomplete and browse-by-tag ("making the resource easier to find")."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT tag, COUNT(*) as count FROM resource_tags GROUP BY tag ORDER BY tag"
            ).fetchall()
        return [{"tag": r["tag"], "count": r["count"]} for r in rows]

    # ── Documentation sources (Enrichment) ──────────────────────────────────
    # BRIEF-DATABASE-DOCUMENTATION-SOURCES.md slice 1. See doc_sources' table
    # docstring above for the shape; this is CRUD plus the probe-result write.

    DOC_SOURCE_TYPES = (
        "data_dictionary", "design_notes", "runbook", "wiki",
        "installation_guide", "user_manual", "api_reference", "release_notes",
        "other",
    )

    def add_doc_source(self, entity_type: str, entity_slug: str, url: str,
                        label: str = "", source_type: str = "other",
                        added_by: str = "") -> dict:
        """Declare a new documentation source. Returns the stored row (no
        probe result yet — the caller runs the probe and calls
        `record_doc_source_probe` next; kept as two steps so the probe, which
        makes a network call, is not inside the registry's write path)."""
        import secrets

        if source_type not in self.DOC_SOURCE_TYPES:
            source_type = "other"
        source_id = secrets.token_hex(8)
        now = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO doc_sources
                   (id, entity_type, entity_slug, url, label, source_type, added_at, added_by, origin)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'local')""",
                (source_id, entity_type, entity_slug, url.strip(), label.strip(),
                 source_type, now, added_by),
            )
        return self.get_doc_source(entity_type, entity_slug, source_id)

    def get_doc_source(self, entity_type: str, entity_slug: str, source_id: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM doc_sources WHERE entity_type=? AND entity_slug=? AND id=?",
                (entity_type, entity_slug, source_id),
            ).fetchone()
        return dict(row) if row else None

    def list_doc_sources(self, entity_type: str, entity_slug: str) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM doc_sources WHERE entity_type=? AND entity_slug=? ORDER BY added_at",
                (entity_type, entity_slug),
            ).fetchall()
        return [dict(r) for r in rows]

    def record_doc_source_probe(self, entity_type: str, entity_slug: str, source_id: str, *,
                                 state: str, status_code: int | None, elapsed_ms: int | None,
                                 title: str = "", byte_count: int | None = None,
                                 error: str = "") -> dict | None:
        """Store the result of a read-only reachability probe. Overwrites the
        previous probe unconditionally — this is a re-check, not a history —
        Slice 3 ("Freshness") is what adds a schedule/staleness story on top."""
        now = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            conn.execute(
                """UPDATE doc_sources SET probe_state=?, probe_status_code=?, probe_ms=?,
                   probe_title=?, probe_byte_count=?, probe_error=?, probed_at=?
                   WHERE entity_type=? AND entity_slug=? AND id=?""",
                (state, status_code, elapsed_ms, title, byte_count, error, now,
                 entity_type, entity_slug, source_id),
            )
        return self.get_doc_source(entity_type, entity_slug, source_id)

    def set_doc_source_egeria_ref(self, entity_type: str, entity_slug: str, source_id: str,
                                   ref_guid: str, link_relationship_guid: str = "") -> None:
        with self._conn() as conn:
            conn.execute(
                """UPDATE doc_sources SET egeria_external_ref_guid=?, egeria_link_relationship_guid=?
                   WHERE entity_type=? AND entity_slug=? AND id=?""",
                (ref_guid, link_relationship_guid, entity_type, entity_slug, source_id),
            )

    def remove_doc_source(self, entity_type: str, entity_slug: str, source_id: str) -> dict | None:
        """Delete the row and return it (so the caller — which also needs to
        detach/delete the ExternalReference, if any — knows the GUID without
        a second read after it is gone)."""
        row = self.get_doc_source(entity_type, entity_slug, source_id)
        if not row:
            return None
        with self._conn() as conn:
            conn.execute(
                "DELETE FROM doc_sources WHERE entity_type=? AND entity_slug=? AND id=?",
                (entity_type, entity_slug, source_id),
            )
        return row

    def upsert_doc_source_from_egeria(self, entity_type: str, entity_slug: str, *,
                                       url: str, ref_guid: str, label: str = "",
                                       source_type: str = "other") -> dict:
        """A source read back from Egeria's ExternalReferences on this asset
        that RE has no local row for — declared by someone else, or in a
        prior/different RE install. Matched on `egeria_external_ref_guid`
        first (stable across a URL edit in Egeria), falling back to `url`
        for a reference this table has never seen. Upsert, not insert-only:
        called on every read-back, so a repeat read of the same reference
        must not grow duplicate rows."""
        # Returning must happen AFTER the `with` block exits and commits —
        # `get_doc_source` opens its own connection, and returning from
        # inside this block (as an earlier version of this method did) read
        # back the row before its own write was committed, so a matched
        # existing row came back with the OLD `egeria_external_ref_guid`
        # (empty, on a source never published) rather than the one just set.
        # Caught by test_upsert_from_egeria_matches_existing_local_row_by_url.
        matched_id: str | None = None
        source_id: str | None = None
        with self._conn() as conn:
            row = conn.execute(
                "SELECT id FROM doc_sources WHERE entity_type=? AND entity_slug=? "
                "AND (egeria_external_ref_guid=? OR url=?)",
                (entity_type, entity_slug, ref_guid, url),
            ).fetchone()
            if row:
                matched_id = row["id"]
                conn.execute(
                    "UPDATE doc_sources SET egeria_external_ref_guid=? "
                    "WHERE entity_type=? AND entity_slug=? AND id=?",
                    (ref_guid, entity_type, entity_slug, matched_id),
                )
            else:
                import secrets
                source_id = secrets.token_hex(8)
                now = datetime.now(timezone.utc).isoformat()
                if source_type not in self.DOC_SOURCE_TYPES:
                    source_type = "other"
                conn.execute(
                    """INSERT INTO doc_sources
                       (id, entity_type, entity_slug, url, label, source_type, added_at,
                        added_by, origin, egeria_external_ref_guid)
                       VALUES (?, ?, ?, ?, ?, ?, ?, '', 'egeria', ?)""",
                    (source_id, entity_type, entity_slug, url, label, source_type, now, ref_guid),
                )
        return self.get_doc_source(entity_type, entity_slug, matched_id or source_id)

    def get_doc_source_outbox_row(self, entity_type: str, entity_slug: str, source_id: str,
                                   element_kind: str = "doc_source_publish") -> dict | None:
        """Most recent `egeria_outbox` row for one declared source's publish
        attempt — Egeria publish-state fix (2026-09-29). Backs the per-row
        state `web/routes/doc_sources.py` renders (`catalogued` / `local —
        publishing…` / `local — publish failed: ..., retrying` / `local
        only`).

        Matched on the payload's `source_id` (JSON, not indexed) rather than
        `qualified_name` alone: `qualified_name` is `ExternalReference::
        <url>`, and `doc_source_egeria.py` notes two sources could in
        principle share a URL, so `qualified_name` alone would not tell them
        apart. `entity_type`/`entity_slug` are real indexed columns and
        narrow this to one resource's own rows first; the outbox table is
        small per resource, so a Python-side filter over what is left costs
        nothing worth a new index for.
        """
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM egeria_outbox WHERE entity_type=? AND entity_slug=? "
                "AND element_kind=? ORDER BY id DESC",
                (entity_type, entity_slug, element_kind),
            ).fetchall()
        for r in rows:
            row = dict(r)
            try:
                payload = json.loads(row.get("payload_json") or "{}")
            except ValueError:
                continue
            if payload.get("source_id") == source_id:
                return row
        return None

    def reopen_outbox_row(self, row_id: int, reason: str) -> None:
        """Re-open one outbox row whose `done` (or `failed`/`dead`) claim no
        longer holds — round 6 (2026-09-29), the fix for the self-heal
        no-op loop `DOC-SOURCES-DECLARE-AND-PROBE-IMPLEMENTED.md`'s round 5
        section documents: a `doc_source_publish` row reached `done` (before
        round 5's verify-before-trust fix existed) carrying a ref guid that
        was later deleted from Egeria by an unrelated unpublish. Round 5
        fixed the CREATOR to verify a reused guid before trusting it, but
        that fix never ran for the stuck row, because whatever found "an
        outbox row already exists for this element" (`get_doc_source_
        outbox_row`, `web/routes/doc_sources.py`'s self-heal) treated a
        `done` row identically to a `pending`/`running` one — "something is
        already tracking this" — and never re-queued anything. The row sat
        `done` with a dead guid forever, silently re-triggering self-heal on
        every render with nothing actually happening.

        **Reopens the SAME row rather than inserting a fresh one alongside
        it** — design's explicit preference (round 6 design session,
        2026-09-29): history stays one row per element instead of
        accumulating dead `done` rows next to their live retry. `attempts`
        resets to 0 (this is a fresh attempt at fixing a stale claim, not a
        continuation of whatever attempt history produced the bad `done`),
        `egeria_guid` is cleared (it was the dead/unverified guid — a stale
        "proof" must not linger on a row that is no longer claiming
        anything), `next_attempt_at` is set to now so the very next drain
        pass picks it up rather than waiting out whatever backoff an
        earlier, unrelated attempt left behind, and `completed_at`/
        `last_error` are cleared since the row is no longer done or failed.

        `reopened_at`/`reason` are kept SEPARATE from `last_error` — a
        drain failure and a self-heal reopening are different events, and a
        row that later fails a NEW attempt should not lose the record of
        why it was reopened in the first place under an overwritten
        `last_error`.

        Kind-agnostic by design: nothing here is specific to
        `doc_source_publish`. A future `doc_source_unpublish` self-heal call
        site (none exists yet — see that kind's own docstring) can reuse
        this exact mechanism rather than inventing a parallel one; the
        proof-validity JUDGMENT (what makes a `done` row's claim stale) is
        the caller's, not this method's.
        """
        now = datetime.utcnow().isoformat()
        with self._conn() as conn:
            conn.execute(
                "UPDATE egeria_outbox SET status='pending', egeria_guid='', attempts=0, "
                "next_attempt_at=?, claimed_at='', last_error='', completed_at='', "
                "reopened_at=?, reopen_reason=? WHERE id=?",
                (now, now, (reason or "")[:2000], row_id),
            )

    def has_pending_unpublish_for_ref(self, entity_type: str, entity_slug: str,
                                       ref_guid: str) -> bool:
        """True when a `doc_source_unpublish` outbox row targeting exactly
        this `ExternalReference` GUID is still `pending`/`running` for this
        entity — the adoption-race guard (found live 2026-09-29: a source
        removed at 15:21:41 enqueued an unpublish for `b9925119…`; a
        DIFFERENT source declared a second later, at the same URL, adopted
        that SAME reference — concurrently being deleted — via the read-back
        `url` fallback in `upsert_doc_source_from_egeria`, ending up with a
        ref guid and no link guid, no outbox row of its own).

        Callers (`web/routes/doc_sources.py`'s `_sync_egeria_read_back`,
        `doc_source_egeria.publish_doc_source`'s reuse-by-qualifiedName step
        via the `is_ref_unpublishing` hook) must check this BEFORE adopting
        or reusing a found `ExternalReference` GUID — a reference with an
        in-flight unpublish is not safe to adopt no matter how it was found,
        since the unpublish may delete it (and, per `unpublish_doc_source`'s
        own contract, only detaches+deletes — never re-creates)."""
        if not ref_guid:
            return False
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT payload_json FROM egeria_outbox WHERE entity_type=? AND entity_slug=? "
                "AND element_kind='doc_source_unpublish' AND status IN ('pending', 'running')",
                (entity_type, entity_slug),
            ).fetchall()
        for r in rows:
            try:
                payload = json.loads(r["payload_json"] or "{}")
            except ValueError:
                continue
            if payload.get("ref_guid") == ref_guid:
                return True
        return False

    def list_resources_by_tag(self, tag: str) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT entity_type, entity_slug FROM resource_tags WHERE tag=? ORDER BY entity_type, entity_slug",
                (tag,),
            ).fetchall()
        return [dict(r) for r in rows]

    def add_resource_feedback(
        self, entity_type: str, entity_slug: str, rating: int | None, category: str, message: str,
        *, compile_id: str | None = None, author: str | None = None,
    ) -> dict:
        from datetime import timezone
        entry = {
            "id": str(uuid.uuid4()),
            "entity_type": entity_type,
            "entity_slug": entity_slug,
            "rating": rating,
            "category": category,
            "message": message,
            "compile_id": compile_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "author": author or None,
        }
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO resource_feedback
                   (id, entity_type, entity_slug, rating, category, message, compile_id, created_at, author)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                tuple(entry.values()),
            )
        return self._with_author(entry)

    def list_resource_feedback(self, entity_type: str, entity_slug: str) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                """SELECT * FROM resource_feedback WHERE entity_type=? AND entity_slug=?
                   ORDER BY created_at DESC""",
                (entity_type, entity_slug),
            ).fetchall()
        return [self._with_author(dict(r)) for r in rows]

    def list_all_resource_feedback(self, limit: int = 200,
                                   entity_type: str = "",
                                   category: str = "") -> list[dict]:
        """Feedback across every resource, newest first.

        The per-resource reader (`list_resource_feedback`) answers "what did
        people say about this one", which is the right question from a resource
        page and the wrong one from Admin: nobody visits sixty resource pages to
        find out whether anything has been said at all. Feedback that can only
        be read where it was written is feedback nobody reads.

        `entity_type` deliberately defaults to empty rather than "repo".
        Feedback is recorded against databases and filesystems too, and a
        default that quietly showed one kind would make the other two look like
        they had none.
        """
        clauses, params = [], []
        if entity_type:
            clauses.append("entity_type = ?")
            params.append(entity_type)
        if category:
            clauses.append("category = ?")
            params.append(category)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        params.append(int(limit))
        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM resource_feedback{where} "
                "ORDER BY created_at DESC LIMIT ?",
                tuple(params),
            ).fetchall()
        return [self._with_author(dict(r)) for r in rows]

    def get_resource_feedback(self, feedback_id: str) -> dict | None:
        """One resource_feedback row by id, or None."""
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM resource_feedback WHERE id = ?", (str(feedback_id),)).fetchone()
        return self._with_author(dict(row)) if row else None

    def resource_feedback_ids_present(self, ids: list[str]) -> set[str]:
        """Which of `ids` are still resource_feedback rows. Admin's triage of these rows lives in trellis-feedback
        by reference (feedback_store.py); an id with triage events but no row is shown as "item gone" (Q7)."""
        ids = [str(i) for i in ids if str(i)]
        present: set[str] = set()
        with self._conn() as conn:
            for start in range(0, len(ids), 500):
                chunk = ids[start:start + 500]
                rows = conn.execute(
                    f"SELECT id FROM resource_feedback WHERE id IN ({', '.join('?' * len(chunk))})", tuple(chunk)
                ).fetchall()
                present.update(str(r["id"]) for r in rows)
        return present

    def count_all_resource_feedback(self) -> dict:
        """Totals for the Admin header: how much feedback exists, and on how
        many distinct resources. Both, because "40 items" and "40 items across
        3 resources" say different things about whether anyone is using it."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS total, "
                "COUNT(DISTINCT entity_type || ':' || entity_slug) AS resources "
                "FROM resource_feedback"
            ).fetchone()
        return {"total": row["total"] or 0, "resources": row["resources"] or 0}

    def add_curator_note(self, entity_type: str, entity_slug: str, note: str,
                         *, author: str | None = None) -> dict:
        """Ongoing curator commentary (discoverability, quality, readiness) —
        deliberately a separate stream from resource_context's 'notes' field,
        which is a one-time context-gathering fact, not a running log."""
        from datetime import timezone
        entry = {
            "id": str(uuid.uuid4()),
            "entity_type": entity_type,
            "entity_slug": entity_slug,
            "note": note,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "author": author or None,
        }
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO resource_curator_notes (id, entity_type, entity_slug, note, created_at, author)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                tuple(entry.values()),
            )
        return self._with_author(entry)

    def list_curator_notes(self, entity_type: str, entity_slug: str) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                """SELECT * FROM resource_curator_notes WHERE entity_type=? AND entity_slug=?
                   ORDER BY created_at DESC""",
                (entity_type, entity_slug),
            ).fetchall()
        return [self._with_author(dict(r)) for r in rows]

    def get_curator_note(self, note_id: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM resource_curator_notes WHERE id=?", (note_id,)
            ).fetchone()
        return self._with_author(dict(row)) if row else None

    def delete_curator_note(self, note_id: str) -> bool:
        """Delete a note. Only a legacy UNSIGNED note can be deleted: the
        journal rule (append-only, amended by a later entry) applies to every
        signed note, so the `author IS NULL` guard is in the SQL itself and a
        caller that forgets to check cannot delete one."""
        with self._conn() as conn:
            cur = conn.execute(
                "DELETE FROM resource_curator_notes "
                "WHERE id=? AND (author IS NULL OR author = '')",
                (note_id,),
            )
        return cur.rowcount > 0

    #: Valid architecture_component_verdicts.verdict values — kept here
    #: (rather than only in the route's Pydantic model) so a caller reading
    #: this module has one place to find the vocabulary.
    COMPONENT_VERDICTS = {"accepted", "rejected", "retyped"}

    #: Valid verdict values for a verdict_target='blueprint' row. No
    #: "retyped" — a component has a free-text `type` field a retype
    #: corrects (see materializer.py's module docstring); a cluster has no
    #: equivalent free-text field to retype. The route validates against
    #: whichever set matches the verdict_target it's recording.
    BLUEPRINT_VERDICTS = {"accepted", "rejected"}

    #: Valid database_quality_verdicts.verdict values (design §5).
    QUALITY_CHECK_VERDICTS = {"accepted", "rejected", "retired"}

    def record_quality_verdict(
        self, database_slug: str, check_key: str, verdict: str, params: dict,
        proposal_id: int | None = None, note: str = "", decided_by: str | None = None,
    ) -> dict:
        """A person's accept/reject/retire call on one proposed quality check. Append-only, like
        `record_component_verdict`: a later verdict is a new row, and `get_quality_verdicts` reads the latest per
        key. Local only: no Egeria call; Publish is the verb that writes rules to Egeria."""
        if verdict not in self.QUALITY_CHECK_VERDICTS:
            raise ValueError(f"verdict must be one of {sorted(self.QUALITY_CHECK_VERDICTS)}, got {verdict!r}")
        if not isinstance(params, dict):
            raise ValueError("params must be a JSON object (the check's parameters as accepted)")
        from datetime import timezone
        entry = {
            "database_slug": self._normalize_slug(database_slug),
            "check_key": check_key,
            "verdict": verdict,
            "params_json": json.dumps(params, sort_keys=True),
            "proposal_id": proposal_id,
            "note": note,
            "decided_by": current_user_id() if decided_by is None else decided_by,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO database_quality_verdicts (database_slug, check_key, verdict, params_json, proposal_id, "
                "note, decided_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                tuple(entry.values()),
            )
        return {**entry, "params_json": dict(params)}

    def get_quality_verdicts(self, database_slug: str) -> dict[str, dict]:
        """{check_key: latest verdict row} for one database, `params_json` decoded. Ties on `created_at` go to the
        later insert (`id`)."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM database_quality_verdicts WHERE database_slug = ? ORDER BY created_at ASC, id ASC",
                (self._normalize_slug(database_slug),),
            ).fetchall()
        latest: dict[str, dict] = {}
        for r in rows:
            row = dict(r)
            try:
                row["params_json"] = json.loads(row.get("params_json") or "{}")
            except (ValueError, TypeError):
                pass  # left as text: a value that will not parse is evidence, not "no parameters"
            latest[row["check_key"]] = row
        return latest

    def list_quality_verdict_history(self, database_slug: str, check_key: str) -> list[dict]:
        """Every verdict recorded for one check, newest first."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM database_quality_verdicts WHERE database_slug = ? AND check_key = ? "
                "ORDER BY created_at DESC, id DESC",
                (self._normalize_slug(database_slug), check_key),
            ).fetchall()
        return [dict(r) for r in rows]

    def record_quality_rule_proofs(self, rows: list[dict]) -> int:
        """Append Publish's proof rows for quality rules (`egeria_rules.publish_rules`). Returns how many."""
        from datetime import timezone
        now = datetime.now(timezone.utc).isoformat()
        cols = ("database_slug", "check_key", "rule_guid", "qualified_name", "governed_guid", "governed_kind",
                "outcome", "re_proof_hash", "detail_json", "recorded_by", "read_at")
        payload = []
        for row in rows:
            values = [self._normalize_slug(row["database_slug"]) if c == "database_slug" else
                      json.dumps(row.get(c) or {}, sort_keys=True, default=str) if c == "detail_json" else
                      str(row.get(c) or "") for c in cols]
            payload.append((*values, now))
        if payload:
            with self._conn() as conn:
                conn.executemany(
                    f"INSERT INTO database_quality_rule_proofs ({', '.join(cols)}, created_at) "
                    f"VALUES ({', '.join('?' for _ in range(len(cols) + 1))})",
                    payload,
                )
        return len(payload)

    def latest_quality_rule_proofs(self, database_slug: str) -> dict[str, dict]:
        """{check_key: latest proof row}, `detail_json` decoded. Rows recorded before the latest Egeria reset
        (`get_egeria_reset_at`) describe rules Egeria no longer holds, so they are never "latest": after a reset the
        next Publish creates every rule again."""
        slug = self._normalize_slug(database_slug)
        with self._conn() as conn:
            rows = [dict(r) for r in conn.execute(
                "SELECT * FROM database_quality_rule_proofs WHERE database_slug = ? ORDER BY id ASC", (slug,),
            ).fetchall()]
        reset = self.get_egeria_reset_at(slug)
        from resource_explorer.catalogue_commit import _ts
        cutoff = _ts(reset) if reset else ""
        latest: dict[str, dict] = {}
        for row in rows:
            # compared as PARSED times (`_ts`), never as text: the reset marker and the row are written by
            # different code with different offsets
            if cutoff and (_ts(row.get("created_at")) or "") < cutoff:
                continue
            try:
                row["detail_json"] = json.loads(row.get("detail_json") or "{}")
            except (ValueError, TypeError):
                row["detail_json"] = {}
            latest[row["check_key"]] = row
        return latest

    def get_quality_proposal(self, proposal_id: int | None) -> dict | None:
        """One database_quality_proposals row by id (a verdict's `proposal_id`), `*_json` decoded; None if absent."""
        if proposal_id is None:
            return None
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM database_quality_proposals WHERE id = ?", (int(proposal_id),)).fetchone()
        return _decode_detail_row(dict(row)) if row else None

    def list_detail_batches(self, table: str, slug: str, source: str | None = None) -> list[str]:
        """Every `surveyed_at` stored in a structured detail table for one slug, oldest first."""
        if table not in _DETAIL_TABLE_SPECS:
            raise ValueError(f"{table!r} is not a structured detail table")
        spec = _DETAIL_TABLE_SPECS[table]
        where, params = [f"{spec.slug_column} = ?"], [self._normalize_slug(slug)]
        if source is not None:
            where.append("source = ?")
            params.append(source)
        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT DISTINCT surveyed_at FROM {table} WHERE {' AND '.join(where)} ORDER BY surveyed_at",
                tuple(params),
            ).fetchall()
        return [dict(r)["surveyed_at"] for r in rows]

    def value_profile_record_counts(self, slug: str) -> dict[tuple[str, str], list[int | None]]:
        """Each table's `record_ct` over every stored value-profile batch, oldest first: the series the table-type
        inference reads (cumulative or window). One aggregate query; a batch that did not measure the table has no
        record count and reads None, never 0."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT surveyed_at, schema_name, table_name, MAX(record_ct) AS record_ct "
                "FROM database_value_profiles WHERE database_slug = ? "
                "GROUP BY surveyed_at, schema_name, table_name ORDER BY surveyed_at",
                (slug,),
            ).fetchall()
        series: dict[tuple[str, str], list[int | None]] = {}
        for r in rows:
            r = dict(r)
            series.setdefault((r["schema_name"], r["table_name"]), []).append(r["record_ct"])
        return series

    def get_resource_sampling(self, entity_type: str, slug: str) -> dict:
        """The per-resource sampling overrides for one resource ({} when none are set)."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            row = conn.execute(
                "SELECT settings_json FROM resource_sampling_settings WHERE entity_type = ? AND slug = ?",
                (entity_type, slug),
            ).fetchone()
        if row is None:
            return {}
        try:
            value = json.loads(dict(row)["settings_json"] or "{}")
        except ValueError:
            return {}
        return value if isinstance(value, dict) else {}

    def set_resource_sampling(self, entity_type: str, slug: str, settings: dict | None,
                              updated_by: str | None = None) -> dict:
        """Set (or, with None or {}, clear) one resource's sampling overrides; returns what is now stored.

        Checked before it is stored (`sampling.check_sampling_overrides`: no unknown keys, valid values),
        so a bad setting is refused here, at the door, rather than found later by a survey."""
        from datetime import timezone

        from resource_explorer.surveyors.database.sampling import check_sampling_overrides

        slug = self._normalize_slug(slug)
        if settings and not isinstance(settings, dict):
            raise ValueError("sampling settings must be a JSON object")
        if settings:
            # Before anything is deleted: a refused setting leaves the stored one as it was.
            check_sampling_overrides(settings)
        with self._conn() as conn:
            conn.execute("DELETE FROM resource_sampling_settings WHERE entity_type = ? AND slug = ?",
                         (entity_type, slug))
            if not settings:
                return {}
            conn.execute(
                "INSERT INTO resource_sampling_settings (entity_type, slug, settings_json, updated_at, updated_by)"
                " VALUES (?, ?, ?, ?, ?)",
                (entity_type, slug, json.dumps(settings, sort_keys=True), datetime.now(timezone.utc).isoformat(),
                 current_user_id() if updated_by is None else updated_by),
            )
        return dict(settings)

    def record_component_verdict(
        self, entity_type: str, entity_slug: str, scope_locator: str,
        verdict: str, retyped_to: str = "", note: str = "",
        verdict_target: str = "component",
        decided_by: str | None = None,
    ) -> dict:
        """A curator's accept/reject/retype call on one proposed architecture
        component (docs/Backlog.md "take architecture results into Curate").

        Append-only, same convention as every other findings-shaped table in
        this codebase (query_findings, architecture_decisions): a new verdict
        is a new row, not an UPDATE. This is deliberate, not an oversight —
        the backlog entry's own constraint is that "a curator's verdict is
        evidence of a different kind, not a rewrite of what the detectors
        said" (§4.2 "map, never merge"), and that applies to a curator's OWN
        prior verdicts too: if someone accepts a component and later rejects
        it, both calls are real history, not a correction of a mistake.
        get_component_verdicts() reads back only the latest per scope;
        list_component_verdict_history() returns the full trail.

        scope_locator is the same join key architecture_recovery findings use
        (persist.py's scope_locator_for) — the component's path prefix — so
        the results reader can attach a verdict to a component by the same
        key it already groups on, with no separate identity to keep in sync.

        `verdict_target` distinguishes a single-component verdict
        ('component', the default — every caller before blueprint
        materialization existed) from a blueprint verdict ('blueprint') —
        see blueprint-materialization-plan.md's Decision 3. For a blueprint
        row, `scope_locator` is repurposed by the caller to hold
        f"{perspective}::{cluster_name}" rather than a real scope_locator;
        this method does not itself interpret the string, it just stores it.
        """
        valid = self.BLUEPRINT_VERDICTS if verdict_target == "blueprint" else self.COMPONENT_VERDICTS
        if verdict not in valid:
            raise ValueError(f"verdict must be one of {valid}, got {verdict!r}")
        from datetime import timezone
        entry = {
            "id": str(uuid.uuid4()),
            "entity_type": entity_type,
            "entity_slug": entity_slug,
            "scope_locator": scope_locator,
            "verdict": verdict,
            "retyped_to": retyped_to,
            "note": note,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "verdict_target": verdict_target,
            # Stamped here rather than passed in, for the same reason every
            # other user_id in this module is: a call site that has to remember
            # is a call site that will not.
            "decided_by": current_user_id() if decided_by is None else decided_by,
        }
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO architecture_component_verdicts
                   (id, entity_type, entity_slug, scope_locator, verdict, retyped_to, note,
                    created_at, verdict_target, decided_by)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                tuple(entry.values()),
            )
        return entry

    def get_component_verdicts(self, entity_type: str, entity_slug: str) -> dict[str, dict]:
        """{scope_locator: latest verdict row} for every component this
        resource has ever received a verdict on — the shape
        _architecture_recovery_results merges onto each component by `path`.
        One query, not one per component, same reasoning as
        query_finding_scopes' withdrawal check.

        Returns rows for BOTH verdict_target values mixed together — a
        caller that wants only 'blueprint' (or only 'component') rows
        filters client-side on the returned `verdict_target` field. Not
        worth a second query parameter for what is currently one filter
        (see curate.py's list_blueprint_verdicts)."""
        with self._conn() as conn:
            rows = conn.execute(
                """SELECT * FROM architecture_component_verdicts
                   WHERE entity_type=? AND entity_slug=?
                   ORDER BY created_at ASC""",
                (entity_type, entity_slug),
            ).fetchall()
        # ASC-ordered, so the last write per scope_locator wins on overwrite —
        # same "newest instant" rule query_findings uses.
        latest: dict[str, dict] = {}
        for r in rows:
            latest[r["scope_locator"]] = dict(r)
        return latest

    def list_component_verdict_history(
        self, entity_type: str, entity_slug: str, scope_locator: str,
    ) -> list[dict]:
        """Every verdict ever recorded for one component, newest first —
        the full trail behind get_component_verdicts()'s single latest row,
        same relationship query_findings_all_runs has to query_findings."""
        with self._conn() as conn:
            rows = conn.execute(
                """SELECT * FROM architecture_component_verdicts
                   WHERE entity_type=? AND entity_slug=? AND scope_locator=?
                   ORDER BY created_at DESC""",
                (entity_type, entity_slug, scope_locator),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_materialized_component(
        self, entity_type: str, entity_slug: str, scope_locator: str,
    ) -> dict | None:
        """Whether a real Egeria SolutionComponent already exists for this
        scope, or None. The idempotency check ComponentMaterializer runs
        before ever calling Egeria — a re-materialize (e.g. a curator
        re-accepting after re-running the underlying survey) must find the
        existing element, not create a duplicate. One row per scope: unlike
        verdicts, there is nothing append-only about "does this exist in
        Egeria" — it is a fact with one current answer, kept current by
        `record_materialized_component`'s INSERT OR REPLACE."""
        with self._conn() as conn:
            row = conn.execute(
                """SELECT * FROM architecture_materialized_components
                   WHERE entity_type=? AND entity_slug=? AND scope_locator=?""",
                (entity_type, entity_slug, scope_locator),
            ).fetchone()
        return dict(row) if row else None

    def get_materialized_components(self, entity_type: str, entity_slug: str) -> dict[str, dict]:
        """{scope_locator: row} for every component this resource has ever
        materialized — the bulk read the results reader merges onto each
        component alongside its verdict, one query for the whole resource
        rather than a per-component round trip. Mirrors
        get_component_verdicts' shape exactly; the only difference is that
        this table has no history to collapse (see
        get_materialized_component's docstring)."""
        with self._conn() as conn:
            rows = conn.execute(
                """SELECT * FROM architecture_materialized_components
                   WHERE entity_type=? AND entity_slug=?""",
                (entity_type, entity_slug),
            ).fetchall()
        return {r["scope_locator"]: dict(r) for r in rows}

    def record_materialized_component(
        self, entity_type: str, entity_slug: str, scope_locator: str,
        qualified_name: str, guid: str,
    ) -> dict:
        """Record that `scope_locator` now has a real Egeria SolutionComponent.
        Keyed by (entity_type, entity_slug, scope_locator) as a natural key
        via INSERT OR REPLACE, not appended — see get_materialized_component's
        docstring for why this table's shape differs from the verdicts
        table it sits beside."""
        from datetime import timezone
        entry = {
            "id": str(uuid.uuid4()),
            "entity_type": entity_type,
            "entity_slug": entity_slug,
            "scope_locator": scope_locator,
            "qualified_name": qualified_name,
            "guid": guid,
            "materialized_at": datetime.now(timezone.utc).isoformat(),
        }
        with self._conn() as conn:
            conn.execute(
                """DELETE FROM architecture_materialized_components
                   WHERE entity_type=? AND entity_slug=? AND scope_locator=?""",
                (entity_type, entity_slug, scope_locator),
            )
            conn.execute(
                """INSERT INTO architecture_materialized_components
                   (id, entity_type, entity_slug, scope_locator, qualified_name, guid, materialized_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                tuple(entry.values()),
            )
        return entry

    def get_materialized_blueprint(
        self, entity_type: str, entity_slug: str, perspective: str, cluster_name: str,
    ) -> dict | None:
        """Whether a real Egeria SolutionBlueprint already exists for this
        (perspective, cluster_name), or None. Byte-for-byte the same shape
        as get_materialized_component — see Decision 4 in
        blueprint-materialization-plan.md for why this is a parallel table
        rather than a scope_locator-keyed row in the existing one (a
        blueprint has no scope_locator)."""
        with self._conn() as conn:
            row = conn.execute(
                """SELECT * FROM architecture_materialized_blueprints
                   WHERE entity_type=? AND entity_slug=? AND perspective=? AND cluster_name=?""",
                (entity_type, entity_slug, perspective, cluster_name),
            ).fetchone()
        return dict(row) if row else None

    def get_materialized_blueprint_by_identity(
        self, entity_type: str, entity_slug: str, qualified_name: str,
    ) -> dict | None:
        """The blueprint recorded under an Egeria IDENTITY (the qualifiedName, `SolutionBlueprint::<type>::
        <slug>::<kind>[::<identifier>]`), whichever cluster it was recorded for. The cache key
        (entity_type, slug, kind, identifier) is that string, held in the existing `qualified_name` column
        (no DDL); `perspective`/`cluster_name` stay on the row as RE's own key for the cluster and as the
        legacy key of rows written before the identity was kind + repository."""
        with self._conn() as conn:
            row = conn.execute(
                """SELECT * FROM architecture_materialized_blueprints
                   WHERE entity_type=? AND entity_slug=? AND qualified_name=?
                   ORDER BY materialized_at DESC""",
                (entity_type, entity_slug, qualified_name),
            ).fetchone()
        return dict(row) if row else None

    def get_materialized_blueprint_lookups(self, entity_type: str, entity_slug: str) -> tuple[dict, dict]:
        """(by_key, by_identity) from ONE read, each answering what the per-row method it replaces answered:
        by_key[f"{perspective}::{cluster_name}"] is the FIRST row get_materialized_blueprint's fetchone would
        return, and by_identity[qualified_name] the newest row by materialized_at, as
        get_materialized_blueprint_by_identity's ORDER BY gives. Read only."""
        with self._conn() as conn:
            rows = [dict(r) for r in conn.execute(
                """SELECT * FROM architecture_materialized_blueprints
                   WHERE entity_type=? AND entity_slug=?""",
                (entity_type, entity_slug),
            ).fetchall()]
        by_key: dict[str, dict] = {}
        for r in rows:
            by_key.setdefault(f"{r['perspective']}::{r['cluster_name']}", r)
        by_identity: dict[str, dict] = {}
        for r in sorted(rows, key=lambda x: x["materialized_at"], reverse=True):   # stable: ties keep read order
            by_identity.setdefault(r["qualified_name"], r)
        return by_key, by_identity

    def get_materialized_blueprints_by_identity(self, entity_type: str, entity_slug: str) -> dict[str, dict]:
        """{qualified_name: newest row}: the bulk form of get_materialized_blueprint_by_identity."""
        return self.get_materialized_blueprint_lookups(entity_type, entity_slug)[1]

    def get_materialized_blueprints(self, entity_type: str, entity_slug: str) -> dict[str, dict]:
        """{f"{perspective}::{cluster_name}": row} for every blueprint this
        resource has ever materialized — mirrors get_materialized_components'
        shape exactly, keyed the same way a blueprint verdict's scope_locator
        is repurposed to read (Decision 3)."""
        with self._conn() as conn:
            rows = conn.execute(
                """SELECT * FROM architecture_materialized_blueprints
                   WHERE entity_type=? AND entity_slug=?""",
                (entity_type, entity_slug),
            ).fetchall()
        return {f"{r['perspective']}::{r['cluster_name']}": dict(r) for r in rows}

    def record_materialized_blueprint(
        self, entity_type: str, entity_slug: str, perspective: str, cluster_name: str,
        qualified_name: str, guid: str,
    ) -> dict:
        """Record that (perspective, cluster_name) now has a real Egeria
        SolutionBlueprint. Keyed by (entity_type, entity_slug, perspective,
        cluster_name) as a natural key via delete-then-insert, not appended —
        same "nothing append-only about does this exist in Egeria" reasoning
        as record_materialized_component."""
        from datetime import timezone
        entry = {
            "id": str(uuid.uuid4()),
            "entity_type": entity_type,
            "entity_slug": entity_slug,
            "perspective": perspective,
            "cluster_name": cluster_name,
            "qualified_name": qualified_name,
            "guid": guid,
            "materialized_at": datetime.now(timezone.utc).isoformat(),
        }
        with self._conn() as conn:
            # Another cluster's cache row under this same qualifiedName is about to be replaced: say whose.
            displaced = [r["cluster_name"] for r in conn.execute(
                """SELECT cluster_name, perspective FROM architecture_materialized_blueprints
                   WHERE entity_type=? AND entity_slug=? AND qualified_name=?""",
                (entity_type, entity_slug, qualified_name)).fetchall()
                if not (r["cluster_name"] == cluster_name and r["perspective"] == perspective)]
            conn.execute(
                """DELETE FROM architecture_materialized_blueprints
                   WHERE entity_type=? AND entity_slug=? AND perspective=? AND cluster_name=?""",
                (entity_type, entity_slug, perspective, cluster_name),
            )
            # One Egeria identity has one row: a row another cluster name left under this same
            # qualifiedName (the cluster was renamed by a re-clustering) is the same blueprint, re-keyed.
            conn.execute(
                """DELETE FROM architecture_materialized_blueprints
                   WHERE entity_type=? AND entity_slug=? AND qualified_name=?""",
                (entity_type, entity_slug, qualified_name),
            )
            conn.execute(
                """INSERT INTO architecture_materialized_blueprints
                   (id, entity_type, entity_slug, perspective, cluster_name, qualified_name, guid, materialized_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                tuple(entry.values()),
            )
        if displaced:
            log.warning("blueprint cache: %s/%s %s re-keyed to cluster %r, displacing %s",
                        entity_type, entity_slug, qualified_name, cluster_name, displaced)
        return {**entry, "displaced": displaced}

    def get_materialized_port(
        self, entity_type: str, entity_slug: str, scope_locator: str, port_name: str,
    ) -> dict | None:
        """Whether a real Egeria SolutionPort already exists for this
        (scope_locator, port_name), or None. Byte-for-byte the same shape
        as get_materialized_component/get_materialized_blueprint —
        PortMaterializer's own module docstring covers why this is a
        temporary workaround (Backlog.md item 8 / ISSUE-85: no
        create_solution_port anywhere)."""
        with self._conn() as conn:
            row = conn.execute(
                """SELECT * FROM architecture_materialized_ports
                   WHERE entity_type=? AND entity_slug=? AND scope_locator=? AND port_name=?""",
                (entity_type, entity_slug, scope_locator, port_name),
            ).fetchone()
        return dict(row) if row else None

    def get_materialized_ports(self, entity_type: str, entity_slug: str) -> dict[str, dict]:
        """{f"{scope_locator}::{port_name}": row} for every port this resource
        has ever materialized — mirrors get_materialized_blueprints' shape,
        same "no scope_locator of its own" reasoning applied to
        disambiguating multiple ports on one component instead."""
        with self._conn() as conn:
            rows = conn.execute(
                """SELECT * FROM architecture_materialized_ports
                   WHERE entity_type=? AND entity_slug=?""",
                (entity_type, entity_slug),
            ).fetchall()
        return {f"{r['scope_locator']}::{r['port_name']}": dict(r) for r in rows}

    def record_materialized_port(
        self, entity_type: str, entity_slug: str, scope_locator: str, port_name: str,
        qualified_name: str, guid: str,
    ) -> dict:
        """Record that (scope_locator, port_name) now has a real Egeria
        SolutionPort. Keyed as a natural key via delete-then-insert, not
        appended — same "nothing append-only about does this exist in
        Egeria" reasoning as record_materialized_component/_blueprint."""
        from datetime import timezone
        entry = {
            "id": str(uuid.uuid4()),
            "entity_type": entity_type,
            "entity_slug": entity_slug,
            "scope_locator": scope_locator,
            "port_name": port_name,
            "qualified_name": qualified_name,
            "guid": guid,
            "materialized_at": datetime.now(timezone.utc).isoformat(),
        }
        with self._conn() as conn:
            conn.execute(
                """DELETE FROM architecture_materialized_ports
                   WHERE entity_type=? AND entity_slug=? AND scope_locator=? AND port_name=?""",
                (entity_type, entity_slug, scope_locator, port_name),
            )
            conn.execute(
                """INSERT INTO architecture_materialized_ports
                   (id, entity_type, entity_slug, scope_locator, port_name, qualified_name, guid, materialized_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                tuple(entry.values()),
            )
        return entry

    _SCHEDULE_DAYS: dict[str, int] = {"daily": 1, "weekly": 7, "monthly": 30}

    def _next_run_iso(self, schedule: str, enabled: bool) -> str:
        """Compute the ISO timestamp for the next scheduled run, or '' for manual/disabled."""
        from datetime import timezone, timedelta
        if not enabled or schedule not in self._SCHEDULE_DAYS:
            return ""
        return (datetime.now(timezone.utc) + timedelta(days=self._SCHEDULE_DAYS[schedule])).isoformat()

    def save_schedule(
        self,
        entity_type: str,
        entity_slug: str,
        analysis_id: str,
        schedule: str,
        enabled: bool = True,
        target_kind: str = TARGET_ANALYSIS,
        created_by: str | None = None,
    ) -> None:
        """Schedule an analysis or a Survey Definition.

        `created_by` (Brief Z2 round 3): the signed-in person creating or enabling it; a timer run runs as them.
        Recorded on creation, and replaced when the schedule is saved enabled (whoever turns it on owns what it
        writes); a save that disables it keeps the earlier one.

        `analysis_id` is the target reference either way — an analysis id, or a
        survey's qualified name when target_kind is "survey". Named for its
        original meaning because renaming it would reach through the schedules
        API, its routes and the frontend for no behavioural gain; the docstring
        carries what the name no longer does.
        """
        if target_kind not in (TARGET_ANALYSIS, TARGET_SURVEY):
            raise ValueError(
                f"unknown target_kind {target_kind!r}; expected "
                f"{TARGET_ANALYSIS!r} or {TARGET_SURVEY!r}")
        next_run = self._next_run_iso(schedule, enabled)
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO resource_schedules
                   (entity_type, entity_slug, analysis_id, schedule, enabled,
                    next_run, target_kind, created_by)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(entity_type, entity_slug, analysis_id) DO UPDATE SET
                     schedule=excluded.schedule, enabled=excluded.enabled,
                     next_run=excluded.next_run,
                     target_kind=excluded.target_kind,
                     created_by=CASE WHEN excluded.enabled = 1 THEN excluded.created_by
                                     ELSE resource_schedules.created_by END""",
                (entity_type, entity_slug, analysis_id, schedule, int(enabled),
                 next_run, target_kind, (created_by or "").strip() or None),
            )

    def update_schedule_after_run(
        self,
        entity_type: str,
        entity_slug: str,
        analysis_id: str,
        status: str = "ok",
        activity_id: str = "",
    ) -> None:
        """Record last_run = now, advance next_run by the configured interval,
        and record the outcome (status/activity_id) of that run — see the
        resource_schedules migration comment for why."""
        from datetime import timezone
        now = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            row = conn.execute(
                "SELECT schedule FROM resource_schedules "
                "WHERE entity_type=? AND entity_slug=? AND analysis_id=?",
                (entity_type, entity_slug, analysis_id),
            ).fetchone()
            if not row:
                return
            next_run = self._next_run_iso(row["schedule"], enabled=True)
            conn.execute(
                "UPDATE resource_schedules SET last_run=?, next_run=?, "
                "last_run_status=?, last_run_activity_id=? "
                "WHERE entity_type=? AND entity_slug=? AND analysis_id=?",
                (now, next_run, status, activity_id, entity_type, entity_slug, analysis_id),
            )

    def get_schedules(self, entity_type: str, entity_slug: str) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM resource_schedules WHERE entity_type=? AND entity_slug=?",
                (entity_type, entity_slug),
            ).fetchall()
        return [dict(r) for r in rows]

    def list_all_schedules(self) -> list[dict]:
        """Every scheduled analysis across every resource — backs the Admin
        Schedules overview. Errors first (whatever needs follow-up surfaces
        immediately), then soonest-due, so the dashboard reads as a triage
        list rather than an alphabetical dump."""
        with self._conn() as conn:
            rows = conn.execute(
                """SELECT * FROM resource_schedules
                   ORDER BY CASE WHEN last_run_status = 'error' THEN 0 ELSE 1 END,
                            next_run ASC"""
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_schedule(self, entity_type: str, entity_slug: str, analysis_id: str) -> bool:
        """Remove a schedule entirely — returns False if none existed."""
        with self._conn() as conn:
            cur = conn.execute(
                "DELETE FROM resource_schedules WHERE entity_type=? AND entity_slug=? AND analysis_id=?",
                (entity_type, entity_slug, analysis_id),
            )
        return cur.rowcount > 0

    def pause_schedules(self, entity_type: str, entity_slug: str) -> list[dict]:
        """Disable every enabled schedule on one resource and return what was
        disabled (analysis_id, next_run) so `resume_schedules` can put it back
        exactly. For an experiment window: on 2026-09-11 the nightly
        RepoRefreshSurvey re-surveyed two of three experiment repos while a run
        was answering, so its rows described two states. Pausing and restoring
        keeps the schedule's own cadence — `save_schedule(enabled=True)` would
        recompute next_run from now and silently shift it by a period."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT analysis_id, next_run FROM resource_schedules "
                "WHERE entity_type=? AND entity_slug=? AND enabled=1",
                (entity_type, entity_slug),
            ).fetchall()
            saved = [dict(r) for r in rows]
            for r in saved:
                conn.execute(
                    "UPDATE resource_schedules SET enabled=0 "
                    "WHERE entity_type=? AND entity_slug=? AND analysis_id=?",
                    (entity_type, entity_slug, r["analysis_id"]),
                )
        return saved

    def resume_schedules(self, entity_type: str, entity_slug: str, saved: list[dict]) -> int:
        """Re-enable the schedules `pause_schedules` returned, with their
        original next_run. A next_run already in the past simply becomes due,
        which is the scheduler's normal case after downtime."""
        n = 0
        with self._conn() as conn:
            for r in saved:
                cur = conn.execute(
                    "UPDATE resource_schedules SET enabled=1, next_run=? "
                    "WHERE entity_type=? AND entity_slug=? AND analysis_id=?",
                    (r.get("next_run") or "", entity_type, entity_slug, r["analysis_id"]),
                )
                n += cur.rowcount
        return n

    def get_due_schedules(self) -> list[dict]:
        """Return all enabled schedules that are past their next_run time."""
        from datetime import timezone
        now = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM resource_schedules WHERE enabled=1 AND next_run != '' AND next_run <= ?",
                (now,),
            ).fetchall()
        return [dict(r) for r in rows]

    def add(self, project: Project) -> None:
        data = {
            **asdict(project),
            "collections": json.dumps(project.collections),
            "extra_docs_paths": json.dumps(project.extra_docs_paths),
        }
        data["slug"] = self._normalize_slug(data["slug"])
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO projects (
                    slug, display_name, github_url, description, homepage_url,
                    docs_url, github_token_encrypted, collections, status,
                    last_indexed_at, last_stats_fetched_at, last_commit_sha,
                    last_surveyed_at, last_profiled_at, created_at, error_message, subproject_path,
                    parent_slug, extra_docs_paths, egeria_asset_guid,
                    governance_state, group_slug
                ) VALUES (
                    :slug, :display_name, :github_url, :description, :homepage_url,
                    :docs_url, :github_token_encrypted, :collections, :status,
                    :last_indexed_at, :last_stats_fetched_at, :last_commit_sha,
                    :last_surveyed_at, :last_profiled_at, :created_at, :error_message, :subproject_path,
                    :parent_slug, :extra_docs_paths, :egeria_asset_guid,
                    :governance_state, :group_slug
                )""",
                data,
            )
        if project.github_url:
            self._reconcile_disposition_on_import(project.github_url, data["slug"])

    def _reconcile_disposition_on_import(self, github_url: str, real_slug: str) -> None:
        """A repo's disposition can be set before it's ever imported (a
        discovery-search candidate), keyed provisionally by a github_url-
        derived slug (`resolve_repo_entity_slug`'s fallback). If it's later
        imported under a genuinely different slug — a manual override, or a
        collision-avoidance rename — that provisional row is now orphaned:
        nothing at the real slug, and a stale one still sitting under the
        guess. Re-key it here, at the one place every import path (org
        importer, CLI, manual "add project") funnels through.

        A no-op in the overwhelmingly common case (no row was ever set for
        this repo pre-import, or the guessed slug already matches). Merges
        rather than overwrites if a row somehow already exists at
        real_slug too (shouldn't happen — real_slug wasn't registered a
        moment ago — but favor the already-real row over the guess rather
        than raise, since this runs inside `add()`'s success path and a
        disposition mismatch is not a reason to fail the import)."""
        from resource_explorer.github.org_importer import _url_to_slug

        guessed_slug = _url_to_slug(github_url)
        if guessed_slug == real_slug:
            return
        with self._conn() as conn:
            existing = conn.execute(
                "SELECT 1 FROM repo_dispositions WHERE entity_type = 'repo' AND entity_slug = ?",
                (guessed_slug,),
            ).fetchone()
            if not existing:
                return
            real_exists = conn.execute(
                "SELECT 1 FROM repo_dispositions WHERE entity_type = 'repo' AND entity_slug = ?",
                (real_slug,),
            ).fetchone()
            if real_exists:
                # The real slug already has its own disposition row (set
                # directly against it, somehow, before this import) — leave
                # it alone and drop the stale guess rather than clobber it.
                conn.execute(
                    "DELETE FROM repo_dispositions WHERE entity_type = 'repo' AND entity_slug = ?",
                    (guessed_slug,),
                )
            else:
                conn.execute(
                    "UPDATE repo_dispositions SET entity_slug = ?, project_slug = ? "
                    "WHERE entity_type = 'repo' AND entity_slug = ?",
                    (real_slug, real_slug, guessed_slug),
                )
            conn.execute(
                "UPDATE repo_disposition_history SET entity_slug = ? "
                "WHERE entity_type = 'repo' AND entity_slug = ?",
                (real_slug, guessed_slug),
            )
        log.info(
            "registry: reconciled disposition for %s from provisional slug '%s' to real slug '%s'",
            github_url, guessed_slug, real_slug,
        )

    @staticmethod
    def _normalize_slug(slug: str) -> str:
        return slug.replace("-", "_").lower()

    def get(self, slug: str) -> Project | None:
        normalized = self._normalize_slug(slug)
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM projects WHERE slug = ?", (normalized,)).fetchone()
        return self._row_to_project(row) if row else None

    def list_all(self, governance_state: str | None = None) -> list[Project]:
        with self._conn() as conn:
            query = "SELECT * FROM projects WHERE 1=1"
            params = []
            if governance_state:
                query += " AND governance_state = ?"
                params.append(governance_state)
            query += " ORDER BY display_name"
            rows = conn.execute(query, tuple(params)).fetchall()
        return [self._row_to_project(r) for r in rows]

    def update_status(self, slug: str, status: ProjectStatus, error: str = "") -> None:
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            conn.execute(
                "UPDATE projects SET status = ?, error_message = ? WHERE slug = ?",
                (status.value, error, slug),
            )

    def update_indexed_at(self, slug: str, collections: list[str]) -> None:
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            conn.execute(
                "UPDATE projects SET last_indexed_at = ?, collections = ? WHERE slug = ?",
                (datetime.utcnow().isoformat(), json.dumps(collections), slug),
            )

    def set_project_collections(self, slug: str, collections: list[str]) -> None:
        """Set a project's collections list without touching `last_indexed_at`: a rebuild prunes and extends the list
        around its swap (reindex.py), and only its final step says the project was indexed."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            conn.execute("UPDATE projects SET collections = ? WHERE slug = ?", (json.dumps(collections), slug))

    def update_extra_docs_paths(self, slug: str, paths: list[str]) -> None:
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            conn.execute(
                "UPDATE projects SET extra_docs_paths = ? WHERE slug = ?",
                (json.dumps(paths), slug),
            )

    def update_commit_sha(self, slug: str, sha: str) -> None:
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            conn.execute(
                "UPDATE projects SET last_commit_sha = ? WHERE slug = ?",
                (sha, slug),
            )

    def update_project_surveyed_at(self, slug: str) -> None:
        """Update the last_surveyed_at timestamp for a repo — mirrors
        update_database_surveyed_at(). Any survey (coarse scan or deep),
        not just a full one, counts as "surveyed"."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            conn.execute(
                "UPDATE projects SET last_surveyed_at = ? WHERE slug = ?",
                (datetime.utcnow().isoformat(), slug),
            )

    def update_project_profiled_at(self, slug: str) -> None:
        """Update the last_profiled_at timestamp — set by a successful
        Coarse Profile refresh (IngestionPipeline.refresh_profile()), the
        one Scouting-tier action with no staleness signal at all before
        this existed. Mirrors update_project_surveyed_at()'s pattern."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            conn.execute(
                "UPDATE projects SET last_profiled_at = ? WHERE slug = ?",
                (datetime.utcnow().isoformat(), slug),
            )

    def update_project_homepage(self, slug: str, homepage_url: str) -> None:
        """Record the project's external website — set by HomepageSurveyor.

        Deliberately writes `projects.homepage_url` rather than the `homepage`
        column on project_stats: that column is StatsFetcher's, refreshed
        wholesale from the GitHub API on every stats run, so a value the
        surveyor *derived* (from pyproject/package.json/README when GitHub's own
        field is empty) would be silently discarded on the next fetch. Keeping
        the derived answer on the project row means the two sources coexist —
        GitHub's declared homepage stays authoritative in stats, and this holds
        the best answer we have however it was found.
        """
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            conn.execute(
                "UPDATE projects SET homepage_url = ? WHERE slug = ?",
                (homepage_url, slug),
            )

    def update_project_docs_url(self, slug: str, docs_url: str) -> None:
        """Record the project's documentation site -- set by HomepageSurveyor.

        Sits beside update_project_homepage and for the same reason: it writes
        `projects.docs_url`, which a stats refresh never touches. An empty string
        is a real value (the sources were read and none names documentation) and
        clears an earlier answer; the caller must not pass "" for "could not read".
        """
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            conn.execute(
                "UPDATE projects SET docs_url = ? WHERE slug = ?",
                (docs_url, slug),
            )

    def update_github_url(self, slug: str, github_url: str) -> None:
        """Change which repository this slug points at.

        SQL-only — does not touch pgvector or reset collections/
        last_indexed_at. Callers MUST go through repair.change_github_url()
        instead of calling this directly: the old content still sits in
        this repo's collections, embedded from the repo the URL *used* to
        point at, and nothing here makes that stale state unreachable. See
        repair.py's docstring for why that has to be a forced invalidation
        or a refusal, never silent.
        """
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            conn.execute(
                "UPDATE projects SET github_url = ? WHERE slug = ?",
                (github_url, slug),
            )

    def invalidate_indexing(self, slug: str) -> None:
        """Reset a repo to the same "not yet indexed" state a freshly-added
        repo starts in — collections=[], last_indexed_at="". Used by
        repair.change_github_url() after the old collections have been
        dropped, so the repo doesn't keep advertising content that came
        from a URL it no longer points at. Reuses the existing "never
        indexed" representation rather than inventing a new status value,
        so every UI path that already knows how to say "index this repo"
        handles the post-URL-change state for free.
        """
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            conn.execute(
                "UPDATE projects SET collections = '[]', last_indexed_at = '' WHERE slug = ?",
                (slug,),
            )

    def update_ingestion_stats(self, slug: str, file_count: int, lines_of_code: int) -> None:
        """Update the most recent project_stats row with counts from actual ingestion."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            row = conn.execute(
                "SELECT id FROM project_stats WHERE project_slug = ? ORDER BY id DESC LIMIT 1",
                (slug,),
            ).fetchone()
            if row:
                conn.execute(
                    "UPDATE project_stats SET ingestion_file_count = ?, ingestion_lines_of_code = ? WHERE id = ?",
                    (file_count, lines_of_code, row["id"]),
                )
            else:
                conn.execute(
                    "INSERT INTO project_stats (project_slug, fetched_at, ingestion_file_count, ingestion_lines_of_code) "
                    "VALUES (?, ?, ?, ?)",
                    (slug, datetime.utcnow().isoformat(), file_count, lines_of_code),
                )

    def upsert_code_symbols(self, resource_slug: str, symbols: list) -> None:
        """Insert or replace extracted code symbols, and derive+write
        inherits_from relationship rows from each class-kind symbol's
        `bases` list in the same call — mirroring Egeria Advisor's own
        CodeSymbolStore.upsert_symbols(), which does both in one pass (see
        AST-ownership-transfer plan Phase 3). symbols is a list of
        CodeSymbol dataclasses (resource_explorer/ingestion/code_symbol_extractor.py).
        """
        if not symbols:
            return
        slug = self._normalize_slug(resource_slug)
        rows = [
            (
                slug, s.file_path, s.language, s.kind, s.name, s.qualified_name,
                s.signature, s.docstring, "", s.start_line, s.end_line,
                s.parent_class, s.return_type, int(s.is_private), int(s.is_async), s.complexity,
                getattr(s, "file_role", None),
            )
            for s in symbols
        ]
        relationships = [
            (slug, "inherits_from", s.qualified_name, base)
            for s in symbols if s.kind == "class"
            for base in (s.bases or [])
        ]
        with self._conn() as conn:
            conn.executemany(
                """INSERT INTO project_code_symbols
                   (project_slug, file_path, language, kind, name, qualified_name,
                    signature, docstring, summary, start_line, end_line,
                    parent_class, return_type, is_private, is_async, complexity, file_role)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(project_slug, file_path, qualified_name)
                   DO UPDATE SET
                     language=excluded.language, kind=excluded.kind, name=excluded.name,
                     signature=excluded.signature, docstring=excluded.docstring,
                     start_line=excluded.start_line, end_line=excluded.end_line,
                     parent_class=excluded.parent_class, return_type=excluded.return_type,
                     is_private=excluded.is_private, is_async=excluded.is_async,
                     complexity=excluded.complexity, file_role=excluded.file_role""",
                rows,
            )
            if relationships:
                conn.executemany(
                    """INSERT INTO project_code_relationships
                       (project_slug, relationship_type, source_name, target_name)
                       VALUES (?, ?, ?, ?)
                       ON CONFLICT(project_slug, relationship_type, source_name, target_name)
                       DO NOTHING""",
                    relationships,
                )

    def clear_code_symbols(self, resource_slug: str, language: str | None = None) -> None:
        """Remove symbol (and, when clearing a whole project, relationship)
        entries. Relationships aren't language-tagged themselves, so a
        language-filtered clear leaves them alone — they get reconciled
        naturally on the next full upsert_code_symbols() call for that
        project via ON CONFLICT DO NOTHING (stale target names, e.g. from a
        renamed/removed base class, are a known accepted gap — see migration
        plan decision D3, matching Egeria Advisor's own equivalent behavior)."""
        slug = self._normalize_slug(resource_slug)
        with self._conn() as conn:
            if language:
                conn.execute(
                    "DELETE FROM project_code_symbols WHERE project_slug = ? AND language = ?",
                    (slug, language),
                )
            else:
                conn.execute(
                    "DELETE FROM project_code_symbols WHERE project_slug = ?", (slug,)
                )
                conn.execute(
                    "DELETE FROM project_code_relationships WHERE project_slug = ?", (slug,)
                )

    def upsert_code_markers(self, resource_slug: str, markers: list) -> None:
        """Insert extracted code markers (route/annotation registrations —
        DESIGN-INTERFACE-SURFACE-IMPLEMENTED-RUNG.md §3.1). markers is a list
        of CodeMarker dataclasses (resource_explorer/ingestion/
        code_symbol_extractor.py). No UNIQUE constraint / ON CONFLICT here,
        unlike project_code_symbols: one symbol legitimately carries several
        registrations (`@app.get(...)` and `@app.post(...)` on the same
        handler), so plain INSERT after clear_code_markers()'s per-language
        DELETE is the whole rewrite — no upsert to merge."""
        if not markers:
            return
        slug = self._normalize_slug(resource_slug)
        rows = [
            (
                slug, m.file_path, m.start_line, m.language, m.marker_kind,
                m.framework, m.interface_kind, m.detail, m.qualified_name,
                getattr(m, "file_role", None),
            )
            for m in markers
        ]
        with self._conn() as conn:
            conn.executemany(
                """INSERT INTO project_code_markers
                   (project_slug, file_path, start_line, language, marker_kind,
                    framework, interface_kind, detail, qualified_name, file_role)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                rows,
            )

    def clear_code_markers(self, resource_slug: str, language: str | None = None) -> None:
        """Remove marker rows — mirrors clear_code_symbols exactly (delete-
        then-reinsert per language keeps a rerun from accumulating stale
        duplicate markers)."""
        slug = self._normalize_slug(resource_slug)
        with self._conn() as conn:
            if language:
                conn.execute(
                    "DELETE FROM project_code_markers WHERE project_slug = ? AND language = ?",
                    (slug, language),
                )
            else:
                conn.execute(
                    "DELETE FROM project_code_markers WHERE project_slug = ?", (slug,)
                )

    def get_code_markers(self, resource_slug: str, interface_kind: str | None = None) -> list[dict]:
        """Marker rows for a project, optionally filtered to one
        interface_kind — interface_surface's primary read path."""
        slug = self._normalize_slug(resource_slug)
        with self._conn() as conn:
            if interface_kind:
                rows = conn.execute(
                    "SELECT file_path, start_line, language, marker_kind, framework, "
                    "interface_kind, detail, qualified_name FROM project_code_markers "
                    "WHERE project_slug = ? AND interface_kind = ?",
                    (slug, interface_kind),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT file_path, start_line, language, marker_kind, framework, "
                    "interface_kind, detail, qualified_name FROM project_code_markers "
                    "WHERE project_slug = ?",
                    (slug,),
                ).fetchall()
        return [dict(r) for r in rows]

    def get_code_symbol_file_paths(self, resource_slug: str) -> list[str]:
        """Distinct file paths with at least one indexed code symbol —
        D2(c) (docs/repo-survey-catalog-completion-plan.md): a confirmed
        duplicate, hand-rolled independently by both
        sub_surveyors/file_structure.py (top-level directory breakdown) and
        sub_surveyors/security_hygiene.py (security-file presence check)
        before this method existed."""
        slug = self._normalize_slug(resource_slug)
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT DISTINCT file_path FROM project_code_symbols WHERE project_slug = ?",
                (slug,),
            ).fetchall()
        return [r["file_path"] for r in rows]

    def get_code_relationships(
        self, resource_slug: str, relationship_type: str = "inherits_from"
    ) -> list[dict]:
        """All relationship rows for a project, e.g. for CodeIntelAgent-style
        inheritance/hierarchy queries."""
        slug = self._normalize_slug(resource_slug)
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT source_name, target_name FROM project_code_relationships "
                "WHERE project_slug = ? AND relationship_type = ?",
                (slug, relationship_type),
            ).fetchall()
        return [dict(r) for r in rows]

    def upsert_contributor_stats(self, resource_slug: str, rows: list[dict]) -> None:
        """Insert or replace aggregated per-contributor stats for a time period."""
        if not rows:
            return
        slug = self._normalize_slug(resource_slug)
        with self._conn() as conn:
            conn.executemany(
                """INSERT INTO project_contributor_stats
                   (project_slug, period_start, period_end, author_email, author_name,
                    commits, additions, deletions, tier)
                   VALUES (:project_slug, :period_start, :period_end, :author_email, :author_name,
                           :commits, :additions, :deletions, :tier)
                   ON CONFLICT(project_slug, period_start, period_end, author_email)
                   DO UPDATE SET
                     author_name=excluded.author_name,
                     commits=excluded.commits,
                     additions=excluded.additions,
                     deletions=excluded.deletions,
                     tier=excluded.tier""",
                [{**r, "project_slug": slug} for r in rows],
            )

    # ── contributor lists, kept per fetch (PROJECT_CONTRIBUTORS_DDL) ─────────────────────────────────────────────────

    _CONTRIBUTOR_COLUMNS = ("rank", "login", "display_name", "author_email", "commits", "share", "is_bot")

    def write_contributor_fetch(self, resource_slug: str, list_window: str, fetched_at: str, rows: list[dict], *,
                                total: int, lookback_days: int | None, source: str, capped: str = "",
                                keep_fetches: int = 5, meta: dict | None = None, keep_also: str = "") -> list[int]:
        """Store ONE fetch of one list, all or none (one transaction): the fetch's own row at rank 0 (`commits` =
        `total`), then `rows` (each with rank >= 1), then remove the fetches of this list older than the newest
        `keep_fetches`, never the fetch at `keep_also` (the newest successful one, kept behind a run of refusals).
        Returns the ids written, the fetch row first.

        `meta` is the fetch's status, stored as JSON in the rank-0 row's `display_name` (that row has no person):
        `status` (ok / not_permitted / failed / not_enough_calls), the reset time and error words of a refusal, the
        non-bot total and the identities merged. A refusal is a rank-0 row with no contributor rows."""
        slug = self._normalize_slug(resource_slug)
        cols = ("project_slug", "list_window", *self._CONTRIBUTOR_COLUMNS, "fetched_at", "lookback_days", "source",
                "capped")
        sql = f"INSERT INTO project_contributors ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})"
        head = {"rank": 0, "login": "", "display_name": json.dumps(meta, sort_keys=True) if meta else "",
                "author_email": "", "commits": int(total), "share": 1.0 if total else 0.0, "is_bot": 0}
        ids: list[int] = []
        with self._conn() as conn:
            for r in [head, *rows]:
                values = (slug, list_window, int(r["rank"]), r.get("login") or "", r.get("display_name") or "",
                          r.get("author_email") or "", int(r.get("commits") or 0), float(r.get("share") or 0.0),
                          1 if r.get("is_bot") else 0, fetched_at, lookback_days, source, capped or "")
                conn.execute(sql, values)
                got = conn.execute(
                    "SELECT id FROM project_contributors WHERE project_slug = ? AND list_window = ? "
                    "AND fetched_at = ? AND rank = ?", (slug, list_window, fetched_at, int(r["rank"]))).fetchone()
                ids.append(int(got["id"]))
            kept = [r["fetched_at"] for r in conn.execute(
                "SELECT DISTINCT fetched_at FROM project_contributors WHERE project_slug = ? AND list_window = ? "
                "ORDER BY fetched_at DESC", (slug, list_window)).fetchall()]
            for old in kept[max(keep_fetches, 1):]:
                if keep_also and old == keep_also:
                    continue
                conn.execute("DELETE FROM project_contributors WHERE project_slug = ? AND list_window = ? "
                             "AND fetched_at = ?", (slug, list_window, old))
        return ids

    _CONTRIBUTOR_SELECT = ("SELECT id, project_slug, list_window, rank, login, display_name, author_email, commits, "
                           "share, is_bot, fetched_at, lookback_days, source, capped FROM project_contributors ")

    def contributor_fetch_heads(self, resource_slug: str, list_window: str) -> list[dict]:
        """The rank-0 row of every kept fetch of one list, newest first; [] when never fetched."""
        slug = self._normalize_slug(resource_slug)
        with self._conn() as conn:
            rows = conn.execute(
                self._CONTRIBUTOR_SELECT + "WHERE project_slug = ? AND list_window = ? AND rank = 0 "
                "ORDER BY fetched_at DESC", (slug, list_window)).fetchall()
        return [dict(r) for r in rows]

    def contributor_fetch_rows(self, resource_slug: str, list_window: str, fetched_at: str) -> list[dict]:
        """Every row of one fetch of one list, by rank (rank 0, the fetch's own row, first)."""
        slug = self._normalize_slug(resource_slug)
        with self._conn() as conn:
            rows = conn.execute(
                self._CONTRIBUTOR_SELECT + "WHERE project_slug = ? AND list_window = ? AND fetched_at = ? "
                "ORDER BY rank", (slug, list_window, fetched_at)).fetchall()
        return [dict(r) for r in rows]

    def latest_contributor_fetch(self, resource_slug: str, list_window: str) -> list[dict]:
        """Every row of the newest fetch of one list, by rank (rank 0, the fetch's own row, first); [] when this list
        was never fetched for the repository. The newest fetch may be a refusal (a rank-0 row alone)."""
        heads = self.contributor_fetch_heads(resource_slug, list_window)
        if not heads:
            return []
        return self.contributor_fetch_rows(resource_slug, list_window, heads[0]["fetched_at"])

    def remove(self, slug: str) -> None:
        normalized = self._normalize_slug(slug)
        with self._conn() as conn:
            # Children before parent — every table below has a real FK to
            # projects.slug, which SQLite silently ignores by default
            # (foreign_keys pragma is off) but Postgres enforces. This was
            # ALSO incomplete on SQLite itself: project_dependencies,
            # project_file_type_counts, project_file_inventory,
            # project_egeria_surveys, and project_data_profiles were never
            # cleaned up here at all, silently leaking orphaned rows on every
            # remove() — invisible on SQLite (no FK enforcement to surface
            # it), a hard FK-violation crash on Postgres. Found live during
            # Phase 4 Postgres cutover testing; fixed for both backends.
            conn.execute("DELETE FROM project_stats WHERE project_slug = ?", (normalized,))
            conn.execute("DELETE FROM project_commits WHERE project_slug = ?", (normalized,))
            conn.execute("DELETE FROM project_code_symbols WHERE project_slug = ?", (normalized,))
            conn.execute("DELETE FROM project_code_relationships WHERE project_slug = ?", (normalized,))
            conn.execute("DELETE FROM project_code_markers WHERE project_slug = ?", (normalized,))
            conn.execute("DELETE FROM project_aliases WHERE project_slug = ?", (normalized,))
            conn.execute("DELETE FROM project_contributor_stats WHERE project_slug = ?", (normalized,))
            conn.execute("DELETE FROM project_contributors WHERE project_slug = ?", (normalized,))
            conn.execute("DELETE FROM repo_branch_runs WHERE slug = ?", (normalized,))
            conn.execute("DELETE FROM project_dependencies WHERE project_slug = ?", (normalized,))
            conn.execute("DELETE FROM project_file_type_counts WHERE project_slug = ?", (normalized,))
            conn.execute("DELETE FROM project_file_inventory WHERE project_slug = ?", (normalized,))
            conn.execute("DELETE FROM project_egeria_surveys WHERE project_slug = ?", (normalized,))
            conn.execute("DELETE FROM project_data_profiles WHERE project_slug = ?", (normalized,))
            # The generic analysis tables (analysis-kind extensibility redesign)
            # were added after the comment above was written and never added
            # here — the same omission recurring on the newer tables. Found
            # 2026-08-23 by the real-Postgres registry tier
            # (tests/test_integration_registry_pg.py) on its first run: every
            # project that has ever been surveyed has rows in at least one of
            # these, so remove() raised ForeignKeyViolation on Postgres for
            # effectively every real project — including via Admin's bulk
            # "delete locally". Invisible on SQLite even with the pragma on,
            # because these two DELETEs were simply missing rather than
            # mis-ordered. test_remove_deletes_from_every_table_with_a_fk
            # now enumerates the FKs so a future table cannot be forgotten.
            conn.execute("DELETE FROM project_analysis_findings WHERE project_slug = ?", (normalized,))
            conn.execute("DELETE FROM project_analysis_metrics WHERE project_slug = ?", (normalized,))
            # analysis_gaps (gaps.py, added alongside destinations.py) — same
            # omission this whole block documents, caught this time by
            # test_remove_deletes_from_every_table_with_a_fk on first run
            # rather than live, because that test now enumerates every FK to
            # projects.slug instead of relying on someone remembering to add
            # a line here.
            conn.execute("DELETE FROM analysis_gaps WHERE project_slug = ?", (normalized,))
            # The four superseded per-kind tables from Phase B. The analysis-kind
            # redesign (D3) deliberately kept them rather than dropping them, for
            # a soak period — so they still exist, still carry a FK, and still
            # hold data (measured 2026-08-23: 6 security-finding rows, 4
            # documentation-finding rows, 2 api-structure snapshots). Deprecated
            # is not gone: while the table exists, remove() has to clear it.
            conn.execute("DELETE FROM projects WHERE slug = ?", (normalized,))

    # Every table with a project_slug column, in the order the FK-declared
    # ones (see grep for `REFERENCES projects(slug)` — 17 of the 20 below)
    # need to be touched relative to the `projects` row itself: AFTER a new
    # `projects` row exists for new_slug, since a bare UPDATE of a child row
    # to project_slug=new_slug while only old_slug's parent row exists would
    # fail the FK check on Postgres. Doing the parent-row swap first (insert
    # new, repoint children, delete old) sidesteps needing DEFERRABLE
    # constraints or a temporary FK disable — neither of which this schema
    # declares. The three without a declared FK (project_published_
    # annotation_types, project_published_analyses, repo_dispositions) are
    # included anyway: rename must not silently orphan their rows just
    # because nothing enforces referential integrity on them.
    _PROJECT_SLUG_TABLES: tuple[str, ...] = (
        "project_stats", "project_commits", "project_code_symbols",
        "project_code_relationships", "project_code_markers", "project_aliases",
        "project_contributor_stats", "project_contributors", "conversation_history", "context_compiles",
        "project_dependencies", "project_file_type_counts",
        "project_file_inventory", "project_egeria_surveys",
        "project_published_annotation_types", "project_published_analyses",
        "project_data_profiles", "project_analysis_findings",
        "project_analysis_metrics", "analysis_gaps",
    )

    # Every table keyed by (entity_type, entity_slug) that can carry
    # entity_type='repo' rows. Unlike the tables above these have no FK to
    # `projects` at all (entity_type also covers 'database'/'filesystem'/
    # other kinds), so they can be updated in any order relative to the
    # `projects` row swap.
    _ENTITY_SLUG_TABLES: tuple[str, ...] = (
        "activity_log", "resource_context", "resource_tags",
        "resource_feedback", "resource_curator_notes", "resource_schedules",
        "survey_definition_cache", "egeria_linkage_status",
        "resource_working_set", "entity_egeria_project_context",
        "working_set_members", "notification_subscriptions",
        "architecture_component_verdicts", "architecture_materialized_components",
        "architecture_materialized_blueprints", "architecture_materialized_ports",
        # Joined this list 2026-09-22, when disposition's PK generalized from
        # github_url alone to (entity_type, entity_slug) — see
        # `_migrate_repo_dispositions_to_entity_key`. `repo_dispositions`
        # ALSO keeps its own project_slug-column UPDATE just below (a
        # separate, informational field, not the key), since that predates
        # and is independent of this list.
        "repo_dispositions", "repo_disposition_history",
    )

    def rename_project_slug(self, old_slug: str, new_slug: str, *,
                            new_collections_json: str | None = None) -> dict:
        """Rename a repo's slug across every table that carries it — the
        SQL-only half of a repair-operation rename. Does NOT touch pgvector
        (see repair.py's rename_repo(), which renames the owned collection
        tables first and only calls this once those renames have all
        succeeded — so a failure here never leaves a collection pointing at
        a slug the registry no longer has).

        Refuses (ValueError, no writes) rather than silently merging when:
          - old_slug is not registered
          - new_slug is already registered (including old_slug == new_slug
            after normalization, which would otherwise be a same-row no-op
            that looks like success but changed nothing)

        `projects.slug` is the PK every child table's project_slug is a
        soft-FK to (17 of 20 with a declared constraint — see
        _PROJECT_SLUG_TABLES' comment), so the swap goes: insert a new
        `projects` row under new_slug (copying every column, with
        `collections` already rewritten by the caller to its
        renamed-collection-table names), repoint every child row from
        old_slug to new_slug, THEN delete the old `projects` row — never the
        reverse, or Postgres rejects the child UPDATEs with a dangling FK.
        """
        old = self._normalize_slug(old_slug)
        new = self._normalize_slug(new_slug)
        if not self.exists(old):
            raise ValueError(f"repo '{old_slug}' is not registered")
        if old == new:
            raise ValueError(f"new slug '{new}' is the same as the current slug")
        if self.exists(new):
            raise ValueError(f"a repo with slug '{new}' already exists")

        touched: dict[str, int] = {}
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM projects WHERE slug = ?", (old,)).fetchone()
            cols = [k for k in row.keys() if k != "slug"]
            values = [new] + [
                new_collections_json if (c == "collections" and new_collections_json is not None)
                else row[c]
                for c in cols
            ]
            placeholders = ", ".join(["?"] * len(values))
            conn.execute(
                f"INSERT INTO projects (slug, {', '.join(cols)}) VALUES ({placeholders})",
                values,
            )

            for table in self._PROJECT_SLUG_TABLES:
                cur = conn.execute(
                    f"UPDATE {table} SET project_slug = ? WHERE project_slug = ?", (new, old)
                )
                touched[table] = cur.rowcount
            for table in self._ENTITY_SLUG_TABLES:
                cur = conn.execute(
                    f"UPDATE {table} SET entity_slug = ? WHERE entity_type = 'repo' AND entity_slug = ?",
                    (new, old),
                )
                touched[table] = cur.rowcount
            cur = conn.execute(
                "UPDATE sub_resources SET resource_slug = ? WHERE resource_type = 'repo' AND resource_slug = ?",
                (new, old),
            )
            touched["sub_resources"] = cur.rowcount
            cur = conn.execute(
                "UPDATE repo_dispositions SET project_slug = ? WHERE project_slug = ?", (new, old)
            )
            touched["repo_dispositions"] = cur.rowcount
            # Sub-projects (subproject_path monorepo entries) point back at
            # their parent by slug — the parent row itself was already
            # re-inserted above, but children still say parent_slug=old.
            cur = conn.execute(
                "UPDATE projects SET parent_slug = ? WHERE parent_slug = ?", (new, old)
            )
            touched["projects.parent_slug"] = cur.rowcount

            conn.execute("DELETE FROM projects WHERE slug = ?", (old,))
        return touched

    # ── alias management ──────────────────────────────────────────────────────

    def add_alias(self, alias: str, slug: str, confirmed_by: str = "user") -> None:
        """Store an alias → slug mapping. Alias is normalized (lowercase, spaces→underscores)."""
        normalized = alias.lower().replace(" ", "_").replace("-", "_")
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO project_aliases (alias, project_slug, confirmed_by, created_at) "
                "VALUES (?, ?, ?, ?) "
                "ON CONFLICT (alias) DO UPDATE SET "
                "project_slug = excluded.project_slug, confirmed_by = excluded.confirmed_by, "
                "created_at = excluded.created_at",
                (normalized, self._normalize_slug(slug), confirmed_by, datetime.utcnow().isoformat()),
            )

    def remove_alias(self, alias: str) -> bool:
        """Delete an alias. Returns True if a row was deleted."""
        normalized = alias.lower().replace(" ", "_").replace("-", "_")
        with self._conn() as conn:
            cursor = conn.execute("DELETE FROM project_aliases WHERE alias = ?", (normalized,))
            return cursor.rowcount > 0

    def resolve_alias(self, term: str) -> str | None:
        """Look up a term in the alias table; return the project slug or None."""
        normalized = term.lower().replace(" ", "_").replace("-", "_")
        with self._conn() as conn:
            row = conn.execute(
                "SELECT project_slug FROM project_aliases WHERE alias = ?", (normalized,)
            ).fetchone()
        return row["project_slug"] if row else None

    def list_aliases(self, slug: str | None = None) -> list[dict]:
        """Return all aliases, optionally filtered to a single project."""
        with self._conn() as conn:
            if slug:
                rows = conn.execute(
                    "SELECT alias, project_slug, confirmed_by, created_at FROM project_aliases "
                    "WHERE project_slug = ? ORDER BY alias",
                    (self._normalize_slug(slug),),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT alias, project_slug, confirmed_by, created_at FROM project_aliases "
                    "ORDER BY project_slug, alias"
                ).fetchall()
        return [dict(r) for r in rows]

    def fuzzy_candidate(self, query: str, *, exclude_slug: str | None = None,
                        min_term_len: int = 0) -> tuple[str, str] | None:
        """
        Return (display_term, resource_slug) if a phrase in the query fuzzy-matches a resource
        (repo, database or file system). Uses difflib at 0.70 cutoff. Tries 1–4-word ngrams
        ordered longest-first. Returns None when no confident match exists.

        exclude_slug: a phrase whose best match is this resource is skipped (a chat scoped to
        that resource is not told it meant itself). min_term_len: ignore shorter phrases.
        """
        import difflib
        q = query.lower()
        candidates: dict[str, str] = {}  # normalized_name → slug

        def _add(slug: str, display_name: str) -> None:
            candidates[slug.lower()] = slug
            if display_name:
                key = display_name.lower().replace("-", "_").replace(" ", "_")
                candidates[key] = slug

        for p in self.list_all():
            _add(p.slug, p.display_name)
        for d in self.list_databases():
            _add(d.slug, d.display_name)
        for f in self.list_filesystems():
            _add(f.slug, f.display_name)
        if not candidates:
            return None
        words = q.split()
        for n in range(min(4, len(words)), 0, -1):
            for i in range(len(words) - n + 1):
                term = "_".join(words[i:i + n])
                if len(term) < min_term_len:
                    continue
                matches = difflib.get_close_matches(term, list(candidates.keys()), n=1, cutoff=0.70)
                if matches:
                    if exclude_slug and candidates[matches[0]] == exclude_slug:
                        continue
                    display_term = " ".join(words[i:i + n])
                    return display_term, candidates[matches[0]]
        return None

    # ── file type counts (from surveyor) ─────────────────────────────────────

    def upsert_file_type_counts(
        self,
        slug: str,
        counts: dict[str, int],
        source: str = "extension",
        details: dict[str, dict] | None = None,
    ) -> None:
        """Append a new survey run's file-type counts. Historical runs are kept for trending.

        details: optional per-label breakdown dict (e.g. {"Other": {".toml": 5, ".yaml": 3}})
        """
        slug = self._normalize_slug(slug)
        surveyed_at = now_utc_iso()
        details = details or {}
        with self._conn() as conn:
            conn.executemany(
                "INSERT INTO project_file_type_counts "
                "(project_slug, surveyed_at, type_label, file_count, source, details_json) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                [
                    (slug, surveyed_at, label, count, source,
                     json.dumps(details[label]) if label in details else None)
                    for label, count in counts.items()
                ],
            )

    def query_file_type_counts(self, slug: str) -> list[dict]:
        """Return the most recent survey run's file-type counts, ordered by count desc.
        Each row includes surveyed_at so callers can display when the survey ran."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            latest_ts = conn.execute(
                "SELECT MAX(surveyed_at) FROM project_file_type_counts WHERE project_slug = ?",
                (slug,),
            ).fetchone()[0]
            if not latest_ts:
                return []
            rows = conn.execute(
                "SELECT type_label, file_count, source, surveyed_at, details_json "
                "FROM project_file_type_counts "
                "WHERE project_slug = ? AND surveyed_at = ? ORDER BY file_count DESC",
                (slug, latest_ts),
            ).fetchall()
        return [dict(r) for r in rows]

    def query_file_type_history(self, slug: str) -> list[dict]:
        """Return one row per survey run with total file count and timestamp, for trending."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            # MAX(source), not a bare `source` — SQLite's lax GROUP BY (any
            # selected column not in GROUP BY silently picks *a* row's value)
            # let this slide; Postgres correctly rejects it. source is
            # expected constant per surveyed_at run, so MAX just reproduces
            # SQLite's old behavior explicitly, without changing the
            # docstring's "one row per survey run" grouping granularity by
            # also grouping on source.
            rows = conn.execute(
                "SELECT surveyed_at, SUM(file_count) as total_files, MAX(source) as source "
                "FROM project_file_type_counts WHERE project_slug = ? "
                "GROUP BY surveyed_at ORDER BY surveyed_at ASC",
                (slug,),
            ).fetchall()
        return [dict(r) for r in rows]

    # ── full file inventory ───────────────────────────────────────────────────

    def upsert_file_inventory(
        self,
        slug: str,
        paths_with_sizes: list[tuple[str, int]],
        modes_by_path: dict[str, str] | None = None,
    ) -> None:
        """Replace the file inventory for a project (called during add/refresh).

        modes_by_path is optional and additive — a caller with no git-tree
        mode data (e.g. a purely local filesystem walk) simply omits it and
        every row gets file_mode='' (Assessment sub-resource cataloging
        plan, D9 Tier 1)."""
        from resource_explorer.ingestion.vendored import provenance
        from resource_explorer.surveyors import run_cancellation, step_cost_observer

        slug = self._normalize_slug(slug)
        indexed_at = datetime.utcnow().isoformat()
        modes_by_path = modes_by_path or {}
        # TR-62b: this replace runs mid-step, so the check before the step started cannot cover it. Checked
        # immediately before the DELETE: a cancelled run leaves the previous inventory exactly as it was.
        run_cancellation.raise_if_cancelled("replacing project_file_inventory")
        written_by = step_cost_observer.current_flow_run() or None
        with self._conn() as conn:
            conn.execute(
                "DELETE FROM project_file_inventory WHERE project_slug = ?", (slug,)
            )
            conn.executemany(
                "INSERT INTO project_file_inventory "
                "(project_slug, file_path, file_size_bytes, indexed_at, file_mode, vendored, flow_run_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (slug, path, size, indexed_at, modes_by_path.get(path, ""), provenance(path), written_by)
                    for path, size in paths_with_sizes
                ],
            )

    def file_inventory_summary(self, slug: str) -> dict:
        """{total, own, vendored, generated, short} — the honest number beside
        the misleading one, and WHICH kind of not-own: vendored is a
        provenance claim, generated is the repository's own build output.
        Both are 0 for a project indexed before 2026-09-11 until it is
        re-indexed; one indexed between then and 2026-09-12 reports both
        kinds as vendored. `indexed_at` says when."""
        from resource_explorer.ingestion.vendored import GENERATED, VENDORED
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS total, "
                f"SUM(CASE WHEN COALESCE(vendored, 0) = {VENDORED} THEN 1 ELSE 0 END) AS vendored, "
                f"SUM(CASE WHEN COALESCE(vendored, 0) = {GENERATED} THEN 1 ELSE 0 END) AS generated, "
                "MAX(indexed_at) AS indexed_at "
                "FROM project_file_inventory WHERE project_slug = ?", (slug,)
            ).fetchone()
        row = dict(row) if not isinstance(row, dict) else row
        total = int(row.get("total") or 0)
        vendored = int(row.get("vendored") or 0)
        generated = int(row.get("generated") or 0)
        own = total - vendored - generated
        parts = [f"{total:,} files"]
        if vendored:
            parts.append(f"{vendored:,} vendored")
        if generated:
            parts.append(f"{generated:,} generated")
        return {"total": total, "own": own, "vendored": vendored, "generated": generated,
                "short": " · ".join(parts), "indexed_at": row.get("indexed_at") or ""}

    def get_file_inventory(self, slug: str) -> list[str]:
        """Return all file paths from the stored inventory for a project."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT file_path FROM project_file_inventory WHERE project_slug = ? AND COALESCE(vendored, 0) = 0",
                (slug,),
            ).fetchall()
        return [r["file_path"] for r in rows]

    def file_exists(self, slug: str, *candidate_paths: str) -> str | None:
        """Return the first of candidate_paths present in the file inventory
        (in the order given), or None if none exist. Assessment expansion
        plan B3 — an exact-filename lookup nothing in the registry offered
        before (get_file_inventory/get_file_inventory_with_sizes both
        return the whole per-repo list unfiltered); the table's existing
        UNIQUE(project_slug, file_path) constraint makes this an indexed,
        cheap point lookup rather than a full-list scan client-side."""
        if not candidate_paths:
            return None
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            placeholders = ",".join("?" * len(candidate_paths))
            rows = conn.execute(
                f"SELECT file_path FROM project_file_inventory "  # noqa: S608
                f"WHERE project_slug = ? AND COALESCE(vendored, 0) = 0 AND file_path IN ({placeholders})",
                (slug, *candidate_paths),
            ).fetchall()
        found = {r["file_path"] for r in rows}
        for path in candidate_paths:
            if path in found:
                return path
        return None

    def store_data_profiles(self, slug: str, profiles: list[dict]) -> None:
        """Upsert data-file profiles produced during ingestion.

        Each profile dict must have: file_path, format, row_count (int|None),
        col_count (int|None), schema_json (str|None), null_summary (str),
        file_size_bytes (int).
        """
        slug = self._normalize_slug(slug)
        profiled_at = datetime.utcnow().isoformat()
        with self._conn() as conn:
            conn.executemany(
                """INSERT INTO project_data_profiles
                   (project_slug, file_path, profiled_at, format,
                    row_count, col_count, schema_json, null_summary, file_size_bytes)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(project_slug, file_path) DO UPDATE SET
                     profiled_at=excluded.profiled_at,
                     format=excluded.format,
                     row_count=excluded.row_count,
                     col_count=excluded.col_count,
                     schema_json=excluded.schema_json,
                     null_summary=excluded.null_summary,
                     file_size_bytes=excluded.file_size_bytes""",
                [
                    (
                        slug,
                        p["file_path"],
                        profiled_at,
                        p["format"],
                        p.get("row_count"),
                        p.get("col_count"),
                        p.get("schema_json"),
                        p.get("null_summary", ""),
                        p.get("file_size_bytes", 0),
                    )
                    for p in profiles
                ],
            )

    def get_data_profiles(self, slug: str) -> list[dict]:
        """Return all stored data-file profiles for a project."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            rows = conn.execute(
                """SELECT file_path, format, row_count, col_count,
                          schema_json, null_summary, file_size_bytes, profiled_at
                   FROM project_data_profiles WHERE project_slug = ?
                   ORDER BY file_size_bytes DESC""",
                (slug,),
            ).fetchall()
        return [dict(r) for r in rows]

    # ── Generic per-analysis-kind findings/metrics storage ─────────────────
    # The two tables every NEW analysis kind should use — see the
    # analysis-kind extensibility redesign. `kind` is the discriminator
    # (e.g. "security_hygiene", "documentation", "data_profile",
    # "api_structure", and whatever's added next) — one physical table each,
    # not one per kind. Both still copy project_file_type_counts's append
    # pattern (no UNIQUE constraint, append-only, MAX(surveyed_at) = latest
    # batch) — only the "one table per kind" part changes, not the pattern
    # itself.

    def upsert_finding(
        self, slug: str, kind: str, findings: list[dict], surveyed_at: str | None = None,
        scope_locator: str = "", supersedes_previous: bool = False,
    ) -> None:
        """Append one survey run's findings for one analysis kind.
        findings: list of {check_name, label, summary="", confidence=100, detail: dict|None}.
        `check_name` is "what kind of check" (e.g. a security check name, a
        documentation finding_type); `label` is its value/classification
        (e.g. "pass"/"gap", or a quality label) — callers translate these
        back to whatever field names their own /results API response uses.
        scope_locator (repo scope-narrowing funnel plan, D5/D6): '' (default)
        = whole-resource, matching every pre-scope-aware caller unchanged;
        a non-empty value scopes this run's findings to one cataloged
        sub-resource, kept distinct from whole-resource findings under the
        same `kind` rather than mixed together.

        supersedes_previous (default False — opt-in per writer, docs/
        Backlog.md "a run that finds nothing retires the previous run's
        findings"): when True, this call is the caller's assertion that it
        IS the complete answer for (slug, kind, scope_locator) as of
        `surveyed_at`. Every earlier still-current row for that exact
        (slug, kind, scope_locator) is stamped `superseded_at = surveyed_at`
        BEFORE any new rows from this call are inserted — including when
        `findings` is empty, which is the whole point: the plain
        `if not findings: return` below writes nothing at all for a clean
        run, so query_findings() (which serves only the newest surveyed_at)
        keeps returning the previous run's rows forever. That is the exact
        defect found live 2026-09-13 in cve_scan: a 2026-09-01 run found a
        `click` advisory; the 2026-09-12 run found none, wrote zero rows,
        and the stale advisory kept answering as current for 12 days.
        `_architecture_doc_lens_results` (repo_survey_definition_adapter.py)
        hit the same shape earlier and fixed it READ-side with a `lens_run`
        marker row filtered on by the reader — this is the write-side
        version, generic across kinds instead of one reader's bespoke fix.

        Only correct for a caller whose SINGLE upsert_finding() call is the
        whole run's result set for that (slug, kind, scope_locator) — a kind
        written across several calls or several sub-surveyors must NOT set
        this, because superseding here would retire a sibling call's still-
        valid rows, not just this run's own previous ones.
        `architecture_recovery` is the standing example (see
        query_findings_all_runs' own docstring): two independent survey
        steps can each contribute evidence for the SAME scope_locator at
        different times, and are not required to run together.

        This never deletes a row. `query_findings()` — the "current answer"
        reader — excludes superseded rows; `query_findings_history_raw()`
        and `query_findings_all_runs()` are untouched by this column and
        keep returning every row ever written, superseded or not.

        Raises ValueError if `slug` isn't a registered project. Every known
        caller (SurveyOrchestrator.run(), run_survey_definition()) already
        validates this upfront the same way (registry.get(slug) is None ->
        reject), but this is the one choke point every surveyor's _persist()
        actually reaches — 2026-08-23 incident: an unregistered/stale slug
        got past whatever called this (bypassing those two guards, or racing
        a project deletion mid-run) and the plain INSERT below hit
        project_analysis_findings_project_slug_fkey, which the callers' own
        broad try/except-and-log-warning (e.g. SecurityHygieneSurveyor.
        _persist) silently absorbed as a generic warning instead of the
        actionable message this now gives them."""
        if not findings and not supersedes_previous:
            return
        slug = self._normalize_slug(slug)
        if self.get(slug) is None:
            raise ValueError(
                f"Cannot record '{kind}' analysis findings for project '{slug}' — "
                "no such project in the registry (it was never added, or was "
                "removed since this survey run started)."
            )
        surveyed_at = surveyed_at or now_utc_iso()
        # `surveyed_at` is the READ KEY, not a label: query_findings returns
        # only the rows at MAX(surveyed_at). A non-timestamp string therefore
        # shadows every real run FOREVER, because any word starting above '2'
        # sorts above every ISO timestamp this century.
        #
        # Not hypothetical. 3,269 rows written with the literal `'probe'` from
        # an ad-hoc session on 2026-08/09 made `architecture_doc_lens`
        # unreadable on five resources — query_findings returned the probe
        # batch and the 2026-09-01 run was invisible. Same shadowing failure
        # arch_lens.py's LENS_KIND comment documents, through a different
        # door: there a newer timestamp, here a word.
        if not re.match(r"^\d{4}-\d{2}-\d{2}", surveyed_at):
            raise ValueError(
                f"surveyed_at must be an ISO-8601 timestamp, got {surveyed_at!r}. "
                "It is the read key — query_findings returns only the rows at "
                "MAX(surveyed_at) — so a non-timestamp value permanently hides "
                f"every real run of '{kind}' for '{slug}'."
            )
        with self._conn() as conn:
            if supersedes_previous:
                # Stamp every still-current row for this EXACT (slug, kind,
                # scope_locator) as superseded, BEFORE inserting this run's
                # own rows below — including when `findings` is empty, which
                # is what lets a clean run retire a stale positive. Scoped
                # tightly (all three columns) so a scoped run's completeness
                # claim never reaches another scope's rows, and idempotent
                # (`superseded_at IS NULL` guard) so re-running this against
                # already-superseded rows is a no-op, not a timestamp churn.
                conn.execute(
                    "UPDATE project_analysis_findings SET superseded_at = :surveyed_at "
                    "WHERE project_slug = :project_slug AND kind = :kind "
                    "AND scope_locator = :scope_locator AND superseded_at IS NULL",
                    {
                        "surveyed_at": surveyed_at, "project_slug": slug,
                        "kind": kind, "scope_locator": scope_locator,
                    },
                )
            if not findings:
                return
            conn.executemany(
                "INSERT INTO project_analysis_findings "
                "(project_slug, kind, surveyed_at, check_name, label, summary, confidence, detail_json, scope_locator) "
                "VALUES (:project_slug, :kind, :surveyed_at, :check_name, :label, :summary, :confidence, :detail_json, :scope_locator)",
                [
                    {
                        "project_slug": slug, "kind": kind, "surveyed_at": surveyed_at,
                        "check_name": f["check_name"], "label": f["label"],
                        "summary": f.get("summary", ""), "confidence": f.get("confidence", 100),
                        "detail_json": json.dumps(f["detail"]) if f.get("detail") else None,
                        "scope_locator": scope_locator,
                    }
                    for f in findings
                ],
            )

    def mark_finding_guid(self, finding_id: int, guid: str) -> None:
        """Record the Egeria Annotation GUID one finding row was published as.

        docs/annotation-linking-plan.md Phase 1. `upsert_finding` stays
        insert-only; this is a separate, narrow write used only after a
        successful publish of the annotation that corresponds to this row.

        Deliberately a no-op on a falsy `guid` — this is the guard the plan's
        own Phase 1 verification names explicitly: a create that raised, or
        that returned a 200 with no `"guid"` key (see
        `annotation_props.publish_annotations`'s Q1 handling), must leave the
        row exactly as it was, not record an empty string that would then
        read as "we tried and got nothing" — indistinguishable from a real
        (if bafflingly empty) capture. The column's NULL default already
        means "no known GUID" for both a never-published row and a
        pre-migration one (see the migration's own comment); calling this
        with an empty guid would only add a third, pointless way to spell the
        same thing.

        What this method does NOT do: distinguish "never published" from
        "published, but the create failed" for a given row. That
        distinction is not stored on `project_analysis_findings` at all — for
        annotations published through the outbox, it lives on the
        corresponding `egeria_outbox` row's own `status`/`attempts`/
        `last_error` (a failed create there stays `pending`/`failed`/`dead`,
        never silently advances to `done`); the direct/no-registry publish
        path has no per-row failure record today (a failure there is logged
        and the loop continues — see `publish_annotations`), so for that path
        specifically "not yet published" and "published but failed" are
        genuinely indistinguishable after the fact. That gap is real,
        pre-existing to this method, and out of Phase 1's scope to close.
        """
        if not guid:
            return
        with self._conn() as conn:
            conn.execute(
                "UPDATE project_analysis_findings SET egeria_annotation_guid = ? WHERE id = ?",
                (guid, finding_id),
            )

    def upsert_gap(
        self, project_slug: str, analysis_id: str, gap_kind: str, check_name: str,
        sentence: str, evidence: dict | None = None, seen_at: str | None = None,
    ) -> int:
        """Record one sighting of a gap about the ANALYSIS, not the repository
        (SPEC-ACTIONABLE-AND-HONEST.md §3) — a disagreement between two
        measures, or a check that could not be established.

        Upsert keyed on (project_slug, analysis_id, gap_kind, check_name) —
        the identity index above enforces this at the database level too, so
        a caller cannot duplicate a gap even if it calls this twice for the
        same sighting. A repeat sighting bumps `last_seen_at` and refreshes
        `sentence`/`evidence_json` (the underlying measurement may have
        changed even though the gap itself has not); `first_seen_at` and any
        existing `resolved_at`/`rfa_activity_id` are left untouched, so a gap
        already worked stays that way until something explicitly clears it —
        this method never resolves a gap and never reopens one.

        Raises ValueError for an unregistered slug, same guard and reason as
        `upsert_finding` — this table carries the same FOREIGN KEY."""
        slug = self._normalize_slug(project_slug)
        if self.get(slug) is None:
            raise ValueError(
                f"Cannot record a gap for project '{slug}' — no such project "
                "in the registry."
            )
        seen_at = seen_at or datetime.utcnow().isoformat()
        evidence_json = json.dumps(evidence) if evidence else None
        with self._conn() as conn:
            existing = conn.execute(
                "SELECT id FROM analysis_gaps WHERE project_slug = ? AND analysis_id = ? "
                "AND gap_kind = ? AND check_name = ?",
                (slug, analysis_id, gap_kind, check_name),
            ).fetchone()
            if existing:
                conn.execute(
                    "UPDATE analysis_gaps SET last_seen_at = ?, sentence = ?, "
                    "evidence_json = ? WHERE id = ?",
                    (seen_at, sentence, evidence_json, existing["id"]),
                )
                return existing["id"]
            conn.execute(
                "INSERT INTO analysis_gaps "
                "(project_slug, analysis_id, gap_kind, check_name, sentence, "
                "evidence_json, first_seen_at, last_seen_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (slug, analysis_id, gap_kind, check_name, sentence, evidence_json,
                 seen_at, seen_at),
            )
            # Neither cursor wrapper exposes lastrowid across both dialects
            # (see PostgresCursorWrapper/SQLiteCursorWrapper above) — read the
            # id back by the same identity the unique index enforces, exactly
            # as the existing-row branch above already does.
            row = conn.execute(
                "SELECT id FROM analysis_gaps WHERE project_slug = ? AND analysis_id = ? "
                "AND gap_kind = ? AND check_name = ?",
                (slug, analysis_id, gap_kind, check_name),
            ).fetchone()
            return row["id"] if row else 0

    def list_gaps(self, project_slug: str) -> list[dict]:
        """Every unresolved-or-not gap for one project, newest-seen first.
        Includes resolved rows — a caller wanting only open ones filters on
        `resolved_at is None`, same convention as this file's other
        soft-delete/soft-resolve columns (`superseded_at`, `cleared_at`)."""
        slug = self._normalize_slug(project_slug)
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, project_slug, analysis_id, gap_kind, check_name, sentence, "
                "evidence_json, first_seen_at, last_seen_at, resolved_at, rfa_activity_id "
                "FROM analysis_gaps WHERE project_slug = ? ORDER BY last_seen_at DESC",
                (slug,),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["evidence"] = json.loads(d.pop("evidence_json") or "null") or {}
            except (TypeError, ValueError):
                d["evidence"] = {}
                d.pop("evidence_json", None)
            out.append(d)
        return out

    def get_gap(self, gap_id: int) -> dict | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT id, project_slug, analysis_id, gap_kind, check_name, sentence, "
                "evidence_json, first_seen_at, last_seen_at, resolved_at, rfa_activity_id "
                "FROM analysis_gaps WHERE id = ?",
                (gap_id,),
            ).fetchone()
        if not row:
            return None
        d = dict(row)
        try:
            d["evidence"] = json.loads(d.pop("evidence_json") or "null") or {}
        except (TypeError, ValueError):
            d["evidence"] = {}
            d.pop("evidence_json", None)
        return d

    def mark_gap_rfa(self, gap_id: int, rfa_activity_id: str) -> None:
        """Stamp the RFA raised for one gap. Never overwrites an existing
        stamp — the route calling this checks for one first and refuses with
        409 (same convention as outbox.py's retry route) rather than raising
        a second RFA for a gap already worked."""
        with self._conn() as conn:
            conn.execute(
                "UPDATE analysis_gaps SET rfa_activity_id = ? WHERE id = ?",
                (rfa_activity_id, gap_id),
            )

    def analysis_result_summary(self, slugs: list, kinds: list) -> dict:
        """Per (resource, analysis): is there stored output, and how old is it.

        TWO grouped queries for a whole matrix, instead of running each
        analysis's results reader. The readers are the expensive part —
        `architecture_recovery`'s reassembles and projects a candidate
        hierarchy, measured at 47s on a large repo — and a grid cell needs to
        know THAT there is output and WHEN it was measured, not what it says.

        Returns `{(slug, kind): {"rows": int, "measured_at": str}}`, from
        `project_analysis_findings` and `project_analysis_metrics` combined —
        an analysis may write to either or both.

        **This is a projection, not the full state.** It can tell
        "there is output" from "there is none"; it CANNOT tell `measured`
        from `partial`, because that distinction lives in the results dict's
        own `_status`, which only the reader produces. A caller must render
        the difference as "not read yet", never as a state it has not
        established — see FactLayer._state_for for the full determination.
        """
        if not slugs or not kinds:
            return {}
        out: dict = {}
        with self._conn() as conn:
            for table in ("project_analysis_findings", "project_analysis_metrics"):
                rows = conn.execute(
                    f"SELECT project_slug, kind, COUNT(*) AS n, MAX(surveyed_at) AS last_at "
                    f"FROM {table} "
                    f"WHERE project_slug IN ({','.join('?' * len(slugs))}) "
                    f"  AND kind IN ({','.join('?' * len(kinds))}) "
                    # Excluded BEFORE the MAX, not after. A non-timestamp
                    # label sorts above every real timestamp, so filtering the
                    # result would discard the row's true date along with it.
                    # `____-__-__%` is the ISO date shape in both SQLite and
                    # Postgres LIKE; `_` is one character in each.
                    # `____-__-__%` is the ISO date shape in both SQLite and
                    # Postgres LIKE. BOUND, not inlined: a literal `%` in the
                    # SQL text collides with psycopg's own parameter syntax.
                    f"  AND surveyed_at LIKE ? "
                    f"GROUP BY project_slug, kind",
                    (*slugs, *kinds, "____-__-__%"),
                ).fetchall()
                current = None
                if table == "project_analysis_findings":
                    # CURRENT rows only: the newest run per (resource, kind,
                    # scope), and not superseded. A bare COUNT(*) here added
                    # every run ever written, so a resource surveyed six times
                    # reported six runs' findings as the current answer
                    # (FINDINGS-SUPERSESSION-IMPLEMENTED.md). Same rule as
                    # query_findings(). Kinds in ALL_RUNS_FINDING_KINDS are read
                    # across runs by design, so only the superseded filter
                    # applies to them.
                    all_runs = tuple(ALL_RUNS_FINDING_KINDS)
                    current = {}
                    for c in conn.execute(
                        f"SELECT f.project_slug, f.kind, COUNT(*) AS n "
                        f"FROM {table} f "
                        f"JOIN (SELECT project_slug, kind, COALESCE(scope_locator, '') AS sl, "
                        f"             MAX(surveyed_at) AS ts "
                        f"      FROM {table} "
                        f"      WHERE project_slug IN ({','.join('?' * len(slugs))}) "
                        f"        AND kind IN ({','.join('?' * len(kinds))}) "
                        f"        AND surveyed_at LIKE ? "
                        f"      GROUP BY project_slug, kind, COALESCE(scope_locator, '')) l "
                        f"  ON f.project_slug = l.project_slug AND f.kind = l.kind "
                        f"  AND COALESCE(f.scope_locator, '') = l.sl "
                        f"WHERE f.superseded_at IS NULL "
                        f"  AND (f.surveyed_at = l.ts OR f.kind IN ({','.join('?' * len(all_runs))})) "
                        f"GROUP BY f.project_slug, f.kind",
                        (*slugs, *kinds, "____-__-__%", *all_runs),
                    ).fetchall():
                        current[(c["project_slug"], c["kind"])] = c["n"] or 0
                for r in rows:
                    key = (r["project_slug"], r["kind"])
                    prev = out.get(key) or {"rows": 0, "measured_at": ""}
                    prev["rows"] += (current.get(key, 0) if current is not None
                                     else (r["n"] or 0))
                    # The LATER of the two tables' timestamps: an analysis that
                    # wrote metrics after findings was measured at the later
                    # moment, and reporting the earlier one would age it.
                    if (r["last_at"] or "") > prev["measured_at"]:
                        prev["measured_at"] = r["last_at"] or ""
                    out[key] = prev
        return out

    def query_findings(self, slug: str, kind: str, scope_locator: str = "") -> list[dict]:
        """Latest run's findings for one analysis kind, scoped to
        scope_locator (default '' = whole-resource, matching every
        pre-scope-aware caller unchanged).

        Excludes superseded rows (`superseded_at IS NOT NULL` — see
        upsert_finding's `supersedes_previous` docstring). `latest_ts` itself
        is still computed over ALL rows, superseded or not: a writer that
        opts in stamps `superseded_at` on the old rows WITHOUT writing a new
        `surveyed_at`, on purpose, so a clean run that supersedes a stale
        positive leaves `latest_ts` pointing at the now-fully-superseded
        run and this correctly returns `[]` rather than reaching further
        back for an even older row that was never the point."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            latest_ts = conn.execute(
                "SELECT MAX(surveyed_at) FROM project_analysis_findings "
                "WHERE project_slug = ? AND kind = ? AND scope_locator = ?",
                (slug, kind, scope_locator),
            ).fetchone()[0]
            if not latest_ts:
                return []
            rows = conn.execute(
                "SELECT check_name, label, summary, confidence, detail_json, surveyed_at, scope_locator "
                "FROM project_analysis_findings "
                "WHERE project_slug = ? AND kind = ? AND scope_locator = ? AND surveyed_at = ? "
                "AND superseded_at IS NULL "
                "ORDER BY check_name",
                (slug, kind, scope_locator, latest_ts),
            ).fetchall()
        return [dict(r) for r in rows]

    def query_findings_history_raw(self, slug: str, kind: str) -> list[dict]:
        """All finding rows for one analysis kind, across every run, ordered
        by surveyed_at — deliberately NOT aggregated here. What "the trend"
        means differs per kind (a gap-count for security, a quality-rank for
        documentation) — that aggregation belongs in each kind's own
        trend_reader (repo_survey_definition_adapter.py), not as per-kind
        SQL branches in this otherwise-generic function.

        `scope_locator` is included (added 2026-08-30) so a scope-keyed kind can
        answer "which scopes did this step write, and when" in ONE query rather
        than one per scope — architecture recovery has ~1000 scopes on `egeria`,
        so the per-scope form is not usable at persist time. Additive: existing
        callers read named keys."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT check_name, label, summary, confidence, detail_json, surveyed_at, "
                "       scope_locator "
                "FROM project_analysis_findings WHERE project_slug = ? AND kind = ? "
                "ORDER BY surveyed_at ASC",
                (slug, kind),
            ).fetchall()
        return [dict(r) for r in rows]

    # ── step_runs (design §17.2) ─────────────────────────────────────────
    def record_step_run(
        self, slug: str, step_key: str, surveyed_at: str, *,
        entity_type: str = "repo", source: str = "local", executor: str = "local",
        executor_ref: str = "", demanded_by: str = "",
        metrics: dict | None = None, declared: dict | None = None,
        disagreement: str = "", surveyed_as: str = "",
        flow_run_id: str = "", dispatch_failed: str = "",
        survey_commit_sha: str | None = None,
    ) -> None:
        """One row per step EXECUTION. Append-only: a step run twice in one
        snapshot (once as a prerequisite, once on its own request) is two
        facts, and collapsing them would lose the `demanded_by` attribution
        that §17.1 exists to record.

        `demanded_by` is empty for a directly-requested step and carries the
        requesting step's key for an auto-run prerequisite — the field that
        answers "why did Scouting take three minutes".

        `flow_run_id`/`dispatch_failed` (2026-09-28, Prefect dispatch
        honesty — PREFECT-DISPATCH-HONESTY-IMPLEMENTED.md):
        `executor` must only ever be `'prefect'` when a real flow-run exists
        — `flow_run_id` then carries its id, checkable against Prefect's own
        `POST /api/flow_runs/filter`. A dispatch that was attempted and fell
        back to local execution records `executor='local'` and a non-empty
        `dispatch_failed` naming why, rather than the two being
        indistinguishable from a step that was never routed to Prefect at
        all.
        """
        with self._conn() as conn:
            # `survey_commit_sha` (artifacts slice 1): the commit of the code this run READ, as the caller
            # got it from the zipball or clone it acquired (SurveyOrchestrator, via the run's resources).
            # Never projects.last_commit_sha: that moves only on a re-index and can be older than the tree
            # the survey read. A run that read no code passes nothing and stores NULL ("not recorded").
            commit_sha = survey_commit_sha or None
            conn.execute(
                "INSERT INTO step_runs (slug, entity_type, step_key, surveyed_at, "
                "source, executor, executor_ref, demanded_by, metrics, declared, "
                "disagreement, surveyed_as, flow_run_id, dispatch_failed, survey_commit_sha) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (slug, entity_type, step_key, surveyed_at, source, executor,
                 executor_ref or "", demanded_by or "",
                 json.dumps(metrics or {}), json.dumps(declared or {}),
                 disagreement or "", surveyed_as or "",
                 flow_run_id or "", dispatch_failed or "", commit_sha),
            )

    def query_step_runs(
        self, slug: str | None = None, step_key: str | None = None,
        surveyed_at: str | None = None, entity_type: str | None = None,
        limit: int = 5000,
    ) -> list[dict]:
        """Rows with `metrics`/`declared` already decoded to dicts.

        Decoded here rather than at each call site: the column is TEXT-holding-
        JSON on both backends (see the CREATE TABLE's own note), and leaving
        the decode to callers is how a `metrics.get(...)` against a string
        silently returns nothing.
        """
        where, params = [], []
        for column, value in (("slug", slug), ("step_key", step_key),
                              ("surveyed_at", surveyed_at),
                              ("entity_type", entity_type)):
            if value is not None:
                where.append(f"{column} = ?")
                params.append(value)
        sql = "SELECT * FROM step_runs"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += f" ORDER BY surveyed_at DESC, id DESC LIMIT {int(limit)}"
        with self._conn() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        out = []
        for row in rows:
            record = dict(row)
            for column in ("metrics", "declared"):
                raw = record.get(column)
                if isinstance(raw, str):
                    try:
                        record[column] = json.loads(raw or "{}")
                    except (ValueError, TypeError):
                        record[column] = {}
                elif raw is None:
                    record[column] = {}
            out.append(record)
        return out

    # ── native Egeria survey launch (step_runs + native_survey_annotations) ──
    #
    # Every method here is keyed on Egeria's engine-action GUID, never on which
    # branch of RE's code ran: the GUID is the proof the row exists on
    # (BRIEF-NATIVE-EGERIA-SURVEY-LAUNCH.md). Nothing in this
    # block touches `flow_run_id`/`dispatch_failed` -- the Prefect path.

    def record_native_survey_submission(
        self, entity_type: str, slug: str, process_qualified_name: str,
        surveyed_at: str, *, engine_action_guid: str = "", submit_error: str = "",
        submitted_by: str = "", started_as: str = "", started_by: str = "", started_in: str = "",
        declared_extra: dict | None = None,
    ) -> None:
        """One step_runs row per SUBMISSION attempt. With a GUID it is proof
        Egeria accepted the action; without one it records that the attempt
        failed (`submit_error`), which is a different, honest state -- not a
        row that quietly claims a submission.

        `started_by` / `started_in` (engine host case 3, no DDL: the `declared` JSON beside `started_as`): who
        coordinates the run ("egeria") and where it was started ("re": RE's "coordinated by Egeria" control;
        "egeria": initiated in Egeria, recorded by RE's engine host when it ran the first step)."""
        declared = {k: v for k, v in (("started_as", started_as), ("started_by", started_by),
                                      ("started_in", started_in)) if v}
        declared.update(declared_extra or {})
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO step_runs (slug, entity_type, step_key, surveyed_at, "
                "source, executor, executor_ref, metrics, declared, "
                "engine_action_guid, submit_error, submitted_by) "
                "VALUES (?, ?, ?, ?, 'egeria', 'egeria', ?, '{}', ?, ?, ?, ?)",
                (self._normalize_slug(slug), entity_type,
                 NATIVE_SURVEY_STEP_PREFIX + process_qualified_name, surveyed_at,
                 process_qualified_name, json.dumps(declared) if declared else "{}",
                 engine_action_guid or "",
                 submit_error or "", submitted_by or ""),
            )

    def record_native_survey_submission_once(
        self, entity_type: str, slug: str, process_qualified_name: str, surveyed_at: str, *,
        engine_action_guid: str, submitted_by: str = "", started_as: str = "", started_by: str = "",
        started_in: str = "", declared_extra: dict | None = None,
    ) -> bool:
        """Engine host case 3 (review L5): one native-survey row per process instance. Inserts the row only when no
        row holds `engine_action_guid` yet, so the Run press and the engine host's first step cannot both write a run
        line for the same instance. True when this call wrote it; False when a row was already there (the caller then
        adopts it with `adopt_native_survey_submission`).

        The insert-if-absent is one statement, but that alone is not atomic on Postgres: under READ COMMITTED two
        transactions can both see no row (`idx_step_runs_engine_action` is not unique, and making it so is DDL). So on
        Postgres the transaction first takes `pg_advisory_xact_lock(hashtext(<guid>))`, released at its commit; the
        second writer waits, then sees the first's row. SQLite serialises writers itself."""
        declared = {k: v for k, v in (("started_as", started_as), ("started_by", started_by),
                                      ("started_in", started_in)) if v}
        declared.update(declared_extra or {})
        with self._conn() as conn:
            if getattr(conn, "is_postgres", False):
                conn.execute("SELECT pg_advisory_xact_lock(hashtext(?))", (engine_action_guid,))
            cur = conn.execute(
                "INSERT INTO step_runs (slug, entity_type, step_key, surveyed_at, "
                "source, executor, executor_ref, metrics, declared, "
                "engine_action_guid, submit_error, submitted_by) "
                "SELECT ?, ?, ?, ?, 'egeria', 'egeria', ?, '{}', ?, ?, '', ? "
                "WHERE NOT EXISTS (SELECT 1 FROM step_runs WHERE engine_action_guid = ?)",
                (self._normalize_slug(slug), entity_type,
                 NATIVE_SURVEY_STEP_PREFIX + process_qualified_name, surveyed_at,
                 process_qualified_name, json.dumps(declared) if declared else "{}",
                 engine_action_guid, submitted_by or "", engine_action_guid),
            )
            return bool(getattr(cur, "rowcount", 0))

    def adopt_native_survey_submission(self, engine_action_guid: str, *, submitted_by: str,
                                       declared_patch: dict) -> None:
        """The person who pressed Run, on the run line the engine host wrote first for the same process instance
        (review L5): their name and where it was started are recorded on that one row, never on a second."""
        with self._conn() as conn:
            conn.execute("UPDATE step_runs SET submitted_by = ? WHERE engine_action_guid = ?",
                         (submitted_by or "", engine_action_guid))
        self.merge_native_survey_declared(engine_action_guid, declared_patch)

    def record_native_survey_readback(
        self, engine_action_guid: str, *, read_at: str, status: str = "",
        message: str = "", error: str = "",
        requested_at: str | None = None, started_at: str | None = None,
    ) -> None:
        """Persist what Egeria said about the engine action, and when RE read it.

        A read that FAILED (`error`) records the error and the attempt time and
        leaves the last good status/message alone: "Egeria was unreachable just
        now" must not overwrite "Egeria said IN_PROGRESS at 10:02", nor pose as
        a status of its own."""
        with self._conn() as conn:
            if error:
                conn.execute(
                    "UPDATE step_runs SET engine_action_read_error = ?, "
                    "engine_action_read_at = ? WHERE engine_action_guid = ?",
                    (error, read_at, engine_action_guid),
                )
            else:
                conn.execute(
                    "UPDATE step_runs SET engine_action_status = ?, "
                    "engine_action_message = ?, engine_action_read_at = ?, "
                    "engine_action_read_error = '', "
                    # Egeria's own times (ISO UTC). A read that states none leaves what is stored: NULL stays NULL.
                    "engine_action_requested_at = COALESCE(?, engine_action_requested_at), "
                    "engine_action_started_at = COALESCE(?, engine_action_started_at) "
                    "WHERE engine_action_guid = ?",
                    (status, message, read_at, requested_at, started_at, engine_action_guid),
                )

    def merge_native_survey_declared(self, engine_action_guid: str, patch: dict) -> None:
        """Merge `patch` into the `declared` JSON of the native-survey row(s) holding this GUID. No DDL: a
        process run (engine host step 4) keeps what it last read of each of its steps here, beside `started_as`.
        A key patched to None is removed."""
        with self._conn() as conn:
            self._merge_declared_in(conn, engine_action_guid, patch)

    @staticmethod
    def _merge_declared_in(conn, engine_action_guid: str, patch: dict) -> None:
        """The merge, inside a caller's transaction. A read-modify-write of one JSON column, so on Postgres the
        SELECT locks the rows (`FOR UPDATE`): two writers (the read-back, a Cancel press) cannot lose each other's
        keys. SQLite serialises writers already."""
        sql = "SELECT id, declared FROM step_runs WHERE engine_action_guid = ?"
        if getattr(conn, "is_postgres", False):
            sql += " FOR UPDATE"
        for row in conn.execute(sql, (engine_action_guid,)).fetchall():
            try:
                current = json.loads(dict(row).get("declared") or "{}")
            except (TypeError, ValueError):
                current = {}
            if not isinstance(current, dict):
                current = {}
            for key, value in patch.items():
                if value is None:
                    current.pop(key, None)
                else:
                    current[key] = value
            conn.execute("UPDATE step_runs SET declared = ? WHERE id = ?",
                         (json.dumps(current, default=str), dict(row)["id"]))

    def record_native_survey_report(
        self, engine_action_guid: str, *, entity_type: str, slug: str,
        process_qualified_name: str, report_guid: str, report_at: str,
        read_at: str, annotations: list[dict], report_totals: dict | None = None,
    ) -> int:
        """Read one Egeria SurveyReport into RE, idempotently, and stamp the
        step_runs row that originated it.

        Annotations are keyed on (report GUID, annotation GUID) with
        ON CONFLICT DO NOTHING, so reading the same report again writes
        nothing new. The row's `report_annotation_count` is then set from the
        rows that are ACTUALLY THERE for that report, not from `len(annotations)`
        -- the count is what a status derivation later checks the stored rows
        against, so it has to come from the store. Returns that count.
        """
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            for a in annotations:
                guid = a.get("guid") or ""
                if not guid:
                    continue
                conf = a.get("confidence")
                conn.execute(
                    "INSERT INTO native_survey_annotations (entity_type, slug, "
                    "process_qualified_name, engine_action_guid, report_guid, "
                    "report_at, annotation_guid, annotation_type, analysis_step, "
                    "summary, explanation, confidence, detail_json, read_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(report_guid, annotation_guid) DO NOTHING",
                    (entity_type, slug, process_qualified_name, engine_action_guid,
                     report_guid, report_at, guid, a.get("annotation_type") or "",
                     a.get("analysis_step") or "", a.get("summary") or "",
                     a.get("explanation") or "",
                     conf if isinstance(conf, int) and not isinstance(conf, bool) else None,
                     json.dumps(a.get("detail") or {}, default=str), read_at),
                )
            count = conn.execute(
                "SELECT COUNT(*) FROM native_survey_annotations WHERE report_guid = ?",
                (report_guid,),
            ).fetchone()[0]
            conn.execute(
                "UPDATE step_runs SET survey_report_guid = ?, survey_report_at = ?, "
                "report_read_at = ?, report_annotation_count = ? "
                "WHERE engine_action_guid = ?",
                (report_guid, report_at, read_at, count, engine_action_guid),
            )
            if report_totals:
                # What the report itself held (before RE's own filter), beside the stored count -- in the row's
                # existing `declared` JSON (no DDL), IN THIS transaction: the annotations, the count and the totals
                # land together or not at all, so a failure cannot leave a stored report with no totals.
                self._merge_declared_in(conn, engine_action_guid, {"report_totals": dict(report_totals)})
        return int(count)

    def list_native_survey_runs(
        self, entity_type: str, slug: str, process_qualified_name: str | None = None,
    ) -> list[dict]:
        """Native-survey step_runs rows for one resource, newest first."""
        sql = ("SELECT * FROM step_runs WHERE entity_type = ? AND slug = ? "
               "AND step_key LIKE ?")
        params: list = [entity_type, self._normalize_slug(slug),
                        NATIVE_SURVEY_STEP_PREFIX + "%"]
        if process_qualified_name:
            sql += " AND step_key = ?"
            params.append(NATIVE_SURVEY_STEP_PREFIX + process_qualified_name)
        sql += " ORDER BY surveyed_at DESC, id DESC"
        with self._conn() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [dict(r) for r in rows]

    def list_in_flight_native_survey_runs(self, limit: int = 200, skip=None) -> list[dict]:
        """Rows with an engine-action GUID whose proof is not yet terminal, for the read-back sweep. The set is the
        ONE definition in `native_survey_run.IN_FLIGHT_STATES`: this builds its SQL from the per-state clauses
        (`readback_sql_clauses`), so a state added there without a clause here raises rather than being skipped.
        Derived from the proof columns (not a flag), so a row a crashed sweep left half-done is picked up again.

        `skip(row) -> bool` drops rows the caller no longer wants (the sweep passes "gave up after its bound");
        it runs BEFORE `limit`, so rows that are skipped forever cannot crowd out the live ones."""
        from resource_explorer import native_survey_run as nsr

        clauses = nsr.readback_sql_clauses()
        where = " OR ".join(f"({sql})" for sql, _ in clauses.values())
        params: list = [NATIVE_SURVEY_STEP_PREFIX + "%"]
        for _, p in clauses.values():
            params.extend(p)
        sql = ("SELECT * FROM step_runs WHERE step_key LIKE ? AND engine_action_guid <> '' "
               f"AND ({where}) ORDER BY surveyed_at DESC, id DESC")
        if skip is None:
            sql += " LIMIT " + str(int(limit))
        with self._conn() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        out = [dict(r) for r in rows]
        if skip is not None:
            out = [r for r in out if not skip(r)][: int(limit)]
        return out

    def query_native_survey_annotations(
        self, report_guid: str,
    ) -> list[dict]:
        """The stored annotations of one report, decoded."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT annotation_guid, annotation_type, analysis_step, summary, "
                "explanation, confidence, detail_json, report_at, read_at "
                f"FROM native_survey_annotations WHERE report_guid = ? AND {_NATIVE_ANNOTATION_ON_REPORT} "
                "ORDER BY annotation_type, summary, annotation_guid",
                (report_guid,),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["detail"] = json.loads(d.pop("detail_json") or "{}")
            except (ValueError, TypeError):
                d["detail"] = {}
            out.append(d)
        return out

    def count_native_survey_annotations(self, report_guid: str) -> int:
        with self._conn() as conn:
            return int(conn.execute(
                f"SELECT COUNT(*) FROM native_survey_annotations WHERE report_guid = ? AND {_NATIVE_ANNOTATION_ON_REPORT}",
                (report_guid,),
            ).fetchone()[0])

    # ── RE's own value-profile publish: proof rows (profile publish reshape) ──
    #
    # One row per value-profile measure a publish put on its report, in `native_survey_annotations` (keyed
    # (report GUID, annotation GUID), so a retried record writes nothing new), with `item_key` and
    # `content_hash` set and `detail_json.outcome` = `created` or `relinked`. A row is written only for an
    # annotation the report's read-back found on it. A measure the previous publish had and this run did not
    # measure gets a row with `outcome` `no_longer_measured` (or `not_measured_this_run` when its table was not
    # profiled), the PREVIOUS annotation's GUID and NO hash (it is not on this report, and it is never compared
    # against). Round 2 (architect rulings 2026-10-24): a not-profiled table's ResourceMeasureAnnotation (same step,
    # `item_key` ["schema","table"]) and the proposals step's annotation (its own step, `item_key` "proposals")
    # get created/relinked rows the same way; neither ever gets a no-longer-measured row.

    def latest_profile_publish(self, entity_type: str, slug: str, analysis_step: str) -> dict | None:
        """What the next value-profile publish of this resource compares with, from RE's proof rows across EVERY
        RE report of the resource: {report_guid, report_at (the latest hashed row's report), measures:
        {item_key: {annotation_guid, content_hash, groups (when the row recorded them)}} (the LATEST HASHED row per key, so a measure whose re-link
        failed in one run is compared with the run before it), gone_keys (keys whose latest row of any outcome is
        `no_longer_measured`)}; None when none."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            rows = [dict(r) for r in conn.execute(
                "SELECT report_guid, report_at, item_key, annotation_guid, content_hash, detail_json "
                "FROM native_survey_annotations "
                "WHERE entity_type = ? AND slug = ? AND analysis_step = ? AND item_key IS NOT NULL "
                "ORDER BY report_at DESC, id DESC",
                (entity_type, slug, analysis_step),
            ).fetchall()]
        # Architect ruling (c), 2026-10-23: rows from before the latest Egeria reset describe annotations Egeria no
        # longer holds, so they are never "previous": the first publish after a reset creates every annotation and
        # re-links none. A row whose report time cannot be read is dropped too once a reset is known (no claim).
        reset = self.get_egeria_reset_at(slug)
        if reset:
            from resource_explorer.catalogue_commit import _ts

            cutoff = _ts(reset)
            rows = [r for r in rows if _ts(r["report_at"]) and _ts(r["report_at"]) >= cutoff]
        latest = next((r for r in rows if r["content_hash"] is not None), None)
        if latest is None:
            return None
        measures: dict[str, dict] = {}
        last_outcome: dict[str, str] = {}
        for r in rows:
            key = r["item_key"]
            try:
                detail = json.loads(r["detail_json"] or "{}")
            except (TypeError, ValueError):
                detail = {}
            detail = detail if isinstance(detail, dict) else {}
            if key not in last_outcome:
                last_outcome[key] = detail.get("outcome") or ""
            if r["content_hash"] is not None and key not in measures:
                measures[key] = {"annotation_guid": r["annotation_guid"], "content_hash": r["content_hash"],
                                 **({"groups": detail["groups"]} if isinstance(detail.get("groups"), dict) else {})}
        return {"report_guid": latest["report_guid"], "report_at": latest["report_at"], "measures": measures,
                "gone_keys": {k for k, o in last_outcome.items() if o == "no_longer_measured"}}

    def record_profile_publish(self, entity_type: str, slug: str, *, report_guid: str, report_at: str,
                               read_at: str, analysis_step: str, rows: list[dict]) -> int:
        """Write a publish's proof rows ({annotation_guid, item_key, content_hash, outcome, summary,
        annotation_type, previous_report_guid, previous_report_at, note, groups, moved (the last three optional)}),
        idempotently. `groups` ({counts, shape} hashes) and `moved` (which of them moved, on a created column measure;
        ruling 5) go in `detail_json` beside the outcome: no column of their own. Returns how many rows the report has
        now."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            for row in rows:
                if not row.get("annotation_guid"):
                    continue
                detail = {"outcome": row["outcome"],
                          "previous_report_guid": row.get("previous_report_guid") or "",
                          "previous_report_at": row.get("previous_report_at") or ""}
                for extra in ("note", "groups", "moved"):
                    if row.get(extra):
                        detail[extra] = row[extra]
                conn.execute(
                    "INSERT INTO native_survey_annotations (entity_type, slug, report_guid, report_at, "
                    "annotation_guid, annotation_type, analysis_step, summary, detail_json, read_at, "
                    "item_key, content_hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(report_guid, annotation_guid) DO NOTHING",
                    (entity_type, slug, report_guid, report_at, row["annotation_guid"],
                     row.get("annotation_type") or "", analysis_step, row.get("summary") or "",
                     json.dumps(detail), read_at, row.get("item_key"), row.get("content_hash")),
                )
            return int(conn.execute(
                "SELECT COUNT(*) FROM native_survey_annotations WHERE report_guid = ? AND analysis_step = ?",
                (report_guid, analysis_step)).fetchone()[0])

    def relinked_since(self, report_guid: str, analysis_step: str) -> str:
        """The earliest report time of the annotations this report RE-LINKED on `analysis_step` (the report each was
        first published on), from the proof rows; '' when the report re-linked none. The card's "proposals unchanged
        since <time>"."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT annotation_guid, detail_json FROM native_survey_annotations "
                "WHERE report_guid = ? AND analysis_step = ? AND content_hash IS NOT NULL",
                (report_guid, analysis_step)).fetchall()
            guids = []
            for r in rows:
                try:
                    outcome = json.loads(dict(r)["detail_json"] or "{}").get("outcome")
                except (TypeError, ValueError, AttributeError):
                    outcome = None
                if outcome == "relinked":
                    guids.append(dict(r)["annotation_guid"])
            if not guids:
                return ""
            marks = ", ".join("?" for _ in guids)
            row = conn.execute(
                f"SELECT MIN(report_at) FROM native_survey_annotations WHERE analysis_step = ? "
                f"AND content_hash IS NOT NULL AND annotation_guid IN ({marks})",
                (analysis_step, *guids)).fetchone()
        return (row[0] if row else "") or ""

    def profile_publish_counts(self, report_guid: str, analysis_step: str) -> dict:
        """The run card's counts for one value-profile publish, from its proof rows only: `published`
        (created + relinked), `created`, `recreated` (created again after a refused re-link: the value did not
        change), `changed` (created minus recreated), `relinked`, `no_longer_measured`, `not_measured_this_run`, and the
        previous report it was
        compared with (`previous_report_at`, '' when there was none).

        Ruling 5: of the changed, `counts_moved`, `shape_changed`, `new` and `not_compared` (from each row's `moved`;
        a measure whose counts and shape both moved is in both), and `tables_measured` / `tables_counts_moved` (the
        tables on this report, and those with a counts move), for the written-live words.

        Column measures only (`ResourceProfileAnnotation` rows): the same step's not-profiled-table rows (round 2,
        re-linked like them) are not measures and never counted as one."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT detail_json, slug, report_at, item_key FROM native_survey_annotations "
                "WHERE report_guid = ? AND analysis_step = ? "
                "AND COALESCE(annotation_type, '') IN ('ResourceProfileAnnotation', '')",
                (report_guid, analysis_step)).fetchall()
        from resource_explorer.surveyors.database.quality.profile_publish import (
            COUNTS,
            NEW,
            NOT_COMPARED,
            SHAPE,
            table_of,
        )
        from resource_explorer.surveyors.database.quality.profile_publish import (
            RECREATED_NOTE as recreated_note,
        )
        # Pre-reset (architect ruling (b), 2026-10-23): a publish whose report predates the latest Egeria reset is
        # history; `pre_reset_at` carries the reset time so the words say so and never "published".
        pre_reset_at = ""
        if rows:
            from resource_explorer.catalogue_commit import _known, _ts

            first = dict(rows[0])
            reset = self.get_egeria_reset_at(first.get("slug") or "")
            if _known(reset) and _known(first.get("report_at")) and _ts(first["report_at"]) < _ts(reset):
                pre_reset_at = reset
        counts = {"created": 0, "relinked": 0, "no_longer_measured": 0, "not_measured_this_run": 0}
        kinds = {COUNTS: 0, SHAPE: 0, NEW: 0, NOT_COMPARED: 0}
        previous = ""
        recreated = 0
        measured_tables: set[str] = set()
        moved_tables: set[str] = set()
        for r in rows:
            try:
                detail = json.loads(dict(r)["detail_json"] or "{}")
            except (TypeError, ValueError):
                detail = {}
            outcome = detail.get("outcome")
            if outcome in counts:
                counts[outcome] += 1
            if outcome in ("created", "relinked"):
                measured_tables.add(table_of(dict(r).get("item_key") or ""))
            # a refused re-link created again in the same run: created, but its value did not change
            if outcome == "created" and detail.get("note") == recreated_note:
                recreated += 1
            elif outcome == "created":
                # ruling 5: which group moved, as the row recorded it; a row that recorded none is not compared
                moved = detail.get("moved") or [NOT_COMPARED]
                for kind in moved:
                    if kind in kinds:
                        kinds[kind] += 1
                if COUNTS in moved:
                    moved_tables.add(table_of(dict(r).get("item_key") or ""))
            previous = previous or detail.get("previous_report_at") or ""
        measured_tables.discard("")
        moved_tables.discard("")
        return {"published": counts["created"] + counts["relinked"], **counts,
                "recreated": recreated, "changed": counts["created"] - recreated,
                "counts_moved": kinds[COUNTS], "shape_changed": kinds[SHAPE], "new": kinds[NEW],
                "not_compared": kinds[NOT_COMPARED],
                "tables_measured": len(measured_tables), "tables_counts_moved": len(moved_tables),
                "previous_report_at": previous, "rows": len(rows), "pre_reset_at": pre_reset_at}

    # ── annotations of a user step run by RE (extensibility brief 2c) ────────
    #
    # Their own table, `step_annotations` (STEP_ANNOTATIONS_DDL), never
    # `native_survey_annotations`, which holds Egeria's read-back only.

    def record_step_annotations(self, entity_type: str, slug: str, step_key: str, *,
                                run: str, measured_at: str, annotations: list[dict],
                                package: str = "", producer_version: str = "") -> int:
        """Keep one run's annotations of one step, idempotently (a re-run of
        the same run writes nothing new). Each annotation is `StepAnnotation.
        to_record()`'s shape. Returns how many rows the run has."""
        slug = self._normalize_slug(slug)
        created_at = datetime.utcnow().isoformat()
        with self._conn() as conn:
            for a in annotations:
                env = a.get("additionalProperties") or {}
                conn.execute(
                    "INSERT INTO step_annotations (entity_type, slug, step_key, package, "
                    "producer_version, run_id, annotation_type, scope, result_state, summary, "
                    "explanation, measured_at, detail_json, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(entity_type, slug, step_key, run_id, scope) DO NOTHING",
                    (entity_type, slug, step_key, package or "",
                     producer_version or env.get("producerVersion") or "", run,
                     a.get("annotation_type") or "", a.get("scope") or "",
                     env.get("resultState") or "", a.get("summary") or "",
                     a.get("explanation") or "", measured_at,
                     json.dumps({"scope": a.get("scope") or "",
                                 "resourceProperties": a.get("resourceProperties") or {},
                                 "additionalProperties": env,
                                 # a library step's proposal (ClassificationAnnotation), kept as it was proposed
                                 **({"candidateClassifications": list(a["candidateClassifications"])}
                                    if a.get("candidateClassifications") else {})}, default=str),
                     created_at),
                )
            return int(conn.execute(
                "SELECT COUNT(*) FROM step_annotations WHERE entity_type = ? AND slug = ? "
                "AND step_key = ? AND run_id = ?", (entity_type, slug, step_key, run)).fetchone()[0])

    # ── Table results (B1): every row of a member-scoped table, in its declared order ─────────────────────
    #
    # `analysis_table_rows` (ANALYSIS_TABLE_ROWS_DDL). Written through `result_materializer.write_table_rows`, which
    # checks the rows against the declaration; read through `table_result.table_rows`, which applies it.

    # ── Layout findings kept for drift (RE layout L3) ─────────────────────────────────────────────────────────────
    #
    # `layout_findings_runs` (LAYOUT_FINDINGS_RUNS_DDL). Written through `layout_drift.keep`, read through
    # `layout_drift.compare`.

    def record_layout_findings_run(self, slug: str, run: str, rows: list[dict],
                                   keep_runs: int = LAYOUT_FINDINGS_KEEP_RUNS) -> list[str]:
        """Keep one run's rows (each {profile_id, state, reason, profile_version, config_sha256, findings_count, record}),
        replacing any the same run stored before, then remove every run of this file system but the newest `keep_runs`.
        Returns the run ids removed."""
        slug = self._normalize_slug(slug)
        created_at = datetime.now(UTC).isoformat()
        with self._conn() as conn:
            conn.execute("DELETE FROM layout_findings_runs WHERE slug = ? AND run_id = ?", (slug, run))
            conn.executemany(
                "INSERT INTO layout_findings_runs (slug, run_id, profile_id, state, reason, profile_version, config_sha256, "
                "findings_count, record_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [(slug, run, r.get("profile_id") or "", r["state"], r.get("reason") or "", r.get("profile_version") or "",
                  r.get("config_sha256") or "", r.get("findings_count"), json.dumps(r.get("record") or {}, sort_keys=True),
                  created_at) for r in rows])
            runs = [dict(x)["run_id"] for x in conn.execute(
                "SELECT DISTINCT run_id FROM layout_findings_runs WHERE slug = ? ORDER BY run_id DESC", (slug,)).fetchall()]
            gone = runs[max(1, int(keep_runs)):]
            for old in gone:
                conn.execute("DELETE FROM layout_findings_runs WHERE slug = ? AND run_id = ?", (slug, old))
            return gone

    def record_layout_comparison(self, slug: str, profile_id: str, row: dict) -> None:
        """Keep the newest layout comparison of this file system and profile (LAYOUT_COMPARISONS_DDL): one upsert on
        (slug, profile_id), so two overlapping presses leave the later one and never fail on the unique key."""
        slug = self._normalize_slug(slug)
        values = []
        for k in LAYOUT_COMPARISON_FIELDS:
            v = row.get(k)
            if k in ("counts_json", "result_json"):
                v = v if isinstance(v, str) else json.dumps(v or {}, sort_keys=True, default=str)
            values.append("" if v is None else str(v))
        cols = ", ".join(("slug", "profile_id") + LAYOUT_COMPARISON_FIELDS)
        marks = ", ".join("?" for _ in range(2 + len(LAYOUT_COMPARISON_FIELDS)))
        updates = ", ".join(f"{k} = excluded.{k}" for k in LAYOUT_COMPARISON_FIELDS)
        with self._conn() as conn:
            conn.execute(f"INSERT INTO layout_comparisons ({cols}) VALUES ({marks}) "
                         f"ON CONFLICT (slug, profile_id) DO UPDATE SET {updates}",
                         (slug, profile_id, *values))

    def layout_comparisons(self, slug: str) -> list[dict]:
        """The stored layout comparisons of this file system, one per profile, by profile id; `counts` and `result`
        decoded."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            got = [dict(x) for x in conn.execute(
                "SELECT profile_id, " + ", ".join(LAYOUT_COMPARISON_FIELDS) +
                " FROM layout_comparisons WHERE slug = ? ORDER BY profile_id", (slug,)).fetchall()]
        for g in got:
            for raw, key in (("counts_json", "counts"), ("result_json", "result")):
                v = g.pop(raw)
                g[key] = v if isinstance(v, dict) else json.loads(v or "{}")
        return got

    def layout_findings_runs(self, slug: str) -> list[dict]:
        """The kept runs of this file system, newest first: [{run_id, rows: [{profile_id, state, reason, profile_version,
        config_sha256, findings_count, record}]}]."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            got = [dict(x) for x in conn.execute(
                "SELECT run_id, profile_id, state, reason, profile_version, config_sha256, findings_count, record_json "
                "FROM layout_findings_runs WHERE slug = ? ORDER BY run_id DESC, profile_id", (slug,)).fetchall()]
        out: list[dict] = []
        for g in got:
            if not out or out[-1]["run_id"] != g["run_id"]:
                out.append({"run_id": g["run_id"], "rows": []})
            raw = g.pop("record_json")
            g["record"] = raw if isinstance(raw, dict) else json.loads(raw or "{}")
            out[-1]["rows"].append({k: v for k, v in g.items() if k != "run_id"})
        return out

    def record_table_rows(self, resource_kind: str, slug: str, analysis_id: str, *, run: str,
                          rows: list[tuple[str, dict]]) -> int:
        """Keep one run's table rows, as (row_key, row) pairs in the declared order, replacing any the same run stored
        before (a re-run of one run writes the same rows once). Returns how many rows the run has."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            conn.execute("DELETE FROM analysis_table_rows WHERE resource_kind = ? AND slug = ? AND analysis_id = ? "
                         "AND run_id = ?", (resource_kind, slug, analysis_id, run))
            conn.executemany(
                "INSERT INTO analysis_table_rows (run_id, analysis_id, resource_kind, slug, row_no, row_key, "
                "row_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(run, analysis_id, resource_kind, slug, n, key, json.dumps(row, default=str))
                 for n, (key, row) in enumerate(rows, start=1)])
            return int(conn.execute(
                "SELECT COUNT(*) FROM analysis_table_rows WHERE resource_kind = ? AND slug = ? AND analysis_id = ? "
                "AND run_id = ?", (resource_kind, slug, analysis_id, run)).fetchone()[0])

    def query_table_rows(self, resource_kind: str, slug: str, analysis_id: str, *, run: str | None = None,
                         limit: int | None = None) -> tuple[str, int, list[dict]]:
        """(run, total, rows) for one run of a table result (the latest when `run` is None): `total` counts every
        stored row, `rows` are the first `limit` of them (all when None), decoded, in row order. ("", 0, []) when
        none is stored."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            if run is None:
                latest = conn.execute(
                    "SELECT MAX(run_id) AS run_id FROM analysis_table_rows WHERE resource_kind = ? AND slug = ? "
                    "AND analysis_id = ?", (resource_kind, slug, analysis_id)).fetchone()
                run = dict(latest)["run_id"] if latest is not None else None
                if not run:
                    return "", 0, []
            where = ("FROM analysis_table_rows WHERE resource_kind = ? AND slug = ? AND analysis_id = ? "
                     "AND run_id = ?")
            params = (resource_kind, slug, analysis_id, run)
            total = int(conn.execute("SELECT COUNT(*) " + where, params).fetchone()[0])
            sql = "SELECT row_json " + where + " ORDER BY row_no"
            if limit is not None:
                sql += f" LIMIT {int(limit)}"
            rows = conn.execute(sql, params).fetchall()
        out = []
        for r in rows:
            raw = dict(r)["row_json"]
            out.append(raw if isinstance(raw, dict) else json.loads(raw or "{}"))
        return (run, total, out) if total else ("", 0, [])

    def latest_step_measured_at(self, entity_type: str, step_key: str, slugs: list[str]) -> dict[str, str]:
        """slug -> when one step last stored a result on it, for many resources in ONE query; a slug the step has
        never stored a result for is absent. Start reads open data's last re-import with it (`external_data_scout`
        stores a result only when the dataset was read again)."""
        if not slugs:
            return {}
        by_norm: dict[str, list[str]] = {}
        for s in dict.fromkeys(slugs):
            by_norm.setdefault(self._normalize_slug(s), []).append(s)
        placeholders = ",".join(["?"] * len(by_norm))
        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT slug, MAX(measured_at) AS measured_at FROM step_annotations WHERE entity_type = ? "
                f"AND step_key = ? AND slug IN ({placeholders}) GROUP BY slug",
                (entity_type, step_key, *by_norm),
            ).fetchall()
        out: dict[str, str] = {}
        for r in rows:
            d = dict(r)
            for original in by_norm.get(d["slug"], []):
                out[original] = str(d["measured_at"] or "")
        return out

    def query_step_annotations(self, entity_type: str, slug: str, step_key: str,
                               state: str | None = None) -> tuple[str, list[dict]]:
        """(run, rows) for the latest stored run of one step on one resource;
        ("", []) when it has never stored one. `state` keeps only the rows
        whose envelope states it. Rows are decoded, in scope order."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            latest = conn.execute(
                "SELECT run_id FROM step_annotations WHERE entity_type = ? AND slug = ? "
                "AND step_key = ? ORDER BY measured_at DESC, id DESC LIMIT 1",
                (entity_type, slug, step_key),
            ).fetchone()
            if latest is None:
                return "", []
            run = dict(latest)["run_id"]
            sql = ("SELECT scope, annotation_type, step_key, package, producer_version, run_id, "
                   "result_state, summary, explanation, measured_at, detail_json, created_at "
                   "FROM step_annotations WHERE entity_type = ? AND slug = ? AND step_key = ? "
                   "AND run_id = ?")
            params: list = [entity_type, slug, step_key, run]
            if state is not None:
                sql += " AND result_state = ?"
                params.append(state)
            rows = conn.execute(sql + " ORDER BY scope", tuple(params)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["detail"] = json.loads(d.pop("detail_json") or "{}")
            except (ValueError, TypeError):
                d["detail"] = {}
            out.append(d)
        return run, out

    def median_step_wall_ms(self, step_key: str) -> float | None:
        """Median observed `wall_ms` for a step across every resource, or None
        when it has never been measured.

        None is a real answer the caller must render as one — a proposal built
        on a tier default says so (`Proposal.estimated_is_measured`) rather
        than presenting a guess as a measurement.

        Across ALL resources, for the same reason `step_cost_observer.
        _step_ever_measured` reads that way: "what does this step usually
        cost" is a fact about the step.
        """
        try:
            rows = self.query_step_runs(step_key=step_key, limit=500)
        except Exception:
            return None
        values = sorted(
            float(r["metrics"]["wall_ms"]) for r in rows
            if isinstance(r.get("metrics"), dict)
            and isinstance(r["metrics"].get("wall_ms"), (int, float))
        )
        if not values:
            return None
        mid = len(values) // 2
        return values[mid] if len(values) % 2 else (values[mid - 1] + values[mid]) / 2

    def upsert_metric(
        self, slug: str, kind: str, metrics: dict[str, float],
        detail: dict | None = None, surveyed_at: str | None = None,
        scope_locator: str = "",
    ) -> None:
        """Append one survey run's metric(s) for one analysis kind.
        metrics: {metric_name: value} — one row per metric, sharing one
        surveyed_at (same "one row per label per run" shape
        project_file_type_counts and project_dependencies already use).
        detail (optional) attaches to only the first metric row, to avoid
        duplicating a potentially large JSON blob across every metric from
        the same run. scope_locator: see upsert_finding's docstring —
        '' (default) = whole-resource, unchanged for every pre-scope-aware
        caller."""
        if not metrics:
            return
        slug = self._normalize_slug(slug)
        # Same guard, same reason as upsert_finding above — these two are the
        # matched pair every surveyor's persistence path reaches, and only one
        # of them had it. With SQLite's foreign_keys pragma now ON, the missing
        # guard surfaced immediately as a raw `IntegrityError: FOREIGN KEY
        # constraint failed` from two notification-detector tests, which is the
        # vague error the finding-side guard exists to replace.
        if self.get(slug) is None:
            raise ValueError(
                f"Cannot record '{kind}' analysis metrics for project '{slug}' — "
                "no such project in the registry (it was never added, or was "
                "removed since this survey run started)."
            )
        surveyed_at = surveyed_at or now_utc_iso()
        rows = [
            {
                "project_slug": slug, "kind": kind, "surveyed_at": surveyed_at,
                "metric_name": name, "metric_value": value,
                "detail_json": json.dumps(detail) if detail and i == 0 else None,
                "scope_locator": scope_locator,
            }
            for i, (name, value) in enumerate(metrics.items())
        ]
        with self._conn() as conn:
            conn.executemany(
                "INSERT INTO project_analysis_metrics "
                "(project_slug, kind, surveyed_at, metric_name, metric_value, detail_json, scope_locator) "
                "VALUES (:project_slug, :kind, :surveyed_at, :metric_name, :metric_value, :detail_json, :scope_locator)",
                rows,
            )

    def query_metrics(self, slug: str, kind: str, scope_locator: str = "") -> dict:
        """Latest run's metrics for one analysis kind, as
        {metric_name: value, ..., "surveyed_at": ..., "detail": {...}?},
        scoped to scope_locator (default '' = whole-resource)."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            latest_ts = conn.execute(
                "SELECT MAX(surveyed_at) FROM project_analysis_metrics "
                "WHERE project_slug = ? AND kind = ? AND scope_locator = ?",
                (slug, kind, scope_locator),
            ).fetchone()[0]
            if not latest_ts:
                return {}
            rows = conn.execute(
                "SELECT metric_name, metric_value, detail_json FROM project_analysis_metrics "
                "WHERE project_slug = ? AND kind = ? AND scope_locator = ? AND surveyed_at = ?",
                (slug, kind, scope_locator, latest_ts),
            ).fetchall()
        out: dict = {"surveyed_at": latest_ts}
        for r in rows:
            out[r["metric_name"]] = r["metric_value"]
            if r["detail_json"]:
                out["detail"] = json.loads(r["detail_json"])
        return out

    def query_metrics_history(self, slug: str, kind: str, metric_name: str, scope_locator: str = "") -> list[dict]:
        """One row per run for one specific named metric, for trending —
        e.g. query_metrics_history(slug, "api_structure", "symbol_count").
        Scoped to scope_locator (default '' = whole-resource)."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT surveyed_at, metric_value FROM project_analysis_metrics "
                "WHERE project_slug = ? AND kind = ? AND metric_name = ? AND scope_locator = ? "
                "ORDER BY surveyed_at ASC",
                (slug, kind, metric_name, scope_locator),
            ).fetchall()
        return [dict(r) for r in rows]

    def query_metrics_history_raw(
        self, slug: str, kind: str, metric_name: str, scope_locator: str = "",
    ) -> list[dict]:
        """Like query_metrics_history, but including detail_json — for a
        reader that needs the per-run detail attached to a metric row (e.g.
        an outcome stamped on a component-less run's summary row, which has
        no finding row of its own to carry it — see persist.py's run-summary
        comment) rather than only its trend value."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT surveyed_at, metric_value, detail_json FROM project_analysis_metrics "
                "WHERE project_slug = ? AND kind = ? AND metric_name = ? AND scope_locator = ? "
                "ORDER BY surveyed_at ASC",
                (slug, kind, metric_name, scope_locator),
            ).fetchall()
        return [dict(r) for r in rows]

    def query_finding_scopes(self, slug: str, kind: str, check_name: str = "",
                             include_withdrawn: bool = False) -> list[str]:
        """Distinct `scope_locator`s that currently have at least one
        finding row for (slug, kind) — optionally narrowed to one
        check_name. This is the "list every component" query for a
        many-scope_locator analysis kind like architecture_recovery
        (design doc §6.0: a component IS a scope_locator/path prefix),
        where query_findings' single-scope_locator contract has nothing to
        enumerate against. Ordered for stable UI rendering, not by recency.

        **Withdrawn scopes are excluded** unless `include_withdrawn=True`
        (step 2 of docs/architecture-recovery-scope-tombstoning.md). This
        query previously had NO notion of currency — no timestamp, no
        recency, no filter — so a scope, once written, was enumerable
        forever. Measured 2026-08-30: 165 of `egeria_git`'s 1035 component
        scopes were written by no current run, and 27 of its 35
        deployment-perspective components were dead, every one rendered at
        its original confidence.

        A withdrawal is a row carrying `label = WITHDRAWN_LABEL`, written on
        the vacated scope. The mechanism is a reserved LABEL rather than an
        architecture-specific check_name so this method stays kind-agnostic:
        any analysis kind may withdraw a scope the same way.

        **A scope counts as withdrawn only when the newest information about
        it says so and nothing at that instant says otherwise** — i.e. at its
        latest `surveyed_at` there is a withdrawal and no ordinary row. That
        gives revival for free: `repo_arch_detect` and `repo_arch_coupling`
        write the same kind, so a scope one step still proposes stays live
        even after the other withdraws it, with no special case.
        """
        slug = self._normalize_slug(slug)
        sql = "SELECT DISTINCT scope_locator FROM project_analysis_findings WHERE project_slug = ? AND kind = ?"
        params: list = [slug, kind]
        if check_name:
            sql += " AND check_name = ?"
            params.append(check_name)
        sql += " ORDER BY scope_locator"
        with self._conn() as conn:
            rows = conn.execute(sql, params).fetchall()
            scopes = [r["scope_locator"] for r in rows]
            if include_withdrawn or not scopes:
                return scopes
            # One query for every scope's newest instant, then which of those
            # instants are withdrawal-only. Deliberately NOT narrowed by
            # check_name: a withdrawal is about the SCOPE, so it must be
            # visible to a caller enumerating any check_name within it.
            withdrawn = conn.execute(
                "SELECT f.scope_locator FROM project_analysis_findings f "
                "JOIN (SELECT scope_locator, MAX(surveyed_at) AS ts "
                "      FROM project_analysis_findings "
                "      WHERE project_slug = ? AND kind = ? GROUP BY scope_locator) latest "
                "  ON f.scope_locator = latest.scope_locator AND f.surveyed_at = latest.ts "
                "WHERE f.project_slug = ? AND f.kind = ? "
                "GROUP BY f.scope_locator "
                "HAVING SUM(CASE WHEN f.label = ? THEN 1 ELSE 0 END) > 0 "
                "   AND SUM(CASE WHEN f.label = ? THEN 0 ELSE 1 END) = 0",
                (slug, kind, slug, kind, WITHDRAWN_LABEL, WITHDRAWN_LABEL),
            ).fetchall()
        dead = {r["scope_locator"] for r in withdrawn}
        return [s for s in scopes if s not in dead]

    def query_findings_all_runs(self, slug: str, kind: str, scope_locator: str) -> list[dict]:
        """Every finding row ever written for one (kind, scope_locator) —
        deliberately NOT narrowed to the latest surveyed_at the way
        query_findings() is.

        architecture_recovery is the one analysis kind where this matters:
        two independent survey steps (repo_arch_detect, repo_arch_coupling)
        can each contribute evidence for the SAME component (scope_locator)
        at DIFFERENT times — they are not required to run in the same
        SurveyOrchestrator batch. query_findings()'s "latest surveyed_at
        wins" semantics would silently discard whichever step ran earlier,
        which is exactly the "which approach proposed this" information the
        results view exists to show (Phase 1 plan §4.4). Every other caller
        of the generic findings table writes one kind from one step, where
        "latest run replaces the previous one" is the right reading — this
        method exists because that assumption doesn't hold here.
        """
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT check_name, label, summary, confidence, detail_json, surveyed_at "
                "FROM project_analysis_findings "
                "WHERE project_slug = ? AND kind = ? AND scope_locator = ? "
                "ORDER BY surveyed_at ASC",
                (slug, kind, scope_locator),
            ).fetchall()
        return [dict(r) for r in rows]

    def query_findings_all_runs_by_scope(
        self, slug: str, kind: str, order_class=None,
    ) -> dict[str, list[dict]]:
        """`query_findings_all_runs` for EVERY scope of one (slug, kind) in one
        statement (plus a re-read of the few scopes named below): {scope_locator:
        rows}, each list identical to what `query_findings_all_runs(slug, kind,
        scope)` returns for that scope -- same keys, same order (`scope_locator`
        is the grouping key and is not repeated on the rows).

        Exists because architecture recovery has ~1000 scopes on `egeria_git`
        and the per-scope form paid one round trip each, several times per
        rebuild, eight rebuilds per Curate open.

        **Why "same order" needs a second step.** The per-scope query orders by
        `surveyed_at` only. Rows written in one batch share a `surveyed_at`
        (a detect row and a coupling row of one survey), and the order among
        equal keys is whatever Postgres' sort returns for that scope's rows --
        deterministic for given physical data, not defined by any column. One
        bulk query cannot reproduce it, and measured on `egeria_git` it differs
        for 105 of 1,094 components (evidence listed in another order; for one,
        a different one of two equal-timestamp component rows read as "latest").
        So a scope whose tie group holds rows that are NOT interchangeable is
        re-read with the per-scope query itself, which is exact by construction.

        `order_class(row)` says which rows' relative order the caller can see:
        ties are only looked for among rows of the SAME class (the caller reads
        components and evidence as two separate lists, so a component row
        swapping places with an evidence row is invisible). Default: one class.
        Rows within a tie that are field-for-field identical are interchangeable
        and do not trigger the re-read.
        """
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT scope_locator, check_name, label, summary, confidence, detail_json, surveyed_at "
                "FROM project_analysis_findings "
                "WHERE project_slug = ? AND kind = ? "
                "ORDER BY scope_locator, surveyed_at ASC, id ASC",
                (slug, kind),
            ).fetchall()
        out: dict[str, list[dict]] = {}
        for r in rows:
            d = dict(r)
            out.setdefault(d.pop("scope_locator"), []).append(d)
        cls = order_class or (lambda _row: None)
        for scope, scope_rows in list(out.items()):
            seen: dict[tuple, dict] = {}
            ambiguous = False
            for row in scope_rows:
                key = (cls(row), row["surveyed_at"])
                prior = seen.get(key)
                if prior is None:
                    seen[key] = row
                elif prior != row:
                    ambiguous = True
                    break
            if ambiguous:
                out[scope] = self.query_findings_all_runs(slug, kind, scope)
        return out

    def query_metrics_by_scope(self, slug: str, kind: str) -> dict[str, dict]:
        """`query_metrics` for EVERY scope of one (slug, kind) in one statement
        (plus a re-read of the few scopes named below): {scope_locator: the dict
        query_metrics(slug, kind, scope) returns}. A scope with no metric rows is
        absent here and `{}` there.

        Two survey steps that run in one batch share a `surveyed_at`, so a scope
        can hold the same `metric_name` twice at its latest instant (measured on
        `genaiexamples`: 45 of them, 44 with different values). `query_metrics`
        has no ORDER BY, so which of the two it reports is whichever the database
        returns last -- physical order, which is not `id` order for a row that was
        ever moved. A scope with such a conflict is therefore re-read with the
        per-scope query itself; a duplicate with identical value and detail is
        interchangeable and is not.
        """
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT m.scope_locator, m.surveyed_at, m.metric_name, m.metric_value, m.detail_json "
                "FROM project_analysis_metrics m "
                "JOIN (SELECT scope_locator, MAX(surveyed_at) AS ts FROM project_analysis_metrics "
                "      WHERE project_slug = ? AND kind = ? GROUP BY scope_locator) latest "
                "  ON m.scope_locator = latest.scope_locator AND m.surveyed_at = latest.ts "
                "WHERE m.project_slug = ? AND m.kind = ? "
                # metric_name before id: the per-scope form has no ORDER BY and, on the live Postgres,
                # the planner serves it from the (slug, kind, metric_name) index, i.e. alphabetically --
                # and the key order of the dict built below reaches the JSON the UI receives.
                "ORDER BY m.scope_locator, m.metric_name, m.id",
                (slug, kind, slug, kind),
            ).fetchall()
        out: dict[str, dict] = {}
        first_seen: dict[tuple, tuple] = {}
        conflicted: set[str] = set()
        for r in rows:
            scope, name = r["scope_locator"], r["metric_name"]
            m = out.setdefault(scope, {"surveyed_at": r["surveyed_at"]})
            m[name] = r["metric_value"]
            if r["detail_json"]:
                m["detail"] = json.loads(r["detail_json"])
            seen = first_seen.setdefault((scope, name), (r["metric_value"], r["detail_json"]))
            if seen != (r["metric_value"], r["detail_json"]):
                conflicted.add(scope)
        for scope in conflicted:
            out[scope] = self.query_metrics(slug, kind, scope)
        return out

    def analysis_data_fingerprint(self, slug: str, kinds: tuple[str, ...]) -> tuple:
        """A cheap signature of everything `project_analysis_findings` and
        `project_analysis_metrics` hold for (slug, kinds) — what a cache of a
        derived view must key on so that it is DATA-keyed, not process-keyed.

        Both tables are append-only for these readers, with two exceptions this
        covers: `superseded_at` is stamped in place (so it is counted), and a
        project removal deletes rows (the count and max `id` both move). Any
        insert raises `MAX(id)`; any delete lowers `COUNT(*)` or the max, and a
        delete-then-reinsert still raises `MAX(id)` because ids never recycle.
        The signature is read from the database on every call, so a write by
        ANY process or registry instance changes it.

        **Known blind spots** (none reachable by a write path today, per review):
        an in-place UPDATE of `label`/`summary`/`detail_json`/`confidence` on an
        existing row changes none of the terms (RE only ever UPDATEs `superseded_at`
        and `egeria_annotation_guid`, and the latter is not read by these readers);
        and a SQLite file deleted and recreated at the same path with identical
        counts, ids and timestamps would look unchanged (a test-only hazard; the
        cache is also keyed on the database URL). `MAX(superseded_at)` is included
        so two different supersede stamps cannot cancel in the count.
        """
        slug = self._normalize_slug(slug)
        marks = ",".join("?" for _ in kinds)
        with self._conn() as conn:
            f = conn.execute(
                "SELECT kind, COUNT(*), COALESCE(MAX(id), 0), COALESCE(MAX(surveyed_at), ''), "
                "COALESCE(SUM(CASE WHEN superseded_at IS NULL THEN 0 ELSE 1 END), 0), COALESCE(MAX(superseded_at), '') "
                f"FROM project_analysis_findings WHERE project_slug = ? AND kind IN ({marks}) "
                "GROUP BY kind ORDER BY kind",
                (slug, *kinds),
            ).fetchall()
            m = conn.execute(
                "SELECT kind, COUNT(*), COALESCE(MAX(id), 0), COALESCE(MAX(surveyed_at), '') "
                f"FROM project_analysis_metrics WHERE project_slug = ? AND kind IN ({marks}) "
                "GROUP BY kind ORDER BY kind",
                (slug, *kinds),
            ).fetchall()
        # Index access, not tuple(row): RowWrapper iterates its KEYS, sqlite3.Row its values.
        return (tuple(tuple(r[i] for i in range(6)) for r in f),
                tuple(tuple(r[i] for i in range(4)) for r in m))

    def get_file_inventory_with_sizes(self, slug: str, *, include_vendored: bool = False) -> list[dict]:
        """Return file paths, sizes, and git mode bits from the inventory for a project.

        Each dict has keys: ``file_path`` (str), ``file_size_bytes`` (int),
        and ``file_mode`` (str, '' if never captured — see D9 Tier 1 of the
        Assessment sub-resource cataloging plan).
        """
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT file_path, file_size_bytes, file_mode, COALESCE(vendored, 0) AS vendored "
                "FROM project_file_inventory WHERE project_slug = ?"
                + ("" if include_vendored else " AND COALESCE(vendored, 0) = 0"),
                (slug,),
            ).fetchall()
        return [
            {
                "file_path": r["file_path"],
                "file_size_bytes": r["file_size_bytes"] or 0,
                "file_mode": r["file_mode"] or "",
                "vendored": bool(r["vendored"]),
            }
            for r in rows
        ]

    # ── Egeria integration ────────────────────────────────────────────────────

    def get_egeria_asset_guid(self, slug: str) -> str | None:
        """Return the cached GUID of this project's own Egeria element, or None.

        Named for the repository's Asset since 2026-09-14; since TR-89 (2026-11-19) the element is a
        SourceControlLibrary again (see egeria_publisher.py's module docstring). The column name and this
        method's name are unchanged, only what they point at."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            row = conn.execute(
                "SELECT egeria_asset_guid FROM projects WHERE slug = ?", (slug,)
            ).fetchone()
        if row:
            return row["egeria_asset_guid"] or None
        return None

    def set_egeria_asset_guid(self, slug: str, guid: str) -> None:
        """Persist the GUID of this project's own Egeria Asset."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            conn.execute(
                "UPDATE projects SET egeria_asset_guid = ? WHERE slug = ?",
                (guid, slug),
            )

    # ── Egeria linkage divergence (see egeria_linkage_status's DDL comment) ──

    def mark_egeria_linkage_stale(
        self, entity_type: str, entity_slug: str, stale_guid: str = "", detail: str = "",
    ) -> None:
        """Record that this entity's cached Egeria GUIDs can no longer be trusted.

        Deliberately does not clear the GUIDs. A stale root GUID means the whole
        Egeria-side lineage RE cached beneath it is *unverifiable*, not
        automatically wrong — recreating in place risks duplicating Egeria
        elements and silently discarding catalog history that may still matter.
        The GUIDs are kept so a human can see what RE had, and so "republish"
        can report exactly what it is replacing.

        `detected_at` is the FIRST time this was found stale, and is preserved
        across repeat calls (e.g. `recheck_all_linkages` re-confirming an
        already-stale link) rather than overwritten — found live 2026-09-26:
        a recheck bumped `detected_at` to the recheck's own timestamp, so a
        link stale since 2026-09-22 read as "stale since <today>" on every
        re-confirmation. `last_checked_at` is the one that always advances —
        "how long has this been broken" and "how fresh is this reading" are
        two separate facts, both honest.
        """
        from datetime import timezone
        now = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO egeria_linkage_status
                       (entity_type, entity_slug, status, stale_guid, detected_at,
                        last_checked_at, detail)
                   VALUES (?, ?, 'stale', ?, ?, ?, ?)
                   ON CONFLICT (entity_type, entity_slug) DO UPDATE SET
                       status='stale', stale_guid=excluded.stale_guid,
                       detected_at=CASE WHEN egeria_linkage_status.status='stale'
                                        THEN egeria_linkage_status.detected_at
                                        ELSE excluded.detected_at END,
                       last_checked_at=excluded.last_checked_at,
                       detail=excluded.detail""",
                (entity_type, entity_slug, stale_guid, now, now, detail),
            )

    def mark_egeria_linkage_uncatalogued(
        self, entity_type: str, entity_slug: str, detail: str = "",
    ) -> None:
        """Re-word a flag for an entity that has NO publish at all.

        'stale' says something once resolved and no longer does; for a slug
        with no survey/report there was never anything to go stale. The honest
        status is 'uncatalogued' ("not catalogued, publish needed").
        `detected_at` is preserved while the row stays uncatalogued;
        `last_checked_at` always advances.
        """
        from datetime import timezone
        now = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO egeria_linkage_status
                       (entity_type, entity_slug, status, stale_guid, detected_at,
                        last_checked_at, detail)
                   VALUES (?, ?, 'uncatalogued', '', ?, ?, ?)
                   ON CONFLICT (entity_type, entity_slug) DO UPDATE SET
                       status='uncatalogued', stale_guid='',
                       detected_at=CASE WHEN egeria_linkage_status.status='uncatalogued'
                                        THEN egeria_linkage_status.detected_at
                                        ELSE excluded.detected_at END,
                       last_checked_at=excluded.last_checked_at,
                       detail=excluded.detail""",
                (entity_type, entity_slug, now, now, detail),
            )

    def list_egeria_linkages(
        self, entity_type: str, statuses: tuple[str, ...] = ("stale", "uncatalogued"),
    ) -> list[dict]:
        """Every flagged row of one entity_type, whatever the current scan
        happens to contain — the heal pass keys on THESE rows."""
        placeholders = ",".join(["?"] * len(statuses))
        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM egeria_linkage_status WHERE entity_type=? "
                f"AND status IN ({placeholders}) ORDER BY entity_slug",
                (entity_type, *statuses),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_egeria_linkage(self, entity_type: str, entity_slug: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM egeria_linkage_status WHERE entity_type=? AND entity_slug=?",
                (entity_type, entity_slug),
            ).fetchone()
        return dict(row) if row else None

    def get_egeria_linkages_for_entities(
        self, entity_type: str, entity_slugs: list[str],
    ) -> dict[str, dict]:
        """The batch form of `get_egeria_linkage`, one query for every slug
        instead of one per entity. Added 2026-09-29 round 2 for
        `list_projects`'s N+1 fix, used via `egeria_linkage.describe_publish_
        status` through a small prefetched-dict shim (`web/routes/projects.py`'s
        `_PrefetchedLinkageRegistry`) rather than duplicating that function's
        logic — `describe_publish_status` only ever calls `get_egeria_linkage`
        on whatever `registry` it's given, so a shim backed by this batch
        result runs the exact same, already-tested code path."""
        if not entity_slugs:
            return {}
        slugs = list(dict.fromkeys(entity_slugs))
        placeholders = ",".join(["?"] * len(slugs))
        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM egeria_linkage_status WHERE entity_type=? "
                f"AND entity_slug IN ({placeholders})",
                tuple([entity_type, *slugs]),
            ).fetchall()
        return {r["entity_slug"]: dict(r) for r in rows}

    def list_stale_egeria_linkages(self) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM egeria_linkage_status WHERE status='stale' "
                "ORDER BY detected_at DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def clear_egeria_linkage_status(self, entity_type: str, entity_slug: str) -> bool:
        """Drop the divergence record — the linkage is trusted again.

        Deletes rather than setting status='ok': absence already means healthy
        (see the DDL comment), so an 'ok' row would be a second representation
        of the same state and something else to keep consistent.
        """
        with self._conn() as conn:
            cur = conn.execute(
                "DELETE FROM egeria_linkage_status WHERE entity_type=? AND entity_slug=?",
                (entity_type, entity_slug),
            )
        return cur.rowcount > 0

    # ── Egeria outbox — pending element writes ─────────────────────────────
    # docs/outbox-publishing-design.md §5. The apply side lives in
    # egeria_outbox.py; this class owns only the rows.

    #: A row that has failed this many times is dead-lettered rather than
    #: retried forever — the gap the rfa_actions precedent has, named in §3.
    OUTBOX_MAX_ATTEMPTS = 8

    #: Terminal states. 'done' succeeded; 'dead' exhausted its attempts and
    #: needs a human. Neither is ever picked up again by the drain.
    #: 'superseded' (2026-10-07) is a third terminal state: the row's own write did NOT succeed and is not
    #: wanted any more because other row(s) carry the same intent. It is not 'done' (that claims the write
    #: succeeded) and not 'dead' (that asks a human to look). The status column is TEXT, so no migration.
    OUTBOX_TERMINAL = ("done", "dead", "superseded")

    def enqueue_outbox_element(
        self, entity_type: str, entity_slug: str, element_kind: str,
        qualified_name: str, payload: dict, *, run_id: str = "",
        depends_on_id: int | None = None, retired: "tuple[str, str] | None" = None,
    ) -> int:
        """Record one pending Egeria element write. Returns its row id.

        Callers enqueue inside the same local transaction that records the
        survey, then drain — so a crash between "we recorded the survey" and
        "we told Egeria" is impossible, which is the per-process hole in §2.

        qualified_name must be the SAME string the apply step will search for
        and create with. For annotations that means the caller's own run
        timestamp is already baked in (see annotation_props.publish_annotations)
        — a retry replays the stored payload and therefore produces a
        byte-identical qualifiedName, which is what makes the replay converge
        instead of duplicating.
        """
        if not qualified_name:
            raise ValueError("qualified_name is the idempotency key and cannot be empty")
        now = datetime.utcnow().isoformat()
        # Brief F round 3: `retired=(status, note)` records a decision that was NEVER to be sent (a refusal) as a
        # row that is born terminal ('cancelled' or 'dead', with its words), so no drain can claim it in between.
        status, note, next_at, completed = "pending", "", now, ""
        if retired is not None:
            status, note = retired
            if status not in ("cancelled", "dead"):
                raise ValueError(f"a retired outbox row is 'cancelled' or 'dead', not {status!r}")
            next_at, completed = "", now
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO egeria_outbox "
                "(entity_type, entity_slug, run_id, element_kind, qualified_name, "
                " payload_json, depends_on_id, status, attempts, next_attempt_at, created_at, "
                " last_error, completed_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)",
                (entity_type, entity_slug, run_id, element_kind, qualified_name,
                 json.dumps(payload), depends_on_id, status, next_at, now, note[:2000], completed),
            )
            row_id = getattr(cur, "lastrowid", None)
            if row_id is None:
                row_id = conn.execute(
                    "SELECT id FROM egeria_outbox WHERE qualified_name=? "
                    "ORDER BY id DESC LIMIT 1", (qualified_name,),
                ).fetchone()["id"]
        return int(row_id)

    #: States in which a row for the same (entity, kind, qualified_name) already stands for the intent.
    OUTBOX_LIVE_OR_DONE = ("pending", "failed", "running", "done")

    #: The payload keys that name who asked for a queued write (Brief Z2/Z3: `egeria_outbox.requester_fields`).
    OUTBOX_REQUESTER_KEYS = ("by", "portal_role")

    def enqueue_outbox_element_once(
        self, entity_type: str, entity_slug: str, element_kind: str,
        qualified_name: str, payload: dict, *, run_id: str = "",
        depends_on_id: int | None = None,
    ) -> int:
        """Idempotent `enqueue_outbox_element`: returns the existing row's id instead of adding a second.

        For kinds whose qualified_name is a synthetic identity key (collection memberships), a repeated
        request (the owner pressing a verdict twice, 2026-10-07) must not queue a second full set. The
        lookup is by (entity_type, entity_slug, element_kind, qualified_name):

        * a pending / failed / running / done row exists -> return the newest, add nothing;
        * the newest row is 'dead' -> revive THAT row (attempts reset, same as `retry_outbox_element`) and
          return it. A repeated request after a dead row is an explicit "try again", and one row per key
          keeps the history on the row rather than stacking identical dead rows;
        * only 'cancelled' / 'superseded' rows (deliberately retired) or none -> insert a new row.

        There is no unique index to lean on (the table has none and this adds no DDL), so the check and the
        insert share one connection/transaction.
        """
        if not qualified_name:
            raise ValueError("qualified_name is the idempotency key and cannot be empty")
        now = datetime.utcnow().isoformat()
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, status FROM egeria_outbox WHERE entity_type=? AND entity_slug=? "
                "AND element_kind=? AND qualified_name=? ORDER BY id DESC",
                (entity_type, entity_slug, element_kind, qualified_name),
            ).fetchall()
            for r in rows:
                if r["status"] in self.OUTBOX_LIVE_OR_DONE:
                    return int(r["id"])
            if rows and rows[0]["status"] == "dead":
                # Brief Z3 round 2: a revived row is now THIS request's write. Its requester (`by`, and a
                # `portal_role` recorded from the verified caller) is the reviver's, never the old one's, so the
                # drain re-checks and stamps the person who asked again. Other payload keys are kept.
                old = conn.execute("SELECT payload_json FROM egeria_outbox WHERE id=?",
                                   (rows[0]["id"],)).fetchone()
                try:
                    merged = json.loads((old["payload_json"] if old else "") or "{}")
                except (TypeError, ValueError):
                    merged = {}
                if not isinstance(merged, dict):
                    merged = {}
                for key in self.OUTBOX_REQUESTER_KEYS:
                    merged.pop(key, None)
                    if key in payload:
                        merged[key] = payload[key]
                conn.execute(
                    "UPDATE egeria_outbox SET status='pending', claimed_at='', attempts=0, "
                    "next_attempt_at=?, last_error='', payload_json=? WHERE id=? AND status='dead'",
                    (now, json.dumps(merged), rows[0]["id"]),
                )
                return int(rows[0]["id"])
            cur = conn.execute(
                "INSERT INTO egeria_outbox "
                "(entity_type, entity_slug, run_id, element_kind, qualified_name, "
                " payload_json, depends_on_id, status, attempts, next_attempt_at, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', 0, ?, ?)",
                (entity_type, entity_slug, run_id, element_kind, qualified_name,
                 json.dumps(payload), depends_on_id, now, now),
            )
            row_id = getattr(cur, "lastrowid", None)
            if row_id is None:
                row_id = conn.execute(
                    "SELECT id FROM egeria_outbox WHERE qualified_name=? "
                    "ORDER BY id DESC LIMIT 1", (qualified_name,),
                ).fetchone()["id"]
        return int(row_id)

    def claim_due_outbox_elements(
        self, limit: int = 200, now: str | None = None, run_id: str | None = None,
        element_id: int | None = None, exclude_kinds: "tuple[str, ...] | list[str] | frozenset | None" = None,
        as_presser_by: str | None = None,
    ) -> list[dict]:
        """Rows ready to attempt, oldest first.

        A row is due when it is pending/failed, its backoff has elapsed, AND
        its dependency (if any) is 'done'. That last clause is the whole point
        of depends_on_id: annotations cannot be attempted before the report
        they hang off, so a partial drain leaves a coherent prefix rather than
        orphans.

        `element_id` scopes the claim to exactly one row — the "attempt this
        one write immediately" case (`doc_sources.py`'s add/remove routes,
        Egeria publish-state fix round 3, 2026-09-29): `run_id` scoping isn't
        precise enough there, since doc-source publish/unpublish rows are
        enqueued with no `run_id` at all (there is no "publish run" they
        belong to the way an annotation batch has one), so an unscoped or
        run_id-scoped claim could take a batch of unrelated pending rows
        instead of just the one just enqueued. Still due-gated (backoff,
        dependency) same as any other claim — this is a precise scope, not a
        bypass of the ordinary claim rules.

        **This is a real claim.** Select and status transition happen in ONE
        transaction (`self._conn()` below), so two drainers cannot both take
        the same row — fixed 2026-09-19, see
        `OUTBOX-DRAIN-RACE-FIXED.md`. A claimed row moves to
        `status='running'` with `claimed_at` set to `now`; on Postgres the
        `SELECT` additionally carries `FOR UPDATE SKIP LOCKED`, so a second,
        concurrent transaction skips rows the first is mid-claim on rather
        than blocking or re-reading them once the first commits. SQLite has no
        `SKIP LOCKED`, but needs none: it serialises writers itself, so the
        single transaction already gives the same guarantee there.

        This docstring used to say the opposite ("despite the name, it does
        not claim") — accurate when written (2026-09-02), stale from the
        moment the fix above landed a few hours later, and left uncorrected
        until now. A `claim_` function that performs no claim, *documented* as
        not claiming, is exactly the kind of doc a later reader trusts over
        the code; the failure mode this repeats is the same shape as the
        original bug it described, just inverted.

        A row can still be stranded in `running` if its claimer dies before
        marking it done/failed/pending — `CLAIM_LEASE_SECONDS` bounds that:
        once `claimed_at` is older than the lease, the row is due again (see
        the `status = 'running' AND claimed_at <= ?` clause below). A caller
        that claims rows and then cannot even attempt them (no Egeria client
        reachable) should call `release_outbox_claim()` immediately rather
        than wait out the lease — see `drain_outbox`'s no-client branch.

        `exclude_kinds` (Brief F) leaves rows of those kinds unclaimed: the background drain passes the feedback
        kinds, which only their author's own Publish may send.

        A row enqueued inside a pressed run (2026-10-23: its payload names the key `"as_presser"`, `_as_presser_sql`)
        is never claimed by default, whatever the key's value: only `as_presser_by=<user>`, passed by that run's own
        inline drain as the person who pressed (`drain_outbox(drain_as_presser=True)`), claims such a row, and only
        when the payload's `by` is that user. A mismatch, or a payload that cannot be parsed, leaves the row waiting.

        `run_id` scopes the claim to one publish's rows. A publisher that
        enqueues and then drains inline needs its OWN annotations written
        before it returns; an unscoped claim takes the oldest due rows in the
        table, which could be another resource's backlog entirely — leaving
        the caller believing it had published when it had in fact drained
        someone else's queue.
        """
        now = now or datetime.utcnow().isoformat()
        lease_cutoff = (
            datetime.fromisoformat(now) - timedelta(seconds=CLAIM_LEASE_SECONDS)
        ).isoformat()
        _nd_clause, _nd_params = self._non_destructive_sql()
        sql = (
            "SELECT o.id, o.payload_json FROM egeria_outbox o "
            # A correlated EXISTS rather than a LEFT JOIN: Postgres rejects
            # "FOR UPDATE ... nullable side of an outer join" outright, and the
            # SQLite unit tests cannot see that — they were green while this
            # raised FeatureNotSupported against the real backend.
            "WHERE (o.status IN ('pending', 'failed') "
            f"       OR (o.status = 'running' AND o.claimed_at <= ? AND {_nd_clause})) "
            "  AND o.next_attempt_at <= ? "
            "  AND (o.depends_on_id IS NULL OR EXISTS ("
            "        SELECT 1 FROM egeria_outbox dep "
            "        WHERE dep.id = o.depends_on_id AND dep.status = 'done')) "
        )
        params: list = [lease_cutoff, *_nd_params, now]
        if run_id is not None:
            sql += "  AND o.run_id = ? "
            params.append(run_id)
        if element_id is not None:
            sql += "  AND o.id = ? "
            params.append(element_id)
        if exclude_kinds:
            # Brief F: kinds only their author may send (feedback) are never claimed by a drain that is not that
            # person's own request (the background Daemon drain passes them here).
            kinds = sorted(exclude_kinds)
            sql += f"  AND o.element_kind NOT IN ({','.join('?' * len(kinds))}) "
            params.extend(kinds)
        if as_presser_by is None:
            # 2026-10-23: one text rule, the same SQL on both dialects (no JSON parse, so a corrupt payload cannot
            # abort the claim): a payload naming the key is marked, whatever its value. A wrong guess only makes a
            # row wait; it never hands a pressed row to a drain that is not the presser's own.
            sql += f"  AND NOT {self._as_presser_sql()} "
            params.append(AS_PRESSER_LIKE)
        sql += "ORDER BY o.id ASC LIMIT ?"
        params.append(limit)

        # Select and mark in ONE transaction, so two drainers cannot both take
        # the same row. On Postgres the FOR UPDATE SKIP LOCKED makes the losing
        # claimer skip the locked rows outright instead of blocking on them;
        # SQLite serialises writers itself, so the same transaction suffices.
        with self._conn() as conn:
            self._kill_lapsed_destructive_claims(conn, lease_cutoff)
            if conn.is_postgres:
                sql += " FOR UPDATE SKIP LOCKED"
            found = conn.execute(sql, tuple(params)).fetchall()
            ids = [r["id"] for r in found
                   if as_presser_by is None or self._presser_may_claim(r["payload_json"], as_presser_by)]
            if not ids:
                return []
            marks = ",".join("?" * len(ids))
            conn.execute(
                f"UPDATE egeria_outbox SET status='running', claimed_at=? "  # noqa: S608
                f"WHERE id IN ({marks})",
                tuple([now, *ids]),
            )
            rows = conn.execute(
                f"SELECT * FROM egeria_outbox WHERE id IN ({marks}) ORDER BY id ASC",  # noqa: S608
                tuple(ids),
            ).fetchall()
        return [dict(r) for r in rows]

    @staticmethod
    def _as_presser_sql() -> str:
        """SQL (one `?`: `AS_PRESSER_LIKE`) that is true for an outbox row whose payload text names the key
        `"as_presser"`, whatever its value, nesting or validity. The same text rule on SQLite and Postgres: no JSON
        parse (a `::jsonb` cast aborts the whole claim on one corrupt or `\\u0000` payload). Fail-safe: a row it
        wrongly counts as marked only waits; it is never written as the service account. Every writer is `json.dumps`,
        which writes the key only when the row is marked (`True`); an unmarked row omits it."""
        return "(COALESCE(o.payload_json, '') LIKE ? ESCAPE '!')"

    @staticmethod
    def _presser_may_claim(payload_json: object, user: str) -> bool:
        """Whether a drain as `user` (a pressed run's own inline drain) may claim this row: an unmarked row, yes; a
        marked one only when its parsed payload's `by` is `user`. Unparseable or a mismatch: no, it waits."""
        text = payload_json if isinstance(payload_json, str) else ""
        if f'"{AS_PRESSER_KEY}"' not in text:
            return True
        try:
            payload = json.loads(text)
        except (ValueError, TypeError):
            return False
        return bool(user) and isinstance(payload, dict) and payload.get("by") == user

    @staticmethod
    def _non_destructive_sql() -> tuple[str, list]:
        """SQL (and params) that is true for an outbox row whose kind does not archive, delete or detach. A lapsed
        lease may only be reclaimed for such a row: the first send of a destructive write may have landed."""
        from resource_explorer.egeria_outbox import DESTRUCTIVE_KIND_WORDS, DESTRUCTIVE_OUTBOX_KINDS

        kinds = sorted(DESTRUCTIVE_OUTBOX_KINDS)
        clause = f"o.element_kind NOT IN ({','.join('?' * len(kinds))})"
        params: list = list(kinds)
        for w in DESTRUCTIVE_KIND_WORDS:
            # ESCAPE: `_` is a LIKE wildcard ('leave_out' would match 'leaveXout'). Same text on SQLite and Postgres.
            clause += " AND LOWER(o.element_kind) NOT LIKE ? ESCAPE '\\'"
            params.append("%" + w.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
        return clause, params

    def _kill_lapsed_destructive_claims(self, conn, lease_cutoff: str) -> list[int]:
        """A destructive row whose claim lapsed is dead, not due again: the drain never re-sends a destructive write
        (the claimer may have sent it and died before recording it). Returns the ids it killed."""
        from resource_explorer.egeria_outbox import CLAIM_LAPSED_DESTRUCTIVE

        clause, params = self._non_destructive_sql()
        rows = conn.execute(
            "SELECT o.id FROM egeria_outbox o WHERE o.status = 'running' AND o.claimed_at <= ? "
            f"AND NOT ({clause})", (lease_cutoff, *params)).fetchall()
        ids = [r["id"] for r in rows]
        if ids:
            marks = ",".join("?" * len(ids))
            conn.execute(
                f"UPDATE egeria_outbox SET status='dead', claimed_at='', next_attempt_at='', last_error=? "  # noqa: S608
                # Re-checked at the write: a slow claimer may have marked the row done since the SELECT.
                f"WHERE id IN ({marks}) AND status='running' AND claimed_at <= ?",
                (CLAIM_LAPSED_DESTRUCTIVE, *ids, lease_cutoff))
        return ids

    def peek_due_outbox_elements(self, *, limit: int = 200, run_id: str | None = None,
                                 now: str | None = None) -> list[dict]:
        """Which rows a drain WOULD take, without taking them.

        `claim_due_outbox_elements` is a real claim now: calling it marks rows
        'running'. Anything that wants to look — a test asserting another run's
        rows were left alone, a status panel, a person asking what is queued —
        needs this instead, or the act of looking becomes the act of taking.
        """
        now = now or datetime.utcnow().isoformat()
        lease_cutoff = (
            datetime.fromisoformat(now) - timedelta(seconds=CLAIM_LEASE_SECONDS)
        ).isoformat()
        _nd_clause, _nd_params = self._non_destructive_sql()
        sql = (
            "SELECT o.* FROM egeria_outbox o "
            # A correlated EXISTS rather than a LEFT JOIN: Postgres rejects
            # "FOR UPDATE ... nullable side of an outer join" outright, and the
            # SQLite unit tests cannot see that — they were green while this
            # raised FeatureNotSupported against the real backend.
            "WHERE (o.status IN ('pending', 'failed') "
            f"       OR (o.status = 'running' AND o.claimed_at <= ? AND {_nd_clause})) "
            "  AND o.next_attempt_at <= ? "
            "  AND (o.depends_on_id IS NULL OR EXISTS ("
            "        SELECT 1 FROM egeria_outbox dep "
            "        WHERE dep.id = o.depends_on_id AND dep.status = 'done')) "
        )
        params: list = [lease_cutoff, *_nd_params, now]
        if run_id is not None:
            sql += "  AND o.run_id = ? "
            params.append(run_id)
        sql += "ORDER BY o.id ASC LIMIT ?"
        params.append(limit)
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(sql, tuple(params)).fetchall()]

    def release_outbox_claim(self, row_ids: "list[int]") -> None:
        """Hand claimed rows back, unchanged, as if they had never been taken.

        Status returns to 'pending', attempts and next_attempt_at untouched.
        The caller claimed the rows and then found it could not even try —
        no Egeria client, an aborted batch — and that is not a failed attempt.
        Without this, an outage would strand rows in 'running' for the whole
        CLAIM_LEASE_SECONDS, which is a slower, quieter version of exactly the
        thing the no-burn rule in drain_outbox exists to prevent.
        """
        if not row_ids:
            return
        marks = ",".join("?" * len(row_ids))
        with self._conn() as conn:
            conn.execute(
                f"UPDATE egeria_outbox SET status='pending', claimed_at='' "  # noqa: S608
                f"WHERE id IN ({marks}) AND status='running'",
                tuple(row_ids),
            )

    def mark_outbox_done(self, row_id: int, egeria_guid: str = "", *, note: str = "") -> None:
        """Record the element as written, with the GUID it resolved to.

        Once egeria_guid is set, a later retry of this row needs no
        qualifiedName search at all — the GUID is Egeria's primary identity,
        and the search is only how a row that never recorded one discovers it
        nonetheless landed.

        `note` is kept in last_error on the done row (as `mark_outbox_superseded` keeps its words), for a
        write that succeeded with something still to say, e.g. "written; properties not confirmed: …".
        Without one, last_error is cleared as before.
        """
        with self._conn() as conn:
            conn.execute(
                "UPDATE egeria_outbox SET status='done', claimed_at='', egeria_guid=?, "
                "completed_at=?, last_error=? WHERE id=?",
                (egeria_guid, datetime.utcnow().isoformat(), (note or "")[:2000], row_id),
            )

    def mark_outbox_superseded(self, row_id: int, by_ids: "list[int]", note: str) -> bool:
        """Retire a row whose own write did not succeed and is no longer wanted because other row(s) carry
        the same intent. Terminal: the drain never claims it, `retry_outbox_element` (dead only) leaves it.

        Honest where 'done' was not: 'done' says the row's write succeeded. last_error records the note and
        the superseding row ids. Only a row that is not already done/superseded is changed; returns whether
        it changed one. `by_ids` must be non-empty (a supersede with no superseder is a lie) and must not
        contain the row itself.
        """
        ids = [int(i) for i in by_ids or []]
        if not ids:
            raise ValueError("mark_outbox_superseded needs the id(s) of the row(s) that supersede it")
        if int(row_id) in ids:
            raise ValueError("a row cannot supersede itself")
        text = f"superseded by outbox row(s) {', '.join(str(i) for i in ids)}: {note}".strip()
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE egeria_outbox SET status='superseded', claimed_at='', next_attempt_at='', "
                "last_error=?, completed_at=? WHERE id=? AND status NOT IN ('done', 'superseded')",
                (text[:2000], datetime.utcnow().isoformat(), int(row_id)),
            )
        return (cur.rowcount or 0) > 0

    def mark_outbox_deferred(self, row_id: int, note: str, *, claimed_at: str | None = None,
                             delay_seconds: int = 0) -> None:
        """Hand one claimed row back to 'pending' without burning an attempt,
        recording WHY: its referent(s) — another annotation this row's
        `AnnotationExtension` link points at — have not been applied yet.

        Distinct from `mark_outbox_failed`: this is not a failed attempt (no
        `attempts` increment, no exponential backoff), because the row is not
        broken — it is early, and will very likely succeed on the very next
        drain once its referent lands (rows drain in id order, so a run's own
        annotations normally apply before its own links are even attempted).
        Distinct from `release_outbox_claim`: that one is for an outage with
        no Egeria client reachable at all and hands back every claimed row
        identically; this is a per-row, expected-to-resolve-itself wait, and
        keeps the reason on the row so Admin -> Publish Queue shows it rather
        than a bare 'pending' with no explanation.
        """
        with self._conn() as conn:
            # Only the claim being handed back (Brief T round 3): a row the lapse rule killed as dead in between, or
            # one a later claimer re-took after the lease, is left exactly as it is. Dead stays terminal.
            # Brief F round 4: `delay_seconds` pushes the next attempt out (an access re-check Egeria could not
            # answer is not retried on every drain); 0 keeps the row due at once, as before.
            if delay_seconds:
                due = (datetime.utcnow() + timedelta(seconds=int(delay_seconds))).isoformat()
                sql = ("UPDATE egeria_outbox SET status='pending', claimed_at='', last_error=?, next_attempt_at=? "
                       "WHERE id=? AND status='running'")
                params: list = [note[:2000], due, row_id]
            else:
                sql = ("UPDATE egeria_outbox SET status='pending', claimed_at='', last_error=? "
                       "WHERE id=? AND status='running'")
                params = [note[:2000], row_id]
            if claimed_at:
                sql += " AND claimed_at=?"
                params.append(claimed_at)
            conn.execute(sql, tuple(params))

    def complete_publish_run_if_done(self, publish_run_id: str) -> bool:
        """Resolve the activity row that reported this run as `published: "queued"`, by the run's proof
        (`publish_proofs`, from its outbox rows: annotations, `::links`, `::read_back`), never by "all writes
        done": since 2026-10-14 a run is published only once its `publish_read_back` row is done.

        * proof `read_back` — flips to `published: True` (below, "All done");
        * proof `failed` — flips to `published: False` (below, "Any dead");
        * proof `queued` — untouched; a run with no read-back row whose writes are all done gets one queued
          (`_queue_missing_read_back`: runs enqueued before the read-back existed).

        The original contract, with "done" now meaning "read back":

        * **All done, none dead** — the honest success case. Flips to
          `published: True`, appends "Published at <ts>." to the summary,
          and — if the row carries a `pending_published_record` (see
          egeria_publisher.py's `publish()`) — makes the badge-table writes
          (`record_published_annotation_types`/`record_published_analyses`)
          NOW, at the point they are actually true, rather than at enqueue
          time (which flipped the ☁ Published badge before anything had
          reached Egeria — the bug this deferral exists to fix).
        * **Any dead, and nothing still pending** — NOT success. Flips to
          `published: False` (not a fifth state: `False` is what already
          means "something needs a human", and it is what renders the ☁
          Publish retry button — the right action here) and appends "N
          Egeria write(s) failed permanently — see the Publish Queue" to the
          summary. No badge-table writes: the run's outbox rows genuinely
          did not all land, so the badge tables would be recording annotation
          types this publish did not actually get to Egeria.
        * **Still pending** — untouched; `published` stays `"queued"`.

        Returns False (a no-op) when: no rows exist for this run_id (nothing
        was ever enqueued under it, or a typo); some row is still pending,
        failed-and-backing-off, or running (not done yet); no activity row
        carries this `publish_run_id`; or that activity row's `published` is
        no longer `"queued"` (already flipped by an earlier pass, or was
        never the deferred path to begin with) — otherwise True, for either
        of the two flips above. Idempotent either way: a later call finds
        `published` no longer `"queued"` and does nothing.
        """
        if not publish_run_id:
            return False
        proof = self.publish_proofs([publish_run_id]).get(publish_run_id)
        if proof is None:
            return False
        # The newest entry of this run that still says queued: a run can name more than one entry (its run row and
        # the publisher's own catalog entry), and only the one that reported "queued" is flipped.
        row, detail = None, {}
        with self._conn() as conn:
            for cand in conn.execute(
                "SELECT id, summary, detail FROM activity_log "
                "WHERE publish_run_id = ? ORDER BY ts DESC",
                (publish_run_id,),
            ).fetchall():
                try:
                    cand_detail = json.loads(cand["detail"] or "{}")
                except (TypeError, ValueError):
                    continue
                if isinstance(cand_detail, dict) and cand_detail.get("published") == "queued":
                    row, detail = cand, cand_detail
                    break
        if row is None:
            return False
        if proof["state"] not in ("read_back", "failed"):
            if proof["state"] != "queued":
                return False          # "could not verify" (or unreadable): never flipped either way
            # A run queued before the read-back existed (2026-10-14) has none: once its writes are all done, queue
            # it, so it can still become "published · read back" — never by being assumed.
            self._queue_missing_read_back(publish_run_id, detail)
            return False
        dead = proof.get("failed", 0) if proof["state"] == "failed" else 0
        with self._conn() as conn:
            pending_record = detail.pop("pending_published_record", None)
            base_summary = row["summary"] or ""
            if dead:
                # Not success: some element(s) exhausted their retries and
                # will never apply on their own. False is the existing
                # "needs a human" state — rendering the ☁ Publish retry
                # button is the correct behaviour here, not a new state.
                detail["published"] = False
                detail["published_failed_count"] = dead
                summary = (f"{base_summary} {self.PUBLISH_FAILED_WORD}: {dead} Egeria write(s) failed "
                           f"permanently — see the Publish Queue.")
            else:
                # Only the read-back proof gets here (proof state `read_back`): every write landed AND Egeria
                # answered them under the report.
                now = proof.get("at") or datetime.utcnow().isoformat()
                detail["published"] = True
                detail["published_at"] = now
                summary = f"{base_summary} {self.PUBLISH_READ_BACK_WORD} at {now}."
                if pending_record:
                    # Best-effort, same contract as the inline call site in
                    # egeria_publisher.py's publish() — a bookkeeping failure
                    # must never undo a publish that genuinely landed. The
                    # error is recorded onto the SAME detail this call is
                    # about to write, not merely logged, so it stays visible
                    # to whoever reads this activity entry rather than only
                    # to whoever thinks to check the server log.
                    try:
                        self.record_published_annotation_types(
                            pending_record["slug"],
                            set(pending_record.get("annotation_types") or []),
                            pending_record.get("report_guid", ""),
                        )
                        self.record_published_analyses(
                            pending_record["slug"],
                            pending_record.get("analyses") or [],
                            pending_record.get("report_guid", ""),
                        )
                    except Exception as exc:
                        bookkeeping_error = str(exc)
                        detail["pending_published_record_error"] = bookkeeping_error
                        log.warning(
                            "complete_publish_run_if_done: badge bookkeeping failed for "
                            "run_id %s: %s", publish_run_id, bookkeeping_error,
                        )
            conn.execute(
                "UPDATE activity_log SET detail = ?, summary = ? WHERE id = ?",
                (json.dumps(detail), summary, row["id"]),
            )
        return True

    def _queue_missing_read_back(self, publish_run_id: str, detail: dict) -> int | None:
        """Queue the read-back of a run that has none, once all of its writes are done (a run enqueued before the
        read-back existed). The report GUID comes from the run's own record (`pending_published_record`) or, failing
        that, from its annotation rows' `parentGUID`. Returns the row id, or None when nothing was queued."""
        from resource_explorer.egeria_outbox import (
            LINKS_SUFFIX, PUBLISH_READ_BACK, READ_BACK_SUFFIX, enqueue_publish_read_back,
        )

        rows = self.list_outbox_rows_for_runs(
            [publish_run_id, f"{publish_run_id}{LINKS_SUFFIX}", f"{publish_run_id}{READ_BACK_SUFFIX}"])
        if not rows or any(r["element_kind"] == PUBLISH_READ_BACK for r in rows):
            return None
        if any(r["status"] != "done" for r in rows):
            return None
        report_guid = str(((detail or {}).get("pending_published_record") or {}).get("report_guid") or "")
        if not report_guid:
            for r in rows:
                try:
                    report_guid = str((json.loads(r.get("payload_json") or "{}") or {}).get("parentGUID") or "")
                except (TypeError, ValueError):
                    report_guid = ""
                if report_guid:
                    break
        if not report_guid:
            return None
        return enqueue_publish_read_back(self, rows[0]["entity_type"], rows[0]["entity_slug"],
                                         publish_run_id, report_guid)

    def queue_missing_read_backs(self, limit: int = 50) -> int:
        """Queue a read-back for runs that name a publish run, still have its outbox rows, and have no read-back row:
        runs from before the read-back existed (2026-10-14), including ones already flipped to `published: True`,
        which would otherwise read "queued for publish" for ever. Bounded like `_queue_missing_read_back` (every
        write done, a report GUID found, one row per run by its key) and by `limit` runs per call, newest first.
        Returns how many were queued. Called from the scheduler's drain loop before the drain."""
        from resource_explorer.egeria_outbox import LINKS_SUFFIX, READ_BACK_SUFFIX

        with self._conn() as conn:
            rows = conn.execute(
                "SELECT a.publish_run_id AS run_id, a.detail AS detail FROM activity_log a "
                "WHERE a.publish_run_id <> '' "
                "AND EXISTS (SELECT 1 FROM egeria_outbox o WHERE o.run_id = a.publish_run_id) "
                "AND NOT EXISTS (SELECT 1 FROM egeria_outbox r WHERE r.run_id = a.publish_run_id || ?) "
                # A run with a dead row is already "publish failed": it never takes a slot (no starvation).
                "AND NOT EXISTS (SELECT 1 FROM egeria_outbox d WHERE d.status = 'dead' "
                "                AND d.run_id IN (a.publish_run_id, a.publish_run_id || ?)) "
                "ORDER BY a.ts DESC LIMIT ?",
                (READ_BACK_SUFFIX, LINKS_SUFFIX, int(limit)),
            ).fetchall()
        queued, seen = 0, set()
        for r in rows:
            if r["run_id"] in seen:
                continue
            seen.add(r["run_id"])
            try:
                detail = json.loads(r["detail"] or "{}")
            except (TypeError, ValueError):
                detail = {}
            if self._queue_missing_read_back(r["run_id"], detail if isinstance(detail, dict) else {}):
                queued += 1
        return queued

    def get_outbox_guids(self, row_ids: list[int]) -> dict[int, str]:
        """Map row id -> the GUID it resolved to, for rows that reached
        'done'. A row absent from the returned dict is 'not done' — pending,
        failed, or dead-lettered — the caller must not treat a missing key as
        an empty-string GUID; they mean different things (see
        `annotation_props.publish_annotations`'s own "guid vs. no guid" note).

        annotation-linking-plan Phase 2's own reason to exist: after
        `enqueue_annotations` + `drain_outbox` create this run's annotations,
        `egeria_publisher.py::_create_annotations` needs each one's actual
        GUID, by row id, to build its second `AnnotationExtension`-linking
        pass — the same-run in-memory GUIDs the plan's Phase 2 section
        describes, sourced from the outbox rows rather than threaded back
        through `drain_outbox`'s own return value (a summary count, not a
        per-row result, and changing that shape would ripple into every other
        caller of `drain_outbox`).
        """
        if not row_ids:
            return {}
        placeholders = ",".join("?" for _ in row_ids)
        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT id, egeria_guid FROM egeria_outbox "
                f"WHERE id IN ({placeholders}) AND status='done'",
                tuple(row_ids),
            ).fetchall()
        return {int(r["id"]): r["egeria_guid"] for r in rows if r["egeria_guid"]}

    def mark_outbox_failed(
        self, row_id: int, error: str, *, max_attempts: int | None = None,
        base_delay_seconds: int = 60, now: datetime | None = None,
    ) -> str:
        """Record a failed attempt and schedule the next one. Returns the new
        status — 'failed' (will retry) or 'dead' (exhausted).

        Exponential backoff, capped at a day: 1m, 2m, 4m ... The rfa_actions
        precedent retries every pass forever with no backoff and no ceiling,
        which is exactly how a permanently-broken write becomes invisible
        noise instead of a signal.
        """
        max_attempts = self.OUTBOX_MAX_ATTEMPTS if max_attempts is None else max_attempts
        now = now or datetime.utcnow()
        with self._conn() as conn:
            row = conn.execute(
                "SELECT attempts FROM egeria_outbox WHERE id=?", (row_id,)
            ).fetchone()
            if row is None:
                raise ValueError(f"No outbox row {row_id}")
            attempts = int(row["attempts"]) + 1
            if attempts >= max_attempts:
                status, next_at = "dead", ""
            else:
                delay = min(base_delay_seconds * (2 ** (attempts - 1)), 86400)
                status = "failed"
                next_at = (now + timedelta(seconds=delay)).isoformat()
            conn.execute(
                "UPDATE egeria_outbox SET status=?, claimed_at='', attempts=?, next_attempt_at=?, "
                "last_error=? WHERE id=?",
                (status, attempts, next_at, error[:2000], row_id),
            )
        return status

    def list_dead_outbox_elements(self, limit: int = 100) -> list[dict]:
        """Rows that exhausted their attempts — a stuck publish, visible to a
        human instead of retrying silently forever."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM egeria_outbox WHERE status='dead' "
                "ORDER BY id DESC LIMIT ?", (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def list_outbox_elements(
        self, status: str | None = None, run_id: str | None = None,
        entity_slug: str | None = None, limit: int = 200,
    ) -> list[dict]:
        """The detailed publish record behind an activity-log summary.

        The activity entry says "3 elements dead-lettered"; this is the list of
        which three, their qualifiedNames, how many attempts each took and what
        Egeria actually said. Newest first, because a stuck publish is read
        from the most recent failure backwards.
        """
        sql = "SELECT * FROM egeria_outbox"
        filters: list[str] = []
        params: list = []
        if status:
            filters.append("status = ?")
            params.append(status)
        if run_id:
            filters.append("run_id = ?")
            params.append(run_id)
        if entity_slug:
            filters.append("entity_slug = ?")
            params.append(entity_slug)
        if filters:
            sql += " WHERE " + " AND ".join(filters)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        with self._conn() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [dict(r) for r in rows]

    def list_outbox_rows_for_runs(self, run_ids: "list[str] | tuple[str, ...]") -> list[dict]:
        """Every outbox row whose run_id is one of `run_ids`, oldest first. Read-only."""
        ids = [r for r in (run_ids or []) if r]
        if not ids:
            return []
        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM egeria_outbox WHERE run_id IN ({','.join('?' * len(ids))}) ORDER BY id",  # noqa: S608
                tuple(ids),
            ).fetchall()
        return [dict(r) for r in rows]

    #: The three publish words (designer, REPLY-COST-LADDER-AND-PUBLISH-STATE.md §2, 2026-09-13).
    PUBLISH_QUEUED_WORD = "queued for publish"
    PUBLISH_READ_BACK_WORD = "published · read back"
    PUBLISH_FAILED_WORD = "publish failed"

    def publish_proofs(self, publish_run_ids: "list[str] | tuple[str, ...]") -> dict[str, dict]:
        """A publish run's state, from its own outbox rows (annotations, `::links`, `::read_back`), never from
        which code branch ran or from the `published` flag an activity row carries:

        * `read_back` · "published · read back": the run's `publish_read_back` row is done (`at` is when);
        * `failed` · "publish failed": a row of the run is dead; `words` are that row's (Egeria's) words;
        * `unverified` · "could not verify": the read-back read every page it may and did not see every annotation
          (neither published nor failed);
        * `queued` · "queued for publish": anything else with rows: a write or the read-back is still to land.
          A run whose writes are all done but whose read-back has not succeeded is queued, not published.

        A run_id with no rows at all is left out (no proof, no word: never assumed queued or published)."""
        from resource_explorer.egeria_outbox import (
            PUBLISH_READ_BACK, READ_BACK_UNVERIFIED, RUN_COMPANION_SUFFIXES, base_run_id,
        )

        bases = sorted({r for r in (publish_run_ids or []) if r})
        if not bases:
            return {}
        wanted = [b + suffix for b in bases for suffix in ("", *RUN_COMPANION_SUFFIXES)]
        by_run: dict[str, list[dict]] = {}
        for row in self.list_outbox_rows_for_runs(wanted):
            by_run.setdefault(base_run_id(row.get("run_id") or ""), []).append(row)
        out: dict[str, dict] = {}
        for base, rows in by_run.items():
            done_reads = [r for r in rows if r["element_kind"] == PUBLISH_READ_BACK and r["status"] == "done"]
            unverified = [r for r in done_reads
                          if (r.get("last_error") or "").startswith(READ_BACK_UNVERIFIED)]
            read_back = [r for r in done_reads if r not in unverified]
            dead = [r for r in rows if r["status"] == "dead"]
            if unverified and not read_back:
                out[base] = {"state": "unverified", "word": READ_BACK_UNVERIFIED, "at": "",
                             "words": unverified[-1].get("last_error") or ""}
            elif read_back:
                out[base] = {"state": "read_back", "word": self.PUBLISH_READ_BACK_WORD,
                             "at": read_back[-1].get("completed_at") or "", "words": ""}
            elif dead:
                first = next((r for r in dead if r["element_kind"] != PUBLISH_READ_BACK), dead[0])
                out[base] = {"state": "failed", "word": self.PUBLISH_FAILED_WORD, "at": "",
                             "words": (first.get("last_error") or "").strip() or "Egeria gave no words",
                             "failed": len(dead)}
            else:
                pending = sum(1 for r in rows if r["status"] in ("pending", "failed", "running"))
                out[base] = {"state": "queued", "word": self.PUBLISH_QUEUED_WORD, "at": "", "words": "",
                             "waiting": pending}
        return out

    def _pre_reset_of(self, slug: str, at: str, cache: dict | None = None) -> dict | None:
        """{at, words} when `at` (a publish's proof time) is before the latest Egeria reset for `slug` (its marker
        or the recorded reset); None otherwise, and None when either time cannot be read (no claim). A reset read
        that FAILS is logged and raised, never "no reset" (fix round 2): that would bring ✓ back silently. Callers
        say "could not check" (`_pre_reset_publish_proof`, `_attach_publish_proofs`)."""
        from resource_explorer.catalogue_commit import _known, _ts, pre_reset_words

        cache = {} if cache is None else cache
        if slug not in cache:
            try:
                cache[slug] = self.get_egeria_reset_at(slug or "")
            except Exception:
                log.exception("could not read the record of Egeria resets for %r", slug)
                raise
        reset = cache[slug]
        if not (_known(reset) and _known(at)) or _ts(at) >= _ts(reset):
            return None
        return {"at": reset, "words": pre_reset_words(reset)}

    def _pre_reset_publish_proof(self, proof: dict | None, slug: str, fallback_at: str = "",
                                 cache: dict | None = None) -> dict | None:
        """A `read_back` publish proof whose read-back (else `fallback_at`, the run's time) predates the latest
        Egeria reset becomes state `pre_reset`, word "published before the <date> reset · not in Egeria now" (the
        ◌ lane, never ✓; architect ruling (b), 2026-10-23). Every other proof is returned unchanged. For display
        only: `publish_proofs` itself (which the queued→published bookkeeping reads) is untouched."""
        if not proof or proof.get("state") != "read_back":
            return proof
        try:
            pre = self._pre_reset_of(slug, proof.get("at") or fallback_at, cache)
        except Exception as exc:  # noqa: BLE001 - never ✓ when the reset cannot be read: say it could not check
            return {"state": "unknown", "word": "publish not established", "at": proof.get("at") or "",
                    "words": f"the record of Egeria resets could not be read: {exc}"}
        if pre is None:
            return proof
        return {"state": "pre_reset", "word": pre["words"], "at": proof.get("at") or "", "reset_at": pre["at"],
                "words": ""}

    def _attach_publish_proofs(self, entries: list[dict]) -> list[dict]:
        """Put `publish_proof` on every activity entry that names a publish run with outbox rows, and `pre_reset`
        ({at, words}) on an entry that carries a publish and was logged before the latest Egeria reset, so its
        "published" words are said as history (`_pre_reset_publish_proof`)."""
        cache: dict = {}
        for e in entries:
            detail = e.get("detail")
            text = detail if isinstance(detail, str) else json.dumps(detail or {}, default=str)
            if e.get("publish_run_id") or '"publish_state"' in text or '"egeria_report_guid"' in text:
                try:
                    pre = self._pre_reset_of(e.get("entity_slug") or "", e.get("ts") or "", cache)
                except Exception as exc:  # noqa: BLE001 - said as history-unknown (◌), never as published
                    pre = {"at": "", "words": f"publish not established · the record of Egeria resets could not be "
                                              f"read: {exc}"}
                if pre is not None:
                    e["pre_reset"] = pre
        runs = [e.get("publish_run_id") for e in entries if e.get("publish_run_id")]
        if not runs:
            return entries
        try:
            proofs = self.publish_proofs(runs)
        except Exception as exc:  # noqa: BLE001 - a proof that could not be read is said, never a guessed word
            log.warning("publish proofs could not be read: %s", exc)
            proofs = {r: {"state": "unknown", "word": "publish not established", "at": "",
                          "words": f"the outbox could not be read: {exc}"} for r in runs}
        for e in entries:
            proof = proofs.get(e.get("publish_run_id") or "")
            if proof:
                e["publish_proof"] = self._pre_reset_publish_proof(proof, e.get("entity_slug") or "",
                                                                   e.get("ts") or "", cache)
        return entries

    def list_outbox_rows_for_kinds(self, entity_type: str, entity_slug: str,
                                   kinds: "tuple[str, ...] | list[str]") -> list[dict]:
        """Every outbox row of these kinds for one resource, newest first (Brief T: the tag and group states are
        read from these rows). Read-only; no limit, since one resource's curation rows are few."""
        kinds = list(kinds or [])
        if not kinds:
            return []
        marks = ",".join("?" * len(kinds))
        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM egeria_outbox WHERE entity_type = ? AND entity_slug = ? "  # noqa: S608
                f"AND element_kind IN ({marks}) ORDER BY id DESC",
                (entity_type, entity_slug, *kinds),
            ).fetchall()
        return [dict(r) for r in rows]

    def list_outbox_payloads(self, element_kind: str, payload_contains: str) -> list[dict]:
        """Every outbox row of one kind whose payload contains `payload_contains`, any status, oldest first.

        Read-only. For a repair that needs what RE asked Egeria to write (scripts/
        backfill_classification_annotations.py: the ClassificationAnnotation bodies), keyed by the row's
        `egeria_guid` and `qualified_name`. No limit: the substring is the filter, matched literally (LIKE's
        wildcards in it are escaped)."""
        literal = payload_contains.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, entity_type, entity_slug, run_id, element_kind, qualified_name, payload_json, status, "
                "egeria_guid, created_at, completed_at FROM egeria_outbox "
                "WHERE element_kind = ? AND payload_json LIKE ? ESCAPE '\\' ORDER BY id",
                (element_kind, f"%{literal}%"),
            ).fetchall()
        return [dict(r) for r in rows]

    def cancel_outbox_row(self, row_id: int, reason: str) -> bool:
        """Retire ONE row that was never applied (pending, or failed and backing off) because a later decision in
        RE supersedes it. `running`, `done` and `dead` rows are never changed: a running row may be landing now,
        a done one already landed, and a dead one is for a person. Returns whether it changed the row."""
        note = f"cancelled: {reason}" if reason else "cancelled"
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE egeria_outbox SET status = 'cancelled', claimed_at = '', last_error = ?, completed_at = ? "
                "WHERE id = ? AND status IN ('pending', 'failed')",
                (note[:2000], datetime.now(timezone.utc).isoformat(), int(row_id)),
            )
        return (cur.rowcount or 0) > 0

    def get_outbox_element(self, row_id: int) -> dict | None:
        """One outbox row by id, or None. Read-only."""
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM egeria_outbox WHERE id=?", (row_id,)).fetchone()
        return dict(row) if row else None

    def retry_outbox_element(self, row_id: int) -> bool:
        """Return a dead row to the queue, attempts reset. Returns whether it
        was actually revived.

        Dead-lettering is deliberately terminal — the drain will never pick the
        row up again on its own — so there has to be a way back for the common
        case where the cause was fixed outside RE (a permission granted, a
        server restarted). Restricted to 'dead': re-queueing a row that is
        merely backing off would discard the backoff, and re-queueing a 'done'
        row would re-apply a completed write.
        """
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE egeria_outbox SET status='pending', claimed_at='', attempts=0, "
                "next_attempt_at=?, last_error='' WHERE id=? AND status='dead'",
                (datetime.utcnow().isoformat(), row_id),
            )
            revived = (cur.rowcount or 0) > 0
            if revived:
                # Brief F round 6: a revived row is re-checked as an ordinary user. A Portal curator/admin role is
                # recorded at a person's press (`portal_role`) and honoured only for the row that press queued.
                row = conn.execute("SELECT payload_json FROM egeria_outbox WHERE id=?", (row_id,)).fetchone()
                try:
                    payload = json.loads((row["payload_json"] if row else "") or "{}")
                except (TypeError, ValueError):
                    payload = None
                if isinstance(payload, dict) and "portal_role" in payload:
                    payload.pop("portal_role")
                    conn.execute("UPDATE egeria_outbox SET payload_json=? WHERE id=?", (json.dumps(payload), row_id))
        return revived

    def make_outbox_row_due(self, row_id: int) -> bool:
        """Make one pending or backing-off row due now, attempts and words untouched. For a person's explicit
        retry of their OWN row (a private investigation's owner pressing Relink: `OutboxAwaitsOwner` parked it for
        an hour so the background drain would not keep re-taking it). Never a running, done, dead, cancelled or
        superseded row. Returns whether it changed the row. No schema change."""
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE egeria_outbox SET next_attempt_at=? WHERE id=? AND status IN ('pending', 'failed')",
                (datetime.utcnow().isoformat(), int(row_id)),
            )
        return (cur.rowcount or 0) > 0

    def outbox_counts(self) -> dict[str, int]:
        """Row count per status — what a health endpoint or the drain's own
        log line reports. 'superseded' is its own key, never folded into done or dead."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS n FROM egeria_outbox GROUP BY status"
            ).fetchall()
        return {r["status"]: int(r["n"]) for r in rows}

    def preview_outbox_cancel(
        self, run_id: str = "", entity_slug: str = "", element_kind: str = "",
        created_before: str = "",
    ) -> dict:
        """What cancel_outbox_batch would affect, WITHOUT changing anything.

        Exists because the first hand-written DELETE that cancelled a bad
        batch on 2026-09-01 matched 39,603 of 48,113 rows — two buggy survey
        runs were queued, not one. Printing the count first is the only
        reason 8,510 bogus annotations were not left to publish on the next
        restart. So the count is not an optional courtesy here; it is the
        step that makes the operation safe, and it gets its own method so it
        cannot be skipped by forgetting to run a query by hand.

        Returns matched/total_cancellable/surviving plus a per-run
        breakdown — because "matched" alone cannot tell you whether the
        selection is the whole of the problem or part of it.
        """
        where, args = self._outbox_cancel_where(
            run_id, entity_slug, element_kind, created_before)
        with self._conn() as conn:
            matched = conn.execute(
                f"SELECT COUNT(*) AS n FROM egeria_outbox WHERE {where}",  # noqa: S608
                args,
            ).fetchone()["n"]
            total = conn.execute(
                "SELECT COUNT(*) AS n FROM egeria_outbox "
                "WHERE status IN ('pending', 'failed')"
            ).fetchone()["n"]
            by_run = conn.execute(
                f"SELECT run_id, COUNT(*) AS n FROM egeria_outbox WHERE {where} "  # noqa: S608
                "GROUP BY run_id ORDER BY n DESC",
                args,
            ).fetchall()
        return {
            "matched": matched,
            "total_cancellable": total,
            "surviving": total - matched,
            "by_run": {r["run_id"]: r["n"] for r in by_run},
        }

    def cancel_outbox_batch(
        self, run_id: str = "", entity_slug: str = "", element_kind: str = "",
        created_before: str = "", reason: str = "",
    ) -> int:
        """Cancel queued outbox work. Returns rows cancelled.

        Queued work that turns out to be wrong is the normal consequence of
        finding a bug in something that already ran, and until now there was
        no supported way to stop it: purge_outbox_completed() handles 'done'
        rows only, deliberately, so cancelling meant a hand-written DELETE
        against live data.

        Rows are marked **cancelled, not deleted** — the record of the
        mistake is worth more than the disk it occupies, and a deleted row
        cannot answer "why did 48,000 annotations never reach Egeria".
        claim_due_outbox_elements() selects status IN ('pending','failed'),
        so a cancelled row is inert without any change there.

        At least one filter is required. A call with no arguments would
        cancel every queued row in the system, which is never what anyone
        means; it raises instead.
        """
        if not any((run_id, entity_slug, element_kind, created_before)):
            raise ValueError(
                "cancel_outbox_batch needs at least one filter — an unfiltered "
                "call would cancel every queued row. Pass run_id, entity_slug, "
                "element_kind or created_before."
            )
        where, args = self._outbox_cancel_where(
            run_id, entity_slug, element_kind, created_before)
        note = f"cancelled: {reason}" if reason else "cancelled"
        now = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            cur = conn.execute(
                f"UPDATE egeria_outbox SET status = 'cancelled', "  # noqa: S608
                f"last_error = ?, completed_at = ? WHERE {where}",
                [note, now, *args],
            )
        return cur.rowcount or 0

    @staticmethod
    def _outbox_cancel_where(
        run_id: str, entity_slug: str, element_kind: str, created_before: str,
    ) -> tuple[str, list]:
        """Shared predicate, so preview and cancel can never disagree.

        Only 'pending' and 'failed' are cancellable: 'done' rows already
        reached Egeria and cancelling one would misrepresent what happened,
        and 'dead' rows are the ones a human is meant to look at.
        """
        where = ["status IN ('pending', 'failed')"]
        args: list = []
        if run_id:
            where.append("run_id = ?")
            args.append(run_id)
        if entity_slug:
            where.append("entity_slug = ?")
            args.append(entity_slug)
        if element_kind:
            where.append("element_kind = ?")
            args.append(element_kind)
        if created_before:
            where.append("created_at < ?")
            args.append(created_before)
        return " AND ".join(where), args

    def purge_outbox_completed(self, older_than_days: int = 14) -> int:
        """Drop 'done' rows past the retention window. Returns rows removed.

        'superseded' rows are deliberately KEPT (decided 2026-10-07): they are the record of why a write
        never happened and what carries its intent, they are rare (hand-retired), and purging them would
        erase the only trace that the intent was handled elsewhere. Only 'done' — 'dead' rows are the ones a human still has to look at,
        and failed/pending rows are live work. Retention exists from day one
        because one proposal publish on egeria_git is ~2,100 rows at the
        largest run observed, not because today's 831-row total needs it.

        A run's `publish_read_back` row (its proof) has the same retention as the run's other rows: once past the
        window the run carries no publish word (no proof, no word), and `queue_missing_read_backs` does not
        re-queue a run whose rows are gone.
        """
        cutoff = (datetime.utcnow() - timedelta(days=older_than_days)).isoformat()
        with self._conn() as conn:
            cur = conn.execute(
                "DELETE FROM egeria_outbox WHERE status='done' AND completed_at <> '' "
                "AND completed_at < ?", (cutoff,),
            )
        return cur.rowcount or 0

    def clear_egeria_registration(self, slug: str) -> dict:
        """Clear the cached Egeria GUID and all published survey records for a project.

        Returns {"asset_guid_cleared", "surveys_deleted", "published_types_deleted"}
        so callers can report what was removed. Safe to call when the project is
        not registered.

        project_published_annotation_types goes too. Those rows are local claims
        that Egeria holds annotations of a given type, and they are what the
        Analyses cards' "Published"/"Repo published" badge is derived from. If
        the asset they were published against no longer resolves, the claim is
        false, and leaving it would put a Published badge on a repo whose
        catalog entry is gone — the same "published to a catalog that no longer
        holds it" this sweep exists to end, one table further along.
        """
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            row = conn.execute(
                "SELECT egeria_asset_guid FROM projects WHERE slug = ?", (slug,)
            ).fetchone()
            had_guid = bool(row and row["egeria_asset_guid"])
            conn.execute(
                "UPDATE projects SET egeria_asset_guid = NULL WHERE slug = ?", (slug,)
            )
            deleted = conn.execute(
                "DELETE FROM project_egeria_surveys WHERE project_slug = ?", (slug,)
            ).rowcount
            published = conn.execute(
                "DELETE FROM project_published_annotation_types WHERE project_slug = ?",
                (slug,),
            ).rowcount
        return {
            "asset_guid_cleared": had_guid, "surveys_deleted": deleted,
            "published_types_deleted": published,
        }

    def record_egeria_survey(
        self,
        slug: str,
        surveyed_at: str,
        report_guid: str,
        annotation_count: int | None = None,
    ) -> None:
        """Record a published Egeria SurveyReport GUID for a project survey run."""
        slug = self._normalize_slug(slug)
        published_at = datetime.utcnow().isoformat()
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO project_egeria_surveys
                   (project_slug, surveyed_at, egeria_report_guid, published_at, annotation_count)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(project_slug, surveyed_at)
                   DO UPDATE SET egeria_report_guid = excluded.egeria_report_guid,
                                 published_at = excluded.published_at,
                                 annotation_count = excluded.annotation_count""",
                (slug, surveyed_at, report_guid, published_at, annotation_count),
            )

    def get_egeria_surveys(self, slug: str) -> list[dict]:
        """Return all published Egeria survey records for a project, newest first."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            rows = conn.execute(
                """SELECT project_slug, surveyed_at, egeria_report_guid, published_at, annotation_count
                   FROM project_egeria_surveys
                   WHERE project_slug = ?
                   ORDER BY surveyed_at DESC""",
                (slug,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_latest_egeria_survey(self, slug: str) -> dict | None:
        """Return the most recent published Egeria survey record, or None."""
        surveys = self.get_egeria_surveys(slug)
        return surveys[0] if surveys else None

    def get_latest_egeria_surveys_all_projects(self) -> dict[str, dict]:
        """{project_slug: latest survey row}, one query for every project —
        what a resolve-against-Egeria pass needs to check without a
        per-project round trip. Mirrors `_scan_assets`' own bulk-query shape
        in egeria_resync.py. Only rows carrying a real `egeria_report_guid`
        are returned; a survey published with none is not a publish claim
        this check has anything to resolve."""
        with self._conn() as conn:
            rows = conn.execute(
                """SELECT s.project_slug, s.surveyed_at, s.egeria_report_guid,
                          s.published_at, s.annotation_count
                   FROM project_egeria_surveys s
                   JOIN (SELECT project_slug, MAX(surveyed_at) AS ts
                         FROM project_egeria_surveys GROUP BY project_slug) latest
                     ON s.project_slug = latest.project_slug AND s.surveyed_at = latest.ts
                   WHERE coalesce(s.egeria_report_guid, '') <> ''"""
            ).fetchall()
        return {r["project_slug"]: dict(r) for r in rows}

    def record_published_annotation_types(
        self, slug: str, annotation_types: set[str], report_guid: str = "",
        published_at: str | None = None,
    ) -> None:
        """One row per distinct annotation_type actually published in this
        publish — called from EgeriaPublisher.publish() right after it
        creates the real Egeria Annotation elements, so the Survey Results
        dashboards can show a genuine per-card 'last published' badge
        (get_last_published_annotation_types()) without re-deriving it from
        a live Egeria read later. Best-effort by design: the caller wraps
        this in its own try/except — a bookkeeping failure here must never
        fail or roll back the real publish that already succeeded.

        published_at: defaults to now (the live-publish call site's use
        case). scripts/backfill_published_annotation_types.py passes the
        real historical published_at instead, when backfilling from an
        already-existing project_egeria_surveys row — the whole point of a
        backfill is to record what already happened, not to claim it just
        happened now."""
        if not annotation_types:
            return
        slug = self._normalize_slug(slug)
        if published_at is None:
            published_at = datetime.utcnow().isoformat()
        with self._conn() as conn:
            conn.executemany(
                """INSERT INTO project_published_annotation_types
                   (project_slug, annotation_type, published_at, egeria_report_guid)
                   VALUES (?, ?, ?, ?)""",
                [(slug, at, published_at, report_guid) for at in annotation_types],
            )

    def record_published_analyses(
        self, slug: str, analysis_ids, report_guid: str = "",
        published_at: str | None = None,
    ) -> None:
        """One row per analysis actually covered by this publish.

        Best-effort like its annotation-type sibling: the caller wraps it, and
        a bookkeeping failure must never roll back a publish that succeeded.
        """
        analysis_ids = sorted(set(analysis_ids or []))
        if not analysis_ids:
            return
        slug = self._normalize_slug(slug)
        if published_at is None:
            published_at = datetime.utcnow().isoformat()
        with self._conn() as conn:
            conn.executemany(
                """INSERT INTO project_published_analyses
                   (project_slug, analysis_id, published_at, egeria_report_guid)
                   VALUES (?, ?, ?, ?)""",
                [(slug, aid, published_at, report_guid) for aid in analysis_ids],
            )

    def get_last_published_analyses(self, slug: str) -> dict[str, str]:
        """{analysis_id: latest published_at} — a direct answer, no inference."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            rows = conn.execute(
                """SELECT analysis_id, MAX(published_at) AS published_at
                   FROM project_published_analyses
                   WHERE project_slug = ? GROUP BY analysis_id""",
                (slug,),
            ).fetchall()
        return {r["analysis_id"]: r["published_at"] for r in rows}

    def get_last_published_annotation_types(self, slug: str) -> dict[str, str]:
        """{annotation_type: latest published_at} for this project — the
        Survey Results route joins this against each dashboard's own
        analysis_ids' known annotation_types (analysis_catalog.yaml) to
        derive a real per-dashboard last-published timestamp.

        This is HISTORY: a row says a publish happened, not that Egeria holds it now. After an Egeria reset
        a badge made from these rows alone would say Published for elements that no longer exist, so every
        reader passes the timestamp through catalogue_commit.publish_fields() (the `egeria_reset` marker)."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            rows = conn.execute(
                """SELECT annotation_type, MAX(published_at) AS published_at
                   FROM project_published_annotation_types
                   WHERE project_slug = ?
                   GROUP BY annotation_type""",
                (slug,),
            ).fetchall()
        return {r["annotation_type"]: r["published_at"] for r in rows}

    def has_published_annotation_types_for_report(self, slug: str, report_guid: str) -> bool:
        """True if this exact SurveyReport GUID already has rows —
        scripts/backfill_published_annotation_types.py's idempotency check,
        so a rerun skips reports it already backfilled instead of inserting
        duplicate rows (which would just re-confirm the same timestamp,
        harmless but wasteful and noisy in query results)."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            row = conn.execute(
                """SELECT 1 FROM project_published_annotation_types
                   WHERE project_slug = ? AND egeria_report_guid = ? LIMIT 1""",
                (slug, report_guid),
            ).fetchone()
        return row is not None

    def get_published_annotation_types_for_report(self, slug: str, report_guid: str) -> set[str]:
        """The annotation types actually published under ONE SurveyReport.

        This is the run-keyed half of declared-vs-received. A run's activity
        row carries `egeria_report_guid`, and record_published_annotation_types()
        stamps every row with the report it went into, so what a run produced
        can be read back exactly — by report, not by timestamp. Measured
        2026-09-11: all 152 rows carry a report GUID, across 104 reports.

        Empty set for an unpublished run, which the caller must treat as
        "cannot be listed from here" rather than "nothing was produced": the
        two are different claims and only publishing makes the first one
        answerable."""
        slug = self._normalize_slug(slug)
        if not report_guid:
            return set()
        with self._conn() as conn:
            rows = conn.execute(
                """SELECT DISTINCT annotation_type FROM project_published_annotation_types
                   WHERE project_slug = ? AND egeria_report_guid = ?""",
                (slug, report_guid),
            ).fetchall()
        return {r["annotation_type"] if isinstance(r, dict) else r[0] for r in rows}

    def count_projects_published_annotation_type(self, annotation_type: str) -> int:
        """How many distinct projects have a local record of publishing this
        annotation type at least once — the blast-radius number Admin's
        Annotation Types registry shows before a rename/delete
        (SPEC-ADMIN-THE-FOUR-GAPS.md §4/§0).

        **This is a lower bound, not the true annotation count.** RE keeps no
        durable local table of individual annotation instances by type — the
        actual AnnotationType value only ever lives inside `egeria_outbox`'s
        `payload_json` (purged once a write completes) or in Egeria itself.
        `project_published_annotation_types` is the cheapest thing that is
        both indexed and real: one row per (project, type) per publish. It
        answers "how many projects have published this type at least once",
        which undercounts if the same project holds several annotations of
        the type, or if a project's real annotations were never bookkept
        here (a publish that predates this table, or a best-effort insert
        that silently failed — record_published_annotation_types() wraps its
        own insert in the caller's try/except by design). Callers must
        present this as a lower bound / "at least N", never as an exact
        count — and a result of 0 must not be presented as "unused", since
        it means "no local publish record", not "no annotations exist"."""
        with self._conn() as conn:
            row = conn.execute(
                """SELECT COUNT(DISTINCT project_slug) AS n
                   FROM project_published_annotation_types
                   WHERE annotation_type = ?""",
                (annotation_type,),
            ).fetchone()
        return int(row["n"] if row else 0)

    def get_latest_project_stats(self, slug: str) -> dict | None:
        """Return the most recent project_stats row as a dict, or None."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM project_stats WHERE project_slug = ? ORDER BY id DESC LIMIT 1",
                (slug,),
            ).fetchone()
        return dict(row) if row else None

    # ── dependency graph ──────────────────────────────────────────────────────

    def upsert_dependencies(self, slug: str, deps: list[dict]) -> None:
        """Append a new ingest/refresh's dependency list. Historical runs are
        kept for trending (mirrors upsert_file_type_counts's pattern) —
        this used to DELETE the prior row set before inserting, destroying
        any ability to see dependency count over time. indexed_at is the
        shared run-timestamp within one call (same value for every row),
        matching query_file_type_counts's surveyed_at-batch convention."""
        if not deps:
            return
        slug = self._normalize_slug(slug)
        indexed_at = datetime.utcnow().isoformat()
        with self._conn() as conn:
            conn.executemany(
                "INSERT INTO project_dependencies "
                "(project_slug, dep_name, dep_version, dep_version_source, dep_type, "
                "ecosystem, source_file, indexed_at) "
                "VALUES (:project_slug, :dep_name, :dep_version, :dep_version_source, :dep_type, "
                ":ecosystem, :source_file, :indexed_at)",
                # .get(..., "") because not every caller (older tests, hand-built
                # dicts) sets dep_version_source — absence means "provenance not
                # stated", the same '' a row with no version at all gets, never
                # a guess at what it would have been.
                [{**d, "dep_version_source": d.get("dep_version_source", ""),
                  "project_slug": slug, "indexed_at": indexed_at} for d in deps],
            )

    def query_dependencies(
        self,
        slug: str,
        dep_type: str | None = None,
        ecosystem: str | None = None,
    ) -> list[dict]:
        """Return the most recent ingest/refresh's dependency rows only —
        upsert_dependencies() now appends rather than replacing, so without
        this MAX(indexed_at) filter every historical run's rows would show
        up together (matches query_file_type_counts's latest-batch pattern)."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            latest_ts = conn.execute(
                "SELECT MAX(indexed_at) FROM project_dependencies WHERE project_slug = ?",
                (slug,),
            ).fetchone()[0]
            if not latest_ts:
                return []
            filters = ["project_slug = ?", "indexed_at = ?"]
            params: list = [slug, latest_ts]
            if dep_type and dep_type != "all":
                filters.append("dep_type = ?")
                params.append(dep_type)
            if ecosystem:
                filters.append("ecosystem = ?")
                params.append(ecosystem)
            where = " AND ".join(filters)
            rows = conn.execute(
                f"SELECT dep_name, dep_version, dep_version_source, dep_type, ecosystem, source_file "  # noqa: S608
                f"FROM project_dependencies WHERE {where} ORDER BY ecosystem, dep_type, dep_name",
                params,
            ).fetchall()
        # Rows stored before the parser dropped requirements-file inline comments still carry them in dep_version;
        # every reader gets the version alone.
        from resource_explorer.ingestion.dependency_parser import strip_inline_comment

        out = [dict(r) for r in rows]
        for d in out:
            d["dep_version"] = strip_inline_comment(d.get("dep_version") or "")
        return out

    def query_dependencies_history(self, slug: str) -> list[dict]:
        """Return one row per ingest/refresh run with total dependency count
        and timestamp, for trending — mirrors query_file_type_history()."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT indexed_at AS surveyed_at, COUNT(*) as total_dependencies "
                "FROM project_dependencies WHERE project_slug = ? "
                "GROUP BY indexed_at ORDER BY indexed_at ASC",
                (slug,),
            ).fetchall()
        return [dict(r) for r in rows]

    def query_shared_dependencies(self, slugs: list[str], dep_name: str | None = None) -> list[dict]:
        """Find dependencies shared across the given list of projects."""
        norms = [self._normalize_slug(s) for s in slugs]
        with self._conn() as conn:
            placeholders = ",".join("?" * len(norms))
            # HAVING references COUNT(*) directly, not the project_count
            # alias — SQLite allows referencing a SELECT-list alias in
            # HAVING, Postgres does not (HAVING is evaluated before aliases
            # are available in standard SQL semantics).
            rows = conn.execute(
                f"SELECT dep_name, ecosystem, GROUP_CONCAT(project_slug) as projects, COUNT(*) as project_count "  # noqa: S608
                f"FROM project_dependencies WHERE project_slug IN ({placeholders}) "
                f"GROUP BY dep_name, ecosystem HAVING COUNT(*) >= 2 ORDER BY project_count DESC, dep_name",
                norms,
            ).fetchall()
        return [dict(r) for r in rows]

    # ── conversation history ──────────────────────────────────────────────────

    def append_turn(
        self,
        session_id: str,
        role: str,
        content: str,
        resource_slug: str | None = None,
        *,
        user_id: str | None = None,
        compile_id: str | None = None,
    ) -> int | None:
        """Append a single turn (user or assistant) to the conversation log. Returns the new row's id (the stable
        identity of this turn, which a journal entry is derived from), or None if it cannot be read back.

        Stamped with the caller (plan §4). The plan's isolation matrix is
        explicit that conversation history is read only by its owner while RAG
        retrieval stays shared: the corpus is shared by design, a person's own
        questions are not.
        """
        user_id = current_user_id() if user_id is None else user_id
        with self._conn() as conn:
            next_idx = (
                conn.execute(
                    "SELECT COALESCE(MAX(turn_idx), -1) + 1 FROM conversation_history WHERE session_id = ?",
                    (session_id,),
                ).fetchone()[0]
            )
            conn.execute(
                "INSERT INTO conversation_history (session_id, turn_idx, role, content, "
                "project_slug, user_id, created_at, compile_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (session_id, next_idx, role, content, resource_slug or "", user_id,
                 datetime.utcnow().isoformat(), compile_id),
            )
            row = conn.execute(
                "SELECT id FROM conversation_history WHERE session_id = ? AND turn_idx = ?", (session_id, next_idx)
            ).fetchone()
        return int(row[0]) if row else None

    # ── Context compiles ─────────────────────────────────────────────────

    def record_compile(
        self,
        compile_id: str,
        resource_slug: str,
        question: str,
        manifest: dict,
        derivation: list,
        *,
        session_id: str | None = None,
        user_id: str | None = None,
    ) -> dict:
        """Persist one compile, or count a repeat of it.

        Same inputs → same compile_id → the existing row's `hits` goes up and
        `last_seen_at` moves; a new compile_id inserts. The first writer's
        user/session/timestamp stay on the row: the row describes the compile,
        and a repeat by someone else is evidence of replay, not a new compile.

        One thing a repeat may change: the age of the evidence. The id hashes text only, so a re-surveyed but
        unchanged result compiles to the same id with newer dates. Those are written into the stored manifest, and
        the change is kept in its `as_of_seen` history (compile_as_of.refreshed; BRIEF-CONTEXT-SECTION-AS-OF.md
        §3h), so the stored dates are never frozen at the first compile's. On Postgres the row is locked for the
        read-modify-write, so concurrent repeats cannot drop a history entry. On SQLite (tests, single-user
        fallback) two repeats racing could drop one; the packed dates stay right either way.
        Returns {"compile_id", "created": bool}.
        """
        import json as _json

        from resource_explorer.compile_as_of import refreshed
        user_id = current_user_id() if user_id is None else user_id
        now = datetime.utcnow().isoformat()
        with self._conn() as conn:
            row = conn.execute(
                "SELECT compile_id, manifest FROM context_compiles WHERE compile_id = ?"
                + (" FOR UPDATE" if conn.is_postgres else ""), (compile_id,)
            ).fetchone()
            if row is not None:
                try:
                    stored = _json.loads(row["manifest"] or "{}")
                    # The history's own times carry a zone, unlike this table's columns, so they can be compared
                    # with an answer's time.
                    updated = refreshed(stored, manifest, datetime.now(timezone.utc).isoformat())
                except (TypeError, ValueError):
                    updated = None
                if updated is not None:
                    conn.execute(
                        "UPDATE context_compiles SET hits = hits + 1, last_seen_at = ?, manifest = ? "
                        "WHERE compile_id = ?",
                        (now, _json.dumps(updated, sort_keys=True, default=str), compile_id),
                    )
                else:
                    conn.execute(
                        "UPDATE context_compiles SET hits = hits + 1, last_seen_at = ? "
                        "WHERE compile_id = ?",
                        (now, compile_id),
                    )
                return {"compile_id": compile_id, "created": False}
            conn.execute(
                "INSERT INTO context_compiles (compile_id, project_slug, question, spec_id, "
                "budget, used, manifest, derivation, user_id, session_id, hits, created_at, "
                "last_seen_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)",
                (compile_id, resource_slug, question, str(manifest.get("spec_id", "")),
                 int(manifest.get("budget", 0) or 0), int(manifest.get("used", 0) or 0),
                 _json.dumps(manifest, sort_keys=True, default=str),
                 _json.dumps(derivation, sort_keys=True, default=str),
                 user_id, session_id or "", now, now),
            )
        return {"compile_id": compile_id, "created": True}

    def get_compile(self, compile_id: str) -> dict | None:
        """One persisted compile, manifest and derivation decoded, or None."""
        import json as _json
        with self._conn() as conn:
            row = conn.execute(
                "SELECT compile_id, project_slug, question, spec_id, budget, used, manifest, "
                "derivation, user_id, session_id, hits, created_at, last_seen_at "
                "FROM context_compiles WHERE compile_id = ?", (compile_id,)
            ).fetchone()
        if row is None:
            return None
        d = dict(row)
        d["manifest"] = _json.loads(d["manifest"])
        d["derivation"] = _json.loads(d["derivation"])
        return d

    @staticmethod
    def _owner_scope(user_id: str) -> tuple[str, tuple]:
        """The conversation_history owner filter for a journal read. A signed-in caller sees only their OWN rows: the
        shared bucket ('') is anonymous and pre-ownership history, and a journal entry is authored, so a signed-in
        caller's "this" must never resolve to a row nobody owned. An anonymous caller reads the shared bucket."""
        if user_id:
            return "user_id = ?", (user_id,)
        return "user_id = ?", (SHARED_USER_ID,)

    def load_exchanges(
        self, session_id: str, limit: int = 20, *, user_id: str | None = None,
    ) -> list[dict]:
        """The most recent question/answer pairs of a session, NEWEST FIRST, each {exchange_id, question, answer,
        compile_id, resource_slug}; `exchange_id` is the assistant row's id. Scoped to the caller alone (see
        `_owner_scope`). A user row not followed by an assistant row (a turn still being answered) is not an
        exchange yet and is left out."""
        user_id = current_user_id() if user_id is None else user_id
        where, args = self._owner_scope(user_id)
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, role, content, project_slug, compile_id FROM conversation_history "
                f"WHERE session_id = ? AND {where} ORDER BY turn_idx DESC LIMIT ?",
                (session_id, *args, limit * 2),
            ).fetchall()
        rows = [dict(r) for r in rows]
        out: list[dict] = []
        for i, r in enumerate(rows):
            if r["role"] != "assistant" or i + 1 >= len(rows) or rows[i + 1]["role"] != "user":
                continue
            q = rows[i + 1]
            out.append({"exchange_id": r["id"], "question": q["content"], "answer": r["content"],
                        "compile_id": r.get("compile_id") or q.get("compile_id"),
                        "resource_slug": r.get("project_slug") or q.get("project_slug")})
        return out[:limit]

    def load_turns(
        self, session_id: str, limit: int = 40, *, user_id: str | None = None,
    ) -> list[dict]:
        """Up to `limit` most-recent turns for a session, in chronological order.

        Scoped to the caller plus the `''` bucket. `''` covers every turn
        written before this column existed *and* an unauthenticated CLI
        session; excluding it would make a person's own history disappear the
        first time they signed in, which reads as data loss rather than as
        privacy.

        Note the ordering is over `turn_idx`, so a session mixing owners still
        replays in order. It should not mix owners — `session_id` is minted per
        person — but the scoping filter must not be what depends on that.
        """
        user_id = current_user_id() if user_id is None else user_id
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT role, content, project_slug FROM conversation_history "
                "WHERE session_id = ? AND user_id IN (?, ?) ORDER BY turn_idx DESC LIMIT ?",
                (session_id, user_id, SHARED_USER_ID, limit),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    def list_sessions(self, *, user_id: str | None = None) -> list[dict]:
        """Summary of this caller's stored sessions (id, turn count, last activity)."""
        user_id = current_user_id() if user_id is None else user_id
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT session_id, COUNT(*) as turns, MAX(created_at) as last_at "
                "FROM conversation_history WHERE user_id IN (?, ?) "
                "GROUP BY session_id ORDER BY last_at DESC",
                (user_id, SHARED_USER_ID),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_by_github_url(self, url: str) -> "Project | None":
        """Look up a project by GitHub URL, normalizing away .git suffix and case."""
        normalized = url.lower().rstrip("/").removesuffix(".git")
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM projects").fetchall()
        for row in rows:
            stored = row["github_url"].lower().rstrip("/").removesuffix(".git")
            if stored == normalized:
                return self._row_to_project(row)
        return None

    @staticmethod
    def _normalize_github_url(url: str) -> str:
        """Same normalization get_by_github_url() already uses — shared here
        so a disposition set against '.../repo.git' is found when later
        queried as '.../repo' (and vice versa)."""
        return url.lower().rstrip("/").removesuffix(".git")

    def resolve_repo_entity_slug(self, github_url: str) -> str:
        """The entity_slug a repo's disposition is keyed on, for a given
        github_url — the project's real slug if it has been imported
        (which can legitimately differ from a url-derived guess: a manual
        slug override, or a collision-avoidance rename), else the same
        url-derived slug `org_importer.py`'s `_url_to_slug` already uses for
        a not-yet-imported candidate elsewhere (`resource_working_set`/
        `activity_log`). Exposed as its own method (not folded into
        `set_disposition`) so `add()` can call it too, to reconcile a
        candidate's disposition row onto the real slug at import time when
        the two differ.

        Normalizes the URL before deriving the fallback slug —
        `_url_to_slug` (unlike this class's own `_normalize_github_url`)
        does not strip a `.git` suffix, so '.../bar.git' and '.../bar'
        would otherwise resolve to different slugs ('bar_git' vs 'bar') for
        what is the same repo."""
        from resource_explorer.github.org_importer import _url_to_slug

        project = self.get_by_github_url(github_url)
        return project.slug if project else _url_to_slug(self._normalize_github_url(github_url))

    def set_disposition(
        self, github_url: str, disposition: str,
        reason: str = "", decided_by: str = "", resource_slug: str = "",
    ) -> None:
        """Upsert the current triage disposition for a repo — repo-specific
        convenience over `set_disposition_for_entity` (entity_type='repo',
        entity_slug=`resolve_repo_entity_slug(github_url)`). Applies whether
        or not the repo has been imported yet — project_slug is best-effort
        context, not required. Kept github_url-in, github_url-out rather
        than folded away once the underlying table generalized
        (Backlog.md, "Disposition is NOT fixed here", 2026-09-22): a repo's
        stable identity really is its github_url (import can rename its
        slug, `rename_project_slug` can rename it again later), so every
        one of this method's ~20 existing callers already has the right
        identifier in hand and gains nothing from computing a slug
        themselves that this method computes once, correctly, either way."""
        key = self._normalize_github_url(github_url)
        entity_slug = self.resolve_repo_entity_slug(github_url)
        self.set_disposition_for_entity(
            "repo", entity_slug, disposition,
            reason=reason, decided_by=decided_by,
            github_url=key, project_slug=resource_slug,
        )

    def get_disposition(self, github_url: str) -> dict | None:
        """The current disposition for a repo, or None if nobody has ever
        decided on it (callers should treat that the same as "undecided")."""
        return self.get_disposition_for_entity("repo", self.resolve_repo_entity_slug(github_url))

    def get_disposition_history(self, github_url: str) -> list[dict]:
        """Every disposition ever set for this repo, oldest first — backs
        the Disposition sub-tab's timeline view. `depth_offer` comes back
        parsed (a dict) or None — never the raw JSON string."""
        return self.get_disposition_history_for_entity("repo", self.resolve_repo_entity_slug(github_url))

    def set_disposition_for_entity(
        self, entity_type: str, entity_slug: str, disposition: str,
        reason: str = "", decided_by: str = "", github_url: str = "", project_slug: str = "",
    ) -> None:
        """Upsert the current triage disposition for any entity — one row
        per (entity_type, entity_slug), overwriting any prior decision
        (unlike the append-only findings/metrics tables, there's only ever
        one *current* disposition) — and append a row to
        repo_disposition_history so the Disposition sub-tab can show a real
        timeline, not just the latest value ("Discover repos to scout"
        plan, D10; Scouting workflow redesign plan, D3/D6). This is the
        generalized primitive (Backlog.md, "Disposition is NOT fixed
        here", 2026-09-22) — `database`/`filesystem` callers use this
        directly; repo callers go through `set_disposition`, which resolves
        `entity_slug` and always passes `entity_type='repo'`."""
        decided_at = datetime.utcnow().isoformat()
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO repo_dispositions
                       (entity_type, entity_slug, github_url, disposition, reason, decided_by, decided_at, project_slug)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(entity_type, entity_slug) DO UPDATE SET
                       github_url = excluded.github_url,
                       disposition = excluded.disposition,
                       reason = excluded.reason,
                       decided_by = excluded.decided_by,
                       decided_at = excluded.decided_at,
                       project_slug = excluded.project_slug""",
                (entity_type, entity_slug, github_url, disposition, reason, decided_by, decided_at, project_slug),
            )
            conn.execute(
                """INSERT INTO repo_disposition_history
                       (entity_type, entity_slug, github_url, disposition, reason, decided_by, decided_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (entity_type, entity_slug, github_url, disposition, reason, decided_by, decided_at),
            )

    def get_disposition_for_entity(self, entity_type: str, entity_slug: str) -> dict | None:
        """The current disposition for any entity, or None if nobody has
        ever decided on it (callers should treat that the same as
        "undecided")."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM repo_dispositions WHERE entity_type = ? AND entity_slug = ?",
                (entity_type, entity_slug),
            ).fetchone()
        return dict(row) if row else None

    def get_dispositions_for_entities(
        self, entity_type: str, entity_slugs: list[str],
    ) -> dict[str, dict]:
        """Every current disposition for `entity_slugs`, in ONE query,
        keyed by entity_slug — the batch form of `get_disposition_for_entity`
        for a caller building many summaries at once. Added 2026-09-29
        round 2 (PER-REQUEST-SERVER-LATENCY-ROUND-2-IMPLEMENTED.md) for `list_projects`, which used
        to call
        `get_disposition(p.github_url)` — itself `resolve_repo_entity_slug`
        → `get_by_github_url`, a **full `SELECT * FROM projects` table
        scan searched in Python**, per project. Profiled directly: 0.93s
        of a 1.42s `list_projects` call, dominant over
        `is_working_set_hidden`'s own per-project round trips. For an
        already-imported project (this method's only real caller today),
        `entity_slug` IS `p.slug` — dispositions are reconciled onto the
        real slug at import time (see `resolve_repo_entity_slug`'s
        docstring) — so this needs no per-project slug resolution at all,
        unlike the singular `get_disposition(github_url)` form this
        replaces for that call site specifically (that form still exists,
        unchanged, for callers with only a github_url in hand).

        A slug with no row (nobody has ever decided) is simply absent from
        the returned dict — same "undecided" contract as the singular
        form's `None`.
        """
        if not entity_slugs:
            return {}
        slugs = list(dict.fromkeys(entity_slugs))  # de-dup, preserve order
        placeholders = ",".join(["?"] * len(slugs))
        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM repo_dispositions WHERE entity_type = ? "
                f"AND entity_slug IN ({placeholders})",
                tuple([entity_type, *slugs]),
            ).fetchall()
        return {r["entity_slug"]: dict(r) for r in rows}

    def get_disposition_history_for_entity(self, entity_type: str, entity_slug: str) -> list[dict]:
        """Every disposition ever set for this entity, oldest first — backs
        the Disposition sub-tab's timeline view. `depth_offer` comes back
        parsed (a dict) or None — never the raw JSON string."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT disposition, reason, decided_by, decided_at, depth_offer "
                "FROM repo_disposition_history WHERE entity_type = ? AND entity_slug = ? "
                "ORDER BY decided_at ASC",
                (entity_type, entity_slug),
            ).fetchall()
        result = []
        for r in rows:
            d = dict(r)
            raw = d.get("depth_offer")
            d["depth_offer"] = json.loads(raw) if raw else None
            result.append(d)
        return result

    def record_depth_offer(
        self, github_url: str, outcome: str, analysis_ids: list[str],
        run_ids: list[str], decided_by: str,
    ) -> dict:
        """Record the outcome of a DepthOffer pane on the LATEST
        repo_disposition_history row for this url (designer, 2026-09-13).

        Once per verdict: refuses (raises `ValueError`) a second write once
        the latest row already carries a `depth_offer` — the pane only
        offers when it reads null, but that is a UI courtesy, not the
        enforcement; this is. Raises `LookupError` when there is no
        disposition history row at all for this url (nothing to attach the
        offer to — a verdict has to exist first). Both are ValueError's
        cousins by convention (see `set_disposition`'s callers), kept as two
        distinct exception TYPES rather than two message strings so a route
        can map them to 404 vs 409 without parsing text.

        `decided_by` is the caller's job to resolve (the signed-in user via
        `run_queue.requested_by()`) — this method just stores whatever it is
        given, the same trust boundary `enqueue_run`'s own `requested_by`
        param already has."""
        from datetime import UTC, datetime

        from resource_explorer.workflows.depth_offer import DEPTH_OFFER_OUTCOMES

        if outcome not in DEPTH_OFFER_OUTCOMES:
            raise ValueError(
                f"outcome must be one of {sorted(DEPTH_OFFER_OUTCOMES)}, got {outcome!r}"
            )
        key = self._normalize_github_url(github_url)
        payload = {
            "offered_at": datetime.now(UTC).isoformat(),
            "outcome": outcome,
            "analysis_ids": list(analysis_ids or []),
            "run_ids": list(run_ids or []),
            "decided_by": decided_by,
        }
        with self._conn() as conn:
            row = conn.execute(
                "SELECT id, depth_offer FROM repo_disposition_history "
                "WHERE github_url = ? ORDER BY id DESC LIMIT 1",
                (key,),
            ).fetchone()
            if row is None:
                raise LookupError(f"no disposition history for {github_url!r}")
            if row["depth_offer"]:
                raise ValueError(f"depth offer already recorded for {github_url!r}")
            conn.execute(
                "UPDATE repo_disposition_history SET depth_offer = ? WHERE id = ?",
                (json.dumps(payload), row["id"]),
            )
        return payload

    # ── sub-resources — the local "Catalog" stage of the repo scope-
    # narrowing funnel (docs/repo-scope-narrowing-funnel.md, D2/D4) ────────────

    def catalog_sub_resource(
        self, resource_type: str, resource_slug: str, locator: str, kind: str,
        source_finding: str = "", detail: dict | None = None,
    ) -> None:
        """Track a sub-resource locally — idempotent: re-cataloging an
        already-tracked locator is a no-op and never clobbers a previously
        set egeria_guid (D4 — catalog is a repeatable action, not a
        one-time gate; a user coming back later with more information
        should be able to add to the selection without disturbing what's
        already there)."""
        resource_slug = self._normalize_slug(resource_slug)
        with self._conn() as conn:
            existing = conn.execute(
                "SELECT id FROM sub_resources WHERE resource_type=? AND resource_slug=? AND locator=?",
                (resource_type, resource_slug, locator),
            ).fetchone()
            if existing:
                return
            conn.execute(
                """INSERT INTO sub_resources
                       (resource_type, resource_slug, locator, kind, cataloged_at, source_finding, detail_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    resource_type, resource_slug, locator, kind,
                    datetime.utcnow().isoformat(), source_finding,
                    json.dumps(detail) if detail else "",
                ),
            )

    def uncatalog_sub_resource(self, resource_type: str, resource_slug: str, locator: str) -> None:
        """Remove a sub-resource from local tracking — reversible, does not
        touch anything already published to Egeria (that asset stays put;
        only RE's own local record of "we're tracking this" goes away)."""
        resource_slug = self._normalize_slug(resource_slug)
        with self._conn() as conn:
            conn.execute(
                "DELETE FROM sub_resources WHERE resource_type=? AND resource_slug=? AND locator=?",
                (resource_type, resource_slug, locator),
            )

    def list_sub_resources(self, resource_type: str, resource_slug: str) -> list[dict]:
        resource_slug = self._normalize_slug(resource_slug)
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM sub_resources WHERE resource_type=? AND resource_slug=? ORDER BY locator",
                (resource_type, resource_slug),
            ).fetchall()
        return [dict(r) for r in rows]

    def set_sub_resource_egeria_guid(
        self, resource_type: str, resource_slug: str, locator: str, guid: str,
    ) -> None:
        resource_slug = self._normalize_slug(resource_slug)
        with self._conn() as conn:
            conn.execute(
                "UPDATE sub_resources SET egeria_guid=? WHERE resource_type=? AND resource_slug=? AND locator=?",
                (guid, resource_type, resource_slug, locator),
            )

    # ── discovery sources ("Scouting workflow redesign" plan, D1/D2) ───────────

    def create_discovery_source(
        self, slug: str, display_name: str, source_type: str, config: dict,
    ) -> None:
        """Create (or overwrite) a named, reusable discovery source —
        source_type is 'search' (config = the RepoSearchRequest filter
        fields) or 'list' (config = {"urls": [...]})."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO discovery_sources (slug, display_name, source_type, config_json, created_at)
                       VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(slug) DO UPDATE SET
                       display_name = excluded.display_name,
                       source_type = excluded.source_type,
                       config_json = excluded.config_json""",
                (slug, display_name, source_type, json.dumps(config), datetime.utcnow().isoformat()),
            )

    def get_discovery_source(self, slug: str) -> dict | None:
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM discovery_sources WHERE slug = ?", (slug,)
            ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["config"] = json.loads(d.pop("config_json"))
        return d

    def list_discovery_sources(self) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM discovery_sources ORDER BY display_name"
            ).fetchall()
        out = []
        for row in rows:
            d = dict(row)
            d["config"] = json.loads(d.pop("config_json"))
            out.append(d)
        return out

    def delete_discovery_source(self, slug: str) -> int:
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            cursor = conn.execute("DELETE FROM discovery_sources WHERE slug = ?", (slug,))
            return cursor.rowcount

    # ── personal working set ("Scouting workflow redesign" plan, D4) ───────────
    # Separate axis from repo_dispositions — "do I want this in front of me
    # right now" (a view preference) vs. "what's the canonical judgment on
    # this resource" (disposition). Global for now (no per-person auth
    # exists yet), architected as its own table so a user_id column can be
    # added later without touching disposition's model.

    def set_working_set_hidden(
        self, entity_type: str, entity_slug: str, hidden: bool,
        *, user_id: str | None = None,
    ) -> None:
        """Stamp this view preference with the caller (plan §4).

        `user_id=None` means "whoever is signed in", resolved here rather than
        by the caller — see `current_user_id`. A route cannot forget to scope
        a write it never spells out.
        """
        entity_slug = self._normalize_slug(entity_slug)
        user_id = current_user_id() if user_id is None else user_id
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO resource_working_set
                       (entity_type, entity_slug, user_id, hidden, updated_at)
                       VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(entity_type, entity_slug, user_id) DO UPDATE SET
                       hidden = excluded.hidden, updated_at = excluded.updated_at""",
                (entity_type, entity_slug, user_id, int(hidden),
                 datetime.utcnow().isoformat()),
            )

    def is_working_set_hidden(
        self, entity_type: str, entity_slug: str, *, user_id: str | None = None,
    ) -> bool:
        """This caller's view preference, falling back to the shared/legacy row.

        Two rows can exist for one resource — the caller's own and the `''`
        bucket written before scoping existed. The caller's own wins; the
        shared one is what keeps a pre-existing filter working for the person
        who set it, rather than silently un-hiding everything they had hidden
        the moment they signed in for the first time.
        """
        entity_slug = self._normalize_slug(entity_slug)
        user_id = current_user_id() if user_id is None else user_id
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT user_id, hidden FROM resource_working_set "
                "WHERE entity_type = ? AND entity_slug = ? AND user_id IN (?, ?)",
                (entity_type, entity_slug, user_id, SHARED_USER_ID),
            ).fetchall()
        if not rows:
            return False
        by_user = {r["user_id"]: r for r in rows}
        row = by_user.get(user_id) or by_user.get(SHARED_USER_ID)
        return bool(row["hidden"]) if row else False

    def get_working_set_hidden_for_entities(
        self, entity_type: str, entity_slugs: list[str], *, user_id: str | None = None,
    ) -> dict[str, bool]:
        """The batch form of `is_working_set_hidden`, one query for every
        slug in `entity_slugs` instead of one round trip per slug. Added
        2026-09-29 round 2 for `list_projects`'s N+1 fix — same per-user/
        shared-bucket resolution as the singular form, just fetched and
        resolved once for the whole batch rather than per project. A slug
        with no row for either user_id resolves to `False`, same as the
        singular form's fallback."""
        if not entity_slugs:
            return {}
        slugs = list(dict.fromkeys(entity_slugs))
        user_id = current_user_id() if user_id is None else user_id
        placeholders = ",".join(["?"] * len(slugs))
        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT entity_slug, user_id, hidden FROM resource_working_set "
                f"WHERE entity_type = ? AND entity_slug IN ({placeholders}) "
                f"AND user_id IN (?, ?)",
                tuple([entity_type, *slugs, user_id, SHARED_USER_ID]),
            ).fetchall()
        by_slug: dict[str, dict] = {}
        for r in rows:
            by_slug.setdefault(r["entity_slug"], {})[r["user_id"]] = r
        result: dict[str, bool] = {}
        for slug in slugs:
            by_user = by_slug.get(slug) or {}
            row = by_user.get(user_id) or by_user.get(SHARED_USER_ID)
            result[slug] = bool(row["hidden"]) if row else False
        return result

    # ── Investigations (docs/investigation-framing-design.md §1) ──────────
    #
    # The framing step ahead of Scouting. Deliberately local-first with a
    # nullable egeria_project_guid so an investigation can exist before, or
    # without, any Egeria write — promotion is then a fill-in, not a migration.

    # Purposes are NOT a vocabulary held here. Decision (project owner, 2026-10-13): "Egeria holds the set
    # of record" — an Egeria valid-value list, read through `investigation_purposes.current_purposes` (a
    # labelled, stale-aware cache when Egeria cannot be read). And "warn only - suggestive everywhere": a
    # purpose outside the list is kept and warned about, never refused. The tuple that used to sit here was
    # the authority; it is gone.

    @staticmethod
    def _purposes_from_json(raw) -> tuple[list[str], str]:
        """(purposes, purpose_text) from `purposes_json`. A JSON array is the shape every row had before
        2026-10-13; an object `{"values": [...], "free_text": "..."}` keeps free text apart from the
        values (owner ruling: free text is stored as entered, separately, so it can be mined)."""
        import json as _json
        try:
            data = _json.loads(raw or "[]")
        except (TypeError, ValueError):
            return [], ""
        if isinstance(data, list):
            return [str(p) for p in data if p], ""
        if isinstance(data, dict):
            return ([str(p) for p in (data.get("values") or []) if p], str(data.get("free_text") or ""))
        return [], ""

    @staticmethod
    def _purposes_to_json(purposes: list[str], purpose_text: str) -> str:
        import json as _json
        purposes = [p.strip() for p in purposes if p and p.strip()]
        purpose_text = (purpose_text or "").strip()
        if not purpose_text:
            return _json.dumps(purposes)        # the old shape when there is no free text: nothing to migrate
        return _json.dumps({"values": purposes, "free_text": purpose_text})

    def _purpose_warnings(self, purposes: list[str]) -> list[str]:
        """Words naming each purpose outside the list (cache or shipped seed — never an Egeria call from
        here). Logged; returned on the investigation; never raised."""
        from resource_explorer.investigation_purposes import (
            known_purpose_names,
            unknown_purpose_warnings,
        )

        warnings = unknown_purpose_warnings(purposes, known_purpose_names(self))
        for w in warnings:
            log.warning("investigation: %s", w)
        return warnings

    #: §1 mode 2's classifications — Egeria's own, mirrored exactly, because
    #: they are sent as `initialClassifications` on the Project and a value
    #: Egeria does not know would be rejected at that boundary. All five
    #: `ProjectKind` subtypes from `OpenMetadataType.java` (model 0130), each
    #: with Egeria's own definition:
    #:
    #:   PersonalProject  an informal project an individual created to help
    #:                    them organize their own work
    #:   StudyProject     a focused analysis of a topic, person, object or
    #:                    situation
    #:   Task             a self-contained, short activity, typically for one
    #:                    or two people
    #:   Campaign         a long-term strategic initiative implemented through
    #:                    multiple related projects
    #:   Experiment       a project testing a hypothesis, recorded in the
    #:                    `hypothesis` attribute — see HYPOTHESIS_REQUIRED_FOR
    #:
    #: StudyProject is the default because it is **accurate** for most RE
    #: investigations, not because it is the least committal. (It read as the
    #: latter until 2026-09-07, which quietly encouraged reading it as "no
    #: commitment yet" — a meaning Egeria's StudyProject does not carry. The
    #: no-commitment case is `BINDING_LOCAL` below, which is a different axis.)
    PROJECT_CLASSIFICATIONS = (
        "PersonalProject", "Task", "StudyProject", "Campaign", "Experiment",
    )

    #: Classifications whose defining attribute must be supplied with them.
    #: `Experiment` exists to record a hypothesis; creating one with an empty
    #: hypothesis publishes a classification with its whole point missing —
    #: the catalog-description form of "we did not measure this" rendered as a
    #: measurement. See docs/investigation-classification-and-zoning-design.md §1.4.
    HYPOTHESIS_REQUIRED_FOR = ("Experiment",)

    #: Whether this investigation has, or is meant to have, an Egeria Project.
    #:
    #: This is a SECOND axis, deliberately not folded into
    #: `project_classification`. "Ad-hoc" — investigate something without
    #: committing to it — is not a kind of project Egeria has; it is the
    #: absence of a Project, which this schema already models as a nullable
    #: `egeria_project_guid`. Putting `adHoc` in the classification column
    #: would put a non-type in a column whose values are sent to Egeria as
    #: types, and it would be silently dropped or rejected there.
    #:
    #: The column records *intent*, which the GUID alone cannot: a promotion
    #: that has not run yet and one that will never run look identical from a
    #: null GUID, and only one of them is a deliberate choice.
    BINDING_LOCAL = "local"      # ad-hoc: no Egeria Project, by choice
    BINDING_EGERIA = "egeria"    # has one, or is meant to
    #: TR-120. An investigation bound "egeria" with no Project GUID is not broken and not local: the binding only
    #: records intent, and the Egeria Project is created when the investigation is promoted. Said in words wherever
    #: the empty GUID would otherwise read as "none" or as created.
    EGERIA_PROJECT_NOT_CREATED_WORDS = "Egeria Project not created yet: Publish to Egeria creates it"
    EGERIA_BINDINGS = (BINDING_LOCAL, BINDING_EGERIA)

    #: The THIRD axis (F56, owner's Option D, 2026-11-04): who may see the
    #: investigation in Resource Explorer, and which zones its Egeria elements
    #: get. `creator-only`: only its creator sees it in RE, and what it publishes
    #: is zoned to them (design §3.3). `shared`: the normal rules.
    #:
    #: Its own column, NOT read off the kind. Until F56 the kind implied it
    #: (`PersonalProject`/`Experiment` were "private"), so a kind named a
    #: visibility it never says in Egeria and a reclassify silently moved who
    #: could see the work. `project_classification` is now Egeria's vocabulary
    #: and nothing else; THIS column alone decides the list filter, the zoning,
    #: the ownerless refusal and the engine host's no-claim rule (Q-O3).
    VISIBILITY_CREATOR_ONLY = "creator-only"
    VISIBILITY_SHARED = "shared"
    VISIBILITIES = (VISIBILITY_CREATOR_ONLY, VISIBILITY_SHARED)

    #: The visibility a kind gets when nobody says otherwise — a DEFAULT at
    #: creation (and the day-one backfill), never a rule read later. Owner's
    #: design points 5 and 6: Personal and Experiment are the creator's; Task,
    #: Campaign and Study follow the normal rules. A kind not listed (and the
    #: undecided kind of a private investigation) defaults to shared, except
    #: that the "Private investigation" preset sets creator-only explicitly.
    DEFAULT_VISIBILITY_BY_KIND = {
        "PersonalProject": VISIBILITY_CREATOR_ONLY,
        "Experiment": VISIBILITY_CREATOR_ONLY,
    }

    @classmethod
    def default_visibility_for(cls, kind: str) -> str:
        return cls.DEFAULT_VISIBILITY_BY_KIND.get((kind or "").strip(), cls.VISIBILITY_SHARED)

    @classmethod
    def is_creator_only(cls, row) -> bool:
        """Whether the row's `visibility` column says creator-only. A row read
        before the column existed has none, and reads shared (the migration
        backfills the column, so that only happens on a hand-built dict)."""
        return (row.get("visibility") or "").strip() == cls.VISIBILITY_CREATOR_ONLY

    @classmethod
    def is_private_investigation_row(cls, row) -> bool:
        """F56 §4's words: "private investigation" means ONLY local AND
        creator-only — yours, not in Egeria. A creator-only investigation that
        is in Egeria is named by its kind and visibility, never "private"."""
        return (cls.is_creator_only(row)
                and (row.get("egeria_binding") or cls.BINDING_EGERIA) == cls.BINDING_LOCAL
                and not (row.get("egeria_project_guid") or "").strip())

    def _may_see_investigation(self, row, user_id: str) -> bool:
        """Whether `user_id` may see this investigation.

        **This is RE-side visibility, not enforcement.** It decides what RE's
        own registry hands back; it is not a security boundary and must not be
        described as one. Two reasons, both worth knowing before relying on it:

        * The service/shared identity (`SHARED_USER_ID`) sees everything,
          because the worker legitimately acts on a user's behalf without
          carrying their token — see `egeria_identity`'s module docstring on
          why a queued run publishes as the service account. With
          `TRELLIS_ANONYMOUS_READ=true` (a dev-box override, per CLAUDE.md, not
          a supported mode) an anonymous caller is that identity too.
        * Nothing here touches Egeria. An artifact already published from a
          private investigation stays readable in Egeria regardless of what
          this returns. That is Phase 5's job, and until it lands "private"
          means "RE does not show it to others", no more.

        A row nobody owns (`created_by == SHARED_USER_ID`) is visible to
        everyone even when creator-only — see the migration comment.

        Keyed on the `visibility` column (F56), never on the kind.
        """
        if not self.is_creator_only(row):
            return True
        owner = (row.get("created_by") or SHARED_USER_ID)
        if owner == SHARED_USER_ID:
            return True          # ownerless: has always been visible to all
        if user_id == SHARED_USER_ID:
            return True          # service/shared identity
        return owner == user_id

    def create_investigation(self, display_name: str, *, description: str = "",
                             purposes: list[str] | None = None,
                             purpose_text: str = "",
                             project_classification: str = "StudyProject",
                             egeria_binding: str = "egeria",
                             hypothesis: str = "",
                             egeria_project_guid: str = "",
                             egeria_project_qualified_name: str = "",
                             visibility: str | None = None) -> dict:
        """Create one investigation.

        `visibility` (F56): `creator-only` or `shared`; None takes
        `DEFAULT_VISIBILITY_BY_KIND` for the kind. `project_classification` may
        be "" (kind undecided) only while `egeria_binding` is `local`: the
        "Private investigation" preset is local + creator-only + no kind, and
        promotion asks for the kind.

        `purposes` is SUGGESTIVE (owner ruling 2026-10-13, "warn only - suggestive
        everywhere"): a value outside Egeria's purposes list is kept, and the
        returned investigation carries `purpose_warnings` naming it. `purpose_text`
        is free text as entered, stored apart from the values so it can be mined.
        `project_classification` and `egeria_binding` stay validated: the first is
        sent to Egeria as a type name, the second decides whether anything is sent.

        `hypothesis` is required for the classifications in
        `HYPOTHESIS_REQUIRED_FOR` and refused for the others — an `Experiment`
        without one asserts a classification whose entire point is missing,
        and a hypothesis on a `Task` would be silently discarded at publish
        time, which is worse than being told.
        """
        import re as _re
        purposes = [p.strip() for p in (purposes or []) if p and p.strip()]
        warnings = self._purpose_warnings(purposes)
        project_classification = (project_classification or "").strip()
        if not project_classification:
            if egeria_binding != self.BINDING_LOCAL:
                raise ValueError(
                    "a kind is required for an investigation that is in Egeria (or meant to be): "
                    f"choose one of {list(self.PROJECT_CLASSIFICATIONS)}, or keep it local")
        elif project_classification not in self.PROJECT_CLASSIFICATIONS:
            raise ValueError(
                f"unknown classification {project_classification!r}; "
                f"valid: {list(self.PROJECT_CLASSIFICATIONS)}"
            )
        if egeria_binding not in self.EGERIA_BINDINGS:
            raise ValueError(
                f"unknown egeria_binding {egeria_binding!r}; "
                f"valid: {list(self.EGERIA_BINDINGS)}"
            )
        hypothesis = (hypothesis or "").strip()
        if project_classification in self.HYPOTHESIS_REQUIRED_FOR and not hypothesis:
            raise ValueError(
                f"{project_classification} requires a hypothesis — it is the "
                "attribute the classification exists to record"
            )
        if hypothesis and project_classification not in self.HYPOTHESIS_REQUIRED_FOR:
            raise ValueError(
                f"hypothesis is only meaningful for "
                f"{list(self.HYPOTHESIS_REQUIRED_FOR)}, not {project_classification or 'an undecided kind'!r}"
            )
        visibility = (visibility or "").strip() or self.default_visibility_for(project_classification)
        if visibility not in self.VISIBILITIES:
            raise ValueError(f"unknown visibility {visibility!r}; valid: {list(self.VISIBILITIES)}")
        owner = current_user_id()
        if visibility == self.VISIBILITY_CREATOR_ONLY and not owner:
            # Design ruling 2026-10-13: creator-only is zoned `[PRIVATE_ZONE, owner]`, so with no signed-in
            # caller (anonymous, or a bare thread that dropped the ContextVar) it would be born ownerless:
            # visible to everyone in RE and refused by every publish. Refused here, where it can be fixed.
            raise ValueError(
                "a creator-only investigation needs an owner, and there is no signed-in caller — it would "
                "have no owner to be visible to. Sign in, or make it shared."
            )
        base = _re.sub(r"[^a-z0-9]+", "-", display_name.lower()).strip("-") or "investigation"
        slug, n = base, 1
        while self.get_investigation(slug):
            n += 1
            slug = f"{base}-{n}"
        now = datetime.utcnow().isoformat()
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO investigations
                   (slug, display_name, description, purposes_json,
                    project_classification, egeria_binding, hypothesis, visibility,
                    created_by, egeria_project_guid,
                    egeria_project_qualified_name, status, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, ?)""",
                (slug, display_name, description, self._purposes_to_json(purposes, purpose_text),
                 project_classification, egeria_binding, hypothesis, visibility,
                 # Resolved here, not taken from the caller — the same reason
                 # `current_user_id`'s docstring gives: a method that resolves
                 # it cannot be called without scoping; a route that has to
                 # remember can forget.
                 owner, egeria_project_guid,
                 egeria_project_qualified_name, now, now),
            )
        inv = self.get_investigation(slug)
        if inv is not None:
            inv["purpose_warnings"] = warnings
        return inv

    def get_investigation(self, slug: str, *,
                          user_id: str | None = None) -> dict | None:
        """One investigation, or `None` if it does not exist **or the caller
        may not see it**.

        The two collapse into one answer on purpose, and it is the opposite of
        this codebase's usual rule that absence must be distinguishable from
        emptiness. Here they must NOT be: a private investigation that answered
        403 rather than 404 would confirm its existence and leak its name to
        anyone who guessed a slug — and slugs are derived from display names,
        so they are guessable. "Not found" is the honest answer to a caller for
        whom it does not exist.

        **Scoping lives here rather than in the routes**, because every one of
        the ~15 investigation routes already funnels through this method, and a
        new route is exactly the place a per-route check gets forgotten. Routes
        then 404 with no change of their own.
        """
        user_id = current_user_id() if user_id is None else user_id
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM investigations WHERE slug = ?", (slug,)
            ).fetchone()
        if not row:
            return None
        d = dict(row)
        if not self._may_see_investigation(d, user_id):
            return None
        d["purposes"], d["purpose_text"] = self._purposes_from_json(d.pop("purposes_json"))
        # `visibility` is the stored column (F56): creator-only | shared. It
        # means "RE does not show this to other people" (and what it publishes
        # is zoned to its creator) — not that Egeria is withholding anything;
        # see `_may_see_investigation`.
        owner = d.get("created_by") or SHARED_USER_ID
        creator_only = self.is_creator_only(d)
        d["visibility"] = self.VISIBILITY_CREATOR_ONLY if creator_only else self.VISIBILITY_SHARED
        # Whether the creator-only rule actually holds for this row: an ownerless one is visible to all.
        d["visible_to_creator_only"] = creator_only and owner != SHARED_USER_ID
        # F56 §4: "private investigation" names ONLY local + creator-only. Served so no screen re-derives it.
        d["is_private_investigation"] = self.is_private_investigation_row(d)
        d["is_mine"] = bool(owner) and owner == user_id
        if creator_only and owner == SHARED_USER_ID:
            # Not an error, and not silently fine either: the row predates
            # ownership being recorded, so it is creator-only with no creator
            # and visible to everyone. Surfaced so it can be claimed rather
            # than quietly contradicting its own setting.
            d["visibility_note"] = (
                "Set to creator-only, but created before RE recorded who owns "
                "an investigation — so it is still visible to everyone. Recreate "
                "it, or an owner can be set, to make it creator-only."
            )
        # The shape the publish path already speaks, assembled here so callers
        # never rebuild it from the individual columns.
        d["egeria_context"] = {
            "status": d.get("egeria_project_status") or "unset",
            "egeria_project_guid": d.get("egeria_project_guid") or "",
            "egeria_project_qualified_name": d.get("egeria_project_qualified_name") or "",
            "free_text_name": d.get("egeria_free_text_name") or "",
        }
        d["member_count"] = len(self.list_investigation_members(slug))
        # TR-120: said in words, only when it is true. After an Egeria reset the Project is gone (status unbound),
        # which has its own words; a local investigation was never going to have one.
        if ((d.get("egeria_binding") or self.BINDING_EGERIA) == self.BINDING_EGERIA
                and not d.get("egeria_project_guid") and d["egeria_context"]["status"] != "unbound"):
            d["egeria_project_words"] = self.EGERIA_PROJECT_NOT_CREATED_WORDS
        return d

    def list_investigations(self, *, include_closed: bool = False,
                            user_id: str | None = None) -> list[dict]:
        # Resolved once and passed down rather than left to each
        # get_investigation() call: the answer cannot change mid-list, and a
        # per-row lookup would invite a future caller to think it could.
        user_id = current_user_id() if user_id is None else user_id
        with self._conn() as conn:
            rows = conn.execute("SELECT slug FROM investigations ORDER BY created_at DESC").fetchall()
        # get_investigation() returns None for anything this caller may not
        # see, so the privacy filter is inherited rather than repeated here —
        # one predicate, not two that can drift.
        out = [self.get_investigation(r["slug"], user_id=user_id) for r in rows]
        # Deliberately tests `!= "closed"` rather than `== "open"`: a `suspended`
        # investigation is still reachable through the default (unfiltered) list.
        # `suspended` means paused-but-will-resume, and hiding it here would be
        # the exact bug this whole feature exists to fix — the user pauses
        # something and it vanishes as if it had been closed. Only `closed`
        # (truly finished) needs `include_closed=True` to surface. The kwarg
        # name stays `include_closed` rather than being widened to
        # `include_inactive` because closed is the only status this filter
        # ever hides.
        return [i for i in out if i and (include_closed or i.get("status") != "closed")]

    # Membership goes through a WorkingSet, mirroring
    # Project --ResourceList--> WorkingSet --CollectionMembership--> resource.
    # An investigation gets one working set lazily, on first use, so a brand-new
    # investigation genuinely has none rather than an empty shell.

    #: The dispositions a WorkingSet can carry. Same vocabulary the global
    #: repo_dispositions uses, minus `undecided` — "no decision yet" is the
    #: absence of a WorkingSet, not a WorkingSet of its own. Creating one would
    #: make "nobody has judged this" and "someone judged it as undecided"
    #: indistinguishable.
    WORKING_SET_DISPOSITIONS = (
        "tracking", "investigating", "recommended", "using", "abandoned", "ignored",
    )

    def get_or_create_folio(self, investigation_slug: str) -> dict | None:
        """The investigation's Folio — everything in scope, one per investigation."""
        return self._get_or_create_collection(investigation_slug, "folio", "")

    def get_or_create_disposition_set(self, investigation_slug: str,
                                      disposition: str) -> dict | None:
        """The WorkingSet for one disposition within this investigation.

        Created lazily: seven empty Collections per investigation would be noise,
        and an empty WorkingSet is indistinguishable from one nobody has used.
        """
        if disposition not in self.WORKING_SET_DISPOSITIONS:
            raise ValueError(
                f"unknown disposition {disposition!r}; valid: {list(self.WORKING_SET_DISPOSITIONS)}"
            )
        return self._get_or_create_collection(investigation_slug, "working_set", disposition)

    def _get_or_create_collection(self, investigation_slug: str, kind: str,
                                  disposition: str) -> dict | None:
        inv = self.get_investigation(investigation_slug)
        if not inv:
            return None
        with self._conn() as conn:
            row = conn.execute(
                """SELECT ws.slug FROM working_sets ws
                   JOIN investigation_resource_lists rl ON rl.working_set_slug = ws.slug
                   WHERE rl.investigation_slug = ? AND ws.collection_kind = ?
                     AND COALESCE(ws.disposition, '') = ?""",
                (investigation_slug, kind, disposition),
            ).fetchone()
            if row:
                ws_slug = row["slug"]
            else:
                ws_slug = (f"{investigation_slug}-folio" if kind == "folio"
                           else f"{investigation_slug}-ws-{disposition}")
                name = (f"{inv['display_name']}" if kind == "folio"
                        else f"{inv['display_name']} — {disposition}")
                now = datetime.utcnow().isoformat()
                # ON CONFLICT, not a bare INSERT: a working_sets row can outlive
                # its ResourceList link (an interrupted cleanup, a deleted
                # investigation), and the slug is derived rather than generated,
                # so the orphan is hit again the moment the same name recurs.
                # Adopting it is right — it is the same collection.
                conn.execute(
                    """INSERT INTO working_sets
                       (slug, display_name, collection_kind, disposition, created_at)
                       VALUES (?, ?, ?, ?, ?)
                       ON CONFLICT (slug) DO UPDATE
                         SET display_name = EXCLUDED.display_name,
                             collection_kind = EXCLUDED.collection_kind,
                             disposition = EXCLUDED.disposition""",
                    (ws_slug, name, kind, disposition, now),
                )
                conn.execute(
                    """INSERT INTO investigation_resource_lists
                       (investigation_slug, working_set_slug, resource_use, added_at)
                       VALUES (?, ?, ?, ?)
                       ON CONFLICT (investigation_slug, working_set_slug) DO NOTHING""",
                    (investigation_slug, ws_slug,
                     "folio" if kind == "folio" else f"disposition:{disposition}", now),
                )
        return self.get_working_set(ws_slug)

    # Back-compat: everything that asked for "the investigation's working set"
    # meant "what is in scope", which is now the Folio.
    def get_or_create_working_set(self, investigation_slug: str,
                                  display_name: str = "") -> dict | None:
        return self.get_or_create_folio(investigation_slug)

    def get_working_set(self, ws_slug: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM working_sets WHERE slug = ?", (ws_slug,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["members"] = self.list_working_set_members(ws_slug)
        return d

    def investigation_working_set_slug(self, investigation_slug: str) -> str:
        """The investigation's FOLIO slug — what "its working set" used to mean."""
        with self._conn() as conn:
            row = conn.execute(
                """SELECT ws.slug FROM working_sets ws
                   JOIN investigation_resource_lists rl ON rl.working_set_slug = ws.slug
                   WHERE rl.investigation_slug = ? AND ws.collection_kind = 'folio'""",
                (investigation_slug,),
            ).fetchone()
        return row["slug"] if row else ""

    def add_working_set_member(self, ws_slug: str, entity_type: str, entity_slug: str,
                               *, membership_rationale: str = "",
                               state: str = "in-scope",
                               keep_existing: bool = False) -> list[dict]:
        """Add a member (an upsert). By default a repeat add overwrites the
        member's rationale and state with the arguments (an explicit edit).
        With `keep_existing=True` a member that is already there keeps what it
        has: the arguments only fill a rationale or state that is empty. A
        first-time add writes the arguments either way."""
        if keep_existing:
            conflict = """DO UPDATE SET
                   membership_rationale = CASE WHEN COALESCE(working_set_members.membership_rationale, '') = ''
                       THEN EXCLUDED.membership_rationale ELSE working_set_members.membership_rationale END,
                   state = CASE WHEN COALESCE(working_set_members.state, '') = ''
                       THEN EXCLUDED.state ELSE working_set_members.state END"""
        else:
            conflict = """DO UPDATE SET membership_rationale = EXCLUDED.membership_rationale,
                                 state = EXCLUDED.state"""
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO working_set_members
                   (working_set_slug, entity_type, entity_slug, membership_rationale, state, added_at)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT (working_set_slug, entity_type, entity_slug)
                   """ + conflict,
                (ws_slug, entity_type, entity_slug, membership_rationale, state,
                 datetime.utcnow().isoformat()),
            )
        return self.list_working_set_members(ws_slug)

    def remove_working_set_member(self, ws_slug: str, entity_type: str,
                                  entity_slug: str) -> list[dict]:
        with self._conn() as conn:
            conn.execute(
                """DELETE FROM working_set_members
                   WHERE working_set_slug = ? AND entity_type = ? AND entity_slug = ?""",
                (ws_slug, entity_type, entity_slug),
            )
        return self.list_working_set_members(ws_slug)

    def list_working_set_members(self, ws_slug: str) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                """SELECT entity_type, entity_slug, membership_rationale, state, added_at
                   FROM working_set_members WHERE working_set_slug = ?
                   ORDER BY entity_type, entity_slug""",
                (ws_slug,),
            ).fetchall()
        return [dict(r) for r in rows]

    def list_investigation_members(self, investigation_slug: str) -> list[dict]:
        """What is in scope for this investigation — the Folio's members.

        Deliberately the Folio and not a union across WorkingSets: a resource can
        be in scope without anyone having judged it yet, and that is the normal
        state right after scouting.
        """
        folio = self.investigation_working_set_slug(investigation_slug)
        return self.list_working_set_members(folio) if folio else []

    def find_entity_investigations(self, entity_type: str, entity_slug: str,
                                   *, user_id: str | None = None) -> list[dict]:
        """The reverse of list_investigation_members(): which investigations'
        Folios this entity is in scope for. Folio-only, matching
        list_investigation_members' own reasoning — WorkingSet (per-
        disposition) membership implies Folio membership so this still finds
        it, but a WorkingSet-only match with no Folio row would mean the
        two tables have drifted, not that the entity is legitimately
        "in scope but unjudged" from a different angle.

        Backs the admin repair surface's repoint/drop-membership operation
        (repair.py) — an entity-centric view where nothing existed before;
        investigations.py's own members endpoints are all investigation-
        centric ("what's in this investigation"), not "which investigations
        is this repo in".
        """
        user_id = current_user_id() if user_id is None else user_id
        with self._conn() as conn:
            rows = conn.execute(
                """SELECT i.slug AS investigation_slug, i.display_name, i.status,
                          i.project_classification, i.created_by, i.visibility,
                          wsm.state, wsm.membership_rationale, wsm.added_at
                   FROM working_set_members wsm
                   JOIN working_sets ws ON ws.slug = wsm.working_set_slug
                                        AND ws.collection_kind = 'folio'
                   JOIN investigation_resource_lists rl ON rl.working_set_slug = ws.slug
                   JOIN investigations i ON i.slug = rl.investigation_slug
                   WHERE wsm.entity_type = ? AND wsm.entity_slug = ?
                   ORDER BY i.display_name""",
                (entity_type, entity_slug),
            ).fetchall()
        # Filtered, because this is entity-CENTRIC: it answers "which
        # investigations is this repo in", on a page anyone can open. Without
        # the filter, a shared repo's page would name every private
        # investigation that happens to include it — the classic leak through a
        # back reference rather than through the object itself.
        return [dict(r) for r in rows if self._may_see_investigation(dict(r), user_id)]

    def set_investigation_disposition(self, investigation_slug: str, entity_type: str,
                                      entity_slug: str, disposition: str,
                                      *, rationale: str = "") -> dict:
        """Give a resource a disposition WITHIN this investigation.

        The disposition IS the WorkingSet it belongs to, so this moves it: added
        to the target set and removed from every other, because a WorkingSet
        carries a single disposition and membership of two would assert two
        contradictory judgements at once.

        Passing "" or "undecided" clears the disposition, leaving the resource in
        the Folio — in scope, unjudged.
        """
        folio = self.get_or_create_folio(investigation_slug)
        if not folio:
            return {}
        # Anything with a disposition is in scope by definition.
        self.add_working_set_member(folio["slug"], entity_type, entity_slug,
                                    membership_rationale=rationale)
        with self._conn() as conn:
            existing = conn.execute(
                """SELECT ws.slug, ws.disposition FROM working_sets ws
                   JOIN investigation_resource_lists rl ON rl.working_set_slug = ws.slug
                   WHERE rl.investigation_slug = ? AND ws.collection_kind = 'working_set'""",
                (investigation_slug,),
            ).fetchall()
            for r in existing:
                conn.execute(
                    """DELETE FROM working_set_members
                       WHERE working_set_slug = ? AND entity_type = ? AND entity_slug = ?""",
                    (r["slug"], entity_type, entity_slug),
                )
        if disposition and disposition != "undecided":
            target = self.get_or_create_disposition_set(investigation_slug, disposition)
            self.add_working_set_member(target["slug"], entity_type, entity_slug,
                                        membership_rationale=rationale)
        return self.investigation_dispositions(investigation_slug)

    def investigation_dispositions(self, investigation_slug: str) -> dict:
        """{disposition: [members]} for this investigation — what the left-hand
        filter needs, derived from WorkingSet membership rather than stored twice."""
        out: dict[str, list[dict]] = {}
        with self._conn() as conn:
            rows = conn.execute(
                """SELECT ws.slug, ws.disposition FROM working_sets ws
                   JOIN investigation_resource_lists rl ON rl.working_set_slug = ws.slug
                   WHERE rl.investigation_slug = ? AND ws.collection_kind = 'working_set'
                   ORDER BY ws.disposition""",
                (investigation_slug,),
            ).fetchall()
        for r in rows:
            members = self.list_working_set_members(r["slug"])
            if members:
                out[r["disposition"]] = members
        return out

    def disposition_of(self, investigation_slug: str, entity_type: str,
                       entity_slug: str) -> str:
        for disp, members in self.investigation_dispositions(investigation_slug).items():
            if any(m["entity_type"] == entity_type and m["entity_slug"] == entity_slug
                   for m in members):
                return disp
        return ""

    def update_investigation(self, slug: str, *, display_name: str | None = None,
                             description: str | None = None,
                             purposes: list[str] | None = None,
                             purpose_text: str | None = None,
                             hypothesis: str | None = None,
                             visibility: str | None = None) -> dict | None:
        """Rename, re-describe, or refine the hypothesis. The slug never
        changes — members, the Egeria binding and inherited context rows
        reference it.

        `visibility` (F56) is accepted here only while the investigation has no
        Egeria Project: then it is RE's list filter alone. Once promoted, a
        change moves Egeria zones and goes through Reclassify (ValueError here,
        with those words). Making it creator-only needs a recorded creator.

        Changing the *classification* is deliberately NOT here: it can move an
        investigation between visibility regimes and is a flow with a report,
        not an UPDATE (design §5). Sharpening an Experiment's hypothesis is a
        different thing — it stays within one classification.
        """
        inv = self.get_investigation(slug)
        if not inv:
            return None
        warnings: list[str] = []
        if purposes is not None:
            purposes = [p.strip() for p in purposes if p and p.strip()]
            warnings = self._purpose_warnings(purposes)
        if hypothesis is not None:
            hypothesis = hypothesis.strip()
            cls = inv.get("project_classification")
            if cls not in self.HYPOTHESIS_REQUIRED_FOR:
                raise ValueError(
                    f"hypothesis is only meaningful for "
                    f"{list(self.HYPOTHESIS_REQUIRED_FOR)}, not {cls!r}"
                )
            if not hypothesis:
                raise ValueError(
                    f"{cls} requires a hypothesis — clearing it would leave the "
                    "classification asserting something with its point missing"
                )
        if visibility is not None:
            visibility = visibility.strip()
            if visibility not in self.VISIBILITIES:
                raise ValueError(f"unknown visibility {visibility!r}; valid: {list(self.VISIBILITIES)}")
            if visibility == inv.get("visibility"):
                visibility = None
            elif (inv.get("egeria_project_guid") or "").strip():
                raise ValueError(
                    "this investigation is in Egeria, so changing who can see it moves its Egeria zones — "
                    "use Reclassify…, which moves them and reports each one")
            elif visibility == self.VISIBILITY_CREATOR_ONLY and not (inv.get("created_by") or "").strip():
                raise ValueError(
                    "this investigation has no recorded creator (it predates ownership being recorded), so "
                    "there is nobody for it to be visible to")
        with self._conn() as conn:
            if display_name is not None:
                conn.execute("UPDATE investigations SET display_name = ? WHERE slug = ?",
                             (display_name, slug))
            if description is not None:
                conn.execute("UPDATE investigations SET description = ? WHERE slug = ?",
                             (description, slug))
            if purposes is not None or purpose_text is not None:
                # Either half may be sent alone; the other keeps what is stored.
                new_purposes = purposes if purposes is not None else inv.get("purposes") or []
                new_text = purpose_text if purpose_text is not None else inv.get("purpose_text") or ""
                conn.execute("UPDATE investigations SET purposes_json = ? WHERE slug = ?",
                             (self._purposes_to_json(new_purposes, new_text), slug))
            if hypothesis is not None:
                conn.execute("UPDATE investigations SET hypothesis = ? WHERE slug = ?",
                             (hypothesis, slug))
            if visibility is not None:
                conn.execute("UPDATE investigations SET visibility = ? WHERE slug = ?",
                             (visibility, slug))
            conn.execute("UPDATE investigations SET updated_at = ? WHERE slug = ?",
                         (datetime.utcnow().isoformat(), slug))
        out = self.get_investigation(slug)
        if out is not None:
            out["purpose_warnings"] = warnings
        return out

    def purpose_free_text(self, *, user_id: str | None = None) -> dict:
        """Purposes people wrote rather than picked, with counts — for mining.

        Owner ruling 2026-10-13: "we will want to mine the text in real situations to see if we can
        codify more purposes." Two sources, each grouped on the text with case and spacing folded (the
        first spelling seen is shown), most frequent first:

        * `investigation_purposes`: each investigation's free text (`purpose_text`) and any purpose value
          outside the list;
        * `intended_use`: Enrichment's Intended use free text, a picked value outside the list, and, for
          rows written before the split (or by Classic's flat `purpose` field), a value outside the list.

        "Outside the list" is judged against the cached list (or the shipped seed), never an Egeria call.
        Nothing here adds to the list: a person adds a value to Egeria's list.
        Investigations are filtered by what the caller may see (`get_investigation`'s rule).
        """
        import json as _json

        from resource_explorer.investigation_purposes import _fold, is_listed, known_purpose_names

        names = known_purpose_names(self)

        def tally(bucket: dict, text: str, kind: str, where: str) -> None:
            text = " ".join((text or "").split())
            if not text:
                return
            row = bucket.setdefault((_fold(text), kind), {"text": text, "kind": kind, "count": 0, "where": []})
            row["count"] += 1
            if len(row["where"]) < 20:
                row["where"].append(where)

        inv_bucket: dict = {}
        for inv in self.list_investigations(include_closed=True, user_id=user_id):
            tally(inv_bucket, inv.get("purpose_text") or "", "free text", inv["slug"])
            for p in inv.get("purposes") or []:
                if not is_listed(p, names):
                    tally(inv_bucket, p, "not in the list", inv["slug"])

        use_bucket: dict = {}
        with self._conn() as conn:
            rows = conn.execute("SELECT entity_type, entity_slug, context_json FROM resource_context").fetchall()
        for r in rows:
            try:
                ctx = _json.loads(r["context_json"] or "{}")
            except (TypeError, ValueError):
                continue
            where = f"{r['entity_type']}/{r['entity_slug']}"
            field = ((ctx.get("enrichment") or {}).get("intended_use")) or None
            if isinstance(field, dict) and ("free_text" in field or "picked" in field):
                tally(use_bucket, field.get("free_text") or "", "free text", where)
                picked = field.get("picked") or ""
                if picked and not is_listed(picked, names):
                    tally(use_bucket, picked, "not in the list", where)
                continue
            legacy = (field or {}).get("value") if isinstance(field, dict) else ctx.get("purpose")
            if legacy and not is_listed(legacy, names):
                tally(use_bucket, legacy, "free text", where)

        def ranked(bucket: dict) -> list[dict]:
            return sorted(bucket.values(), key=lambda x: (-x["count"], x["text"].casefold()))

        return {"known": names, "investigation_purposes": ranked(inv_bucket), "intended_use": ranked(use_bucket)}

    def set_investigation_classification(self, slug: str, classification: str, *,
                                         hypothesis: str = "",
                                         visibility: str | None = None) -> dict | None:
        """Change an investigation's classification (and, when given, its visibility). LOCAL ONLY.

        Deliberately not exposed through `update_investigation`, and deliberately
        not the whole operation. The kind and the visibility are separate axes
        (F56): `visibility=None` KEEPS the stored visibility whatever the new
        kind's default — a reclassify never moves who can see the work unless the
        person changes it in the same dialog. A visibility change on a promoted
        investigation is several Egeria writes that fail independently;
        `surveyors/investigation_reclassifier` is the flow that owns that, and it
        calls this LAST, once Egeria already holds the new state.

        Calling this directly changes what RE shows without changing what Egeria
        serves. That is legitimate for a purely local investigation and a bug
        anywhere else, which is why the reclassifier is the intended caller.

        The hypothesis rules match `create_investigation`: required when moving
        TO a classification that needs one, cleared when moving away from it —
        a hypothesis left on a `Task` would be stored and then silently dropped
        at publish time.
        """
        inv = self.get_investigation(slug)
        if not inv:
            return None
        if classification not in self.PROJECT_CLASSIFICATIONS:
            raise ValueError(
                f"unknown classification {classification!r}; "
                f"valid: {list(self.PROJECT_CLASSIFICATIONS)}")
        visibility = (visibility or "").strip() or inv.get("visibility") or self.VISIBILITY_SHARED
        if visibility not in self.VISIBILITIES:
            raise ValueError(f"unknown visibility {visibility!r}; valid: {list(self.VISIBILITIES)}")
        hypothesis = (hypothesis or "").strip()
        if classification in self.HYPOTHESIS_REQUIRED_FOR:
            hypothesis = hypothesis or (inv.get("hypothesis") or "").strip()
            if not hypothesis:
                raise ValueError(
                    f"{classification} requires a hypothesis — it is the attribute "
                    "the classification exists to record")
        else:
            # Cleared rather than carried: it is meaningless on the new
            # classification and `_initial_classifications` would not send it,
            # so keeping it would be a stored value that silently never reaches
            # Egeria.
            hypothesis = ""
        with self._conn() as conn:
            conn.execute(
                "UPDATE investigations SET project_classification = ?, hypothesis = ?, visibility = ?, "
                "updated_at = ? WHERE slug = ?",
                (classification, hypothesis, visibility, datetime.utcnow().isoformat(), slug),
            )
        return self.get_investigation(slug)

    def set_investigation_egeria_project(self, slug: str, ctx: dict) -> dict | None:
        """Bind (or unbind) an investigation to an Egeria Project.

        Takes the same context shape the publish path speaks, so nothing
        downstream has to learn a new one.

        **Binding a GUID also moves `egeria_binding` off `local`.** Asking for
        an Egeria Project IS the decision that this is no longer ad-hoc, and
        leaving the flag behind would produce a row that has a Project and
        claims not to want one — a contradiction nothing downstream could
        resolve. The reverse is not symmetric: unbinding does NOT set it back
        to `local`, because losing or clearing a binding is not the same as
        deciding to stay local, and only the second is a choice somebody made.
        """
        guid = ctx.get("egeria_project_guid", "")
        with self._conn() as conn:
            conn.execute(
                """UPDATE investigations
                   SET egeria_project_status = ?, egeria_project_guid = ?,
                       egeria_project_qualified_name = ?, egeria_free_text_name = ?,
                       updated_at = ?
                   WHERE slug = ?""",
                (ctx.get("status", "unset"), guid,
                 ctx.get("egeria_project_qualified_name", ""),
                 ctx.get("free_text_name", ""),
                 datetime.utcnow().isoformat(), slug),
            )
            if guid:
                conn.execute(
                    "UPDATE investigations SET egeria_binding = ? WHERE slug = ?",
                    (self.BINDING_EGERIA, slug),
                )
        return self.get_investigation(slug)

    def inherited_egeria_project_context(self, entity_type: str, entity_slug: str,
                                         *, user_id: str | None = None) -> dict | None:
        """The Egeria Project binding a resource inherits from its investigation.

        Scoped to the FOLIO — being in scope for a bound investigation is what
        supplies the binding. A disposition WorkingSet's members are all in the
        Folio too, so this covers them without double-counting.

        **Also scoped to the caller**, and this one is easy to miss: the
        returned shape carries `_inherited_from_name` (the investigation's
        display name) and the Project's qualifiedName, and it is read on a
        RESOURCE's page — which anyone can open. A repo sitting in someone's
        private investigation would otherwise announce that investigation by
        name to every other user. It also stops one user publishing a shared
        repo into another user's private Project.

        The worker is unaffected: it runs as the shared identity, which sees
        everything, so queued surveys still inherit and publish normally.
        """
        user_id = current_user_id() if user_id is None else user_id
        with self._conn() as conn:
            row = conn.execute(
                """SELECT i.slug, i.display_name, i.egeria_project_guid,
                          i.egeria_project_qualified_name,
                          i.project_classification, i.created_by, i.visibility
                   FROM working_set_members m
                   JOIN working_sets ws ON ws.slug = m.working_set_slug
                   JOIN investigation_resource_lists rl
                     ON rl.working_set_slug = m.working_set_slug
                   JOIN investigations i ON i.slug = rl.investigation_slug
                   WHERE m.entity_type = ? AND m.entity_slug = ?
                     AND m.state <> 'excluded'
                     AND ws.collection_kind = 'folio'
                     AND i.status <> 'closed'
                     AND i.egeria_project_status = 'linked'
                     AND i.egeria_project_guid <> ''
                   ORDER BY i.updated_at DESC""",
                (entity_type, entity_slug),
            ).fetchall()
        visible = [dict(r) for r in row
                   if self._may_see_investigation(dict(r), user_id)]
        if not visible:
            return None
        first = visible[0]
        return {
            "status": "linked",
            "egeria_project_guid": first["egeria_project_guid"],
            "egeria_project_qualified_name": first["egeria_project_qualified_name"] or "",
            "free_text_name": "",
            "_inherited_from": first["slug"],
            "_inherited_from_name": first["display_name"],
            # Counts only what this caller can SEE. An investigation they may
            # not see cannot make their view ambiguous, and saying "ambiguous"
            # while showing one candidate would be an unanswerable prompt.
            "_ambiguous": len(visible) > 1,
        }

    def private_owner_for_entity(self, entity_type: str, entity_slug: str) -> str:
        """The userId an entity's artifacts must be zoned to, or `""` for none.

        A resource's artifacts are zoned to an owner when the resource is in
        scope for a creator-only investigation (the `visibility` column, F56 —
        never the kind) that has a recorded owner. The answer is that owner's
        userId.

        **Deliberately UNSCOPED — it must see investigations the caller cannot.**
        This is the exact inverse of `_may_see_investigation`, and getting it
        backwards is the whole bug:

        * Phase 3's filter hides a private investigation FROM other callers.
        * This decides whether to PROTECT an artifact, so it must see the
          private investigation whoever is asking.

        The worker publishes as the service account (`egeria_identity`'s module
        docstring). If this used the caller-scoped read, a queued survey would
        find no private investigation, conclude "not private", and publish the
        artifact into the public zones — a silent leak produced by the privacy
        machinery itself. So it reads the rows directly rather than going
        through `get_investigation`, and that is not an oversight.

        Closed investigations still count. Closing one means the work finished,
        not that its artifacts became public.

        Where a resource is in several private investigations, the oldest
        owner wins — an arbitrary but STABLE choice, so an artifact does not
        change zone because an unrelated investigation was created. Multiple
        owners cannot be expressed in one `Ownership`, and picking the newest
        would let anyone re-home someone else's artifacts by adding the repo to
        their own investigation.
        """
        # NOT normalised. `working_set_members` stores the slug verbatim, as
        # `find_entity_investigations` and `inherited_egeria_project_context`
        # both assume — and `_normalize_slug` turns hyphens into underscores, so
        # normalising here matched nothing for any repo with a hyphen in its
        # name, which is most of them. That failure was silent and it failed
        # OPEN: no owner found means "not private", so the artifacts would have
        # published into the public zones. Caught by a test, not by review.
        row = self._creator_only_investigation_row(entity_type, entity_slug)
        return (row["created_by"] if row else "") or ""

    def _creator_only_investigation_row(self, entity_type: str, entity_slug: str) -> dict | None:
        """The oldest owned creator-only investigation `entity` is in scope for (closed ones count), UNSCOPED — the
        one query behind `private_owner_for_entity` (and W66's naming), so the two can never choose differently."""
        with self._conn() as conn:
            row = conn.execute(
                """SELECT i.created_by, i.slug, i.display_name, i.project_classification, i.visibility,
                          i.egeria_binding, i.egeria_project_guid
                    FROM working_set_members m
                    JOIN working_sets ws ON ws.slug = m.working_set_slug
                                         AND ws.collection_kind = 'folio'
                    JOIN investigation_resource_lists rl
                      ON rl.working_set_slug = m.working_set_slug
                    JOIN investigations i ON i.slug = rl.investigation_slug
                    WHERE m.entity_type = ? AND m.entity_slug = ?
                      AND m.state <> 'excluded'
                      AND i.visibility = ?
                      AND i.created_by IS NOT NULL AND i.created_by <> ''
                    ORDER BY i.created_at ASC""",
                (entity_type, entity_slug, self.VISIBILITY_CREATOR_ONLY),
            ).fetchone()
        return dict(row) if row else None

    def private_investigation_for_entity(self, entity_type: str, entity_slug: str) -> dict | None:
        """The creator-only investigation `private_owner_for_entity` answers from (the same query, the same
        oldest-owner choice — F56: both read `_creator_only_investigation_row`, keyed on `visibility`), as {slug,
        display_name, created_by, project_classification, visibility, ...}, or None. Unscoped for the same reason;
        a caller names it to a person only after `_may_see_investigation` (W66: naming it to others would leak it)."""
        return self._creator_only_investigation_row(entity_type, entity_slug)

    # ── Deleting an investigation (permanent; no undo) ──────────────────────────────────────────────────────

    #: Tables that hold rows for an investigation under (entity_type='investigation', entity_slug=<slug>). All of
    #: them are removed with it: they exist only for it. `activity_log` is NOT here: it is history and stays.
    INVESTIGATION_KEYED_TABLES: tuple[str, ...] = (
        "doc_sources", "egeria_linkage_status", "entity_egeria_project_context", "group_changes",
        "notification_subscriptions", "resource_context", "resource_curation", "resource_curator_notes",
        "resource_feedback", "resource_journal", "resource_schedules", "resource_tags", "resource_working_set",
        "rfa_dismissals", "survey_definition_cache", "architecture_component_verdicts",
        "architecture_materialized_blueprints", "architecture_materialized_components",
        "architecture_materialized_ports",
    )

    #: Every other table with an (entity_type|resource_type, slug) pair, and why a delete leaves it alone. A test
    #: reads the schema and fails when a table appears in neither list, so a new table forces a decision here.
    INVESTIGATION_NOT_KEYED_TABLES: dict[str, str] = {
        "activity_log": "history: kept, and the delete writes one more row",
        "egeria_outbox": "pending and failed rows are removed; done, dead and cancelled rows stay as history",
        "working_set_members": "keyed by the working set (removed through investigation_resource_lists)",
        "work_lists": "entity_type is the type of the list's members; the list keeps living, unlinked",
        "work_list_members": "a member of a work list (its own kind since §5 of the winnowing note); the list "
                             "keeps living, unlinked, and so do its members",
        "repo_dispositions": "a resource's own disposition, not the investigation's",
        "repo_disposition_history": "a resource's own disposition history",
        "api_reference_documents": "per surveyed resource, never an investigation",
        "api_reference_operations": "per surveyed resource, never an investigation",
        "board_summary": "per surveyed resource, never an investigation",
        "native_survey_annotations": "per surveyed resource, never an investigation",
        "resource_sampling_settings": "per surveyed resource, never an investigation",
        "resource_scope_events": "per surveyed resource, never an investigation",
        "analysis_table_rows": "per surveyed resource, never an investigation",
        "step_annotations": "per surveyed resource, never an investigation",
        "step_runs": "per surveyed resource, never an investigation",
        "flow_run_results": "a dispatched step's output, per surveyed resource (by flow_run_id), never an "
                            "investigation; pruned after 30 days",
        "sub_resources": "per surveyed resource, never an investigation",
        "feedback_rfas": "the one RFA routed per question (closed-loop step 2b), keyed by the resource the answer "
                         "was about or the catalog/questions pseudo-entity, never an investigation; the RFA itself "
                         "is activity_log history and stays",
    }

    @staticmethod
    def _investigation_working_set_slugs(conn, slug: str) -> list[str]:
        """Every working-set slug that belongs to this investigation: the ones its resource-list links name, plus
        the ORPHANS whose derived slug is `{slug}-folio` or `{slug}-ws-<disposition>` (a working_sets row can outlive
        its resource-list link: an interrupted cleanup, an earlier delete). An orphan is only taken when no
        investigation links it, so a neighbour called `{slug}-ws-x` never loses its own sets."""
        found = [r["working_set_slug"] for r in conn.execute(
            "SELECT working_set_slug FROM investigation_resource_lists WHERE investigation_slug = ?",
            (slug,)).fetchall()]
        like = slug.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "-ws-%"
        for r in conn.execute(
                "SELECT slug FROM working_sets WHERE (slug = ? OR slug LIKE ? ESCAPE '\\') AND slug NOT IN "
                "(SELECT working_set_slug FROM investigation_resource_lists) ORDER BY slug",
                (f"{slug}-folio", like)).fetchall():
            if r["slug"] not in found:
                found.append(r["slug"])
        return found

    def investigation_egeria_collections(self, slug: str) -> list[dict]:
        """The Egeria Collections this investigation's working sets recorded (the Folio and any disposition set,
        orphaned ones included): `[{working_set_slug, collection_kind, disposition, guid}]`, only those with a
        recorded GUID."""
        with self._conn() as conn:
            out = []
            for ws in self._investigation_working_set_slugs(conn, slug):
                r = conn.execute(
                    "SELECT slug, collection_kind, disposition, egeria_collection_guid FROM working_sets "
                    "WHERE slug = ? AND COALESCE(egeria_collection_guid, '') <> ''", (ws,)).fetchone()
                if r:
                    out.append({"working_set_slug": r["slug"], "collection_kind": r["collection_kind"],
                                "disposition": r["disposition"] or "", "guid": r["egeria_collection_guid"]})
        return sorted(out, key=lambda d: (d["collection_kind"] or "", d["working_set_slug"]))

    def begin_investigation_delete(self, slug: str) -> int:
        """The first thing a delete does, in ONE transaction: refuse if a drain is writing one of this
        investigation's outbox rows right now, otherwise cancel every row still waiting so none can start while the
        delete runs. Returns how many rows were cancelled.

        Raises `InvestigationPublishRunning` when any row is `running` with an unexpired lease
        (`CLAIM_LEASE_SECONDS`): a running row may be landing in Egeria this second, so it is never changed here and
        the delete does not begin. A `running` row whose lease has run out is a dead claim, not a write in progress;
        it is cancelled with the waiting ones. `pending` and `failed` rows become `cancelled` (history, never
        deleted); `done`, `dead` and `cancelled` rows are not touched."""
        now = datetime.now(timezone.utc).isoformat()
        cutoff = (datetime.utcnow() - timedelta(seconds=CLAIM_LEASE_SECONDS)).isoformat()
        with self._conn() as conn:
            running = conn.execute(
                "SELECT COUNT(*) AS n FROM egeria_outbox WHERE entity_type = 'investigation' AND entity_slug = ? "
                "AND status = 'running' AND claimed_at > ?", (slug, cutoff)).fetchone()["n"]
            if running:
                raise InvestigationPublishRunning(slug, int(running))
            cur = conn.execute(
                "UPDATE egeria_outbox SET status = 'cancelled', claimed_at = '', completed_at = ?, "
                "last_error = 'cancelled: the investigation is being deleted' "
                "WHERE entity_type = 'investigation' AND entity_slug = ? AND "
                "(status IN ('pending', 'failed') OR (status = 'running' AND claimed_at <= ?))",
                (now, slug, cutoff))
        return int(cur.rowcount or 0)

    def latest_investigation_delete_stop(self, slug: str) -> dict | None:
        """The delete of this investigation that stopped part-way and has not been followed by a finished one: the
        latest `activity_log` row with operation 'delete' and entity_type 'investigation' for the slug, when its
        status is 'error' (a later 'ok' row clears it). Returns the stop in the shape the delete answers with
        (`errors`, `archived`, `remaining`, `left`, `foreign`, `choice`, `ts`), or None."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT ts, status, detail FROM activity_log WHERE operation = 'delete' AND "
                "entity_type = 'investigation' AND entity_slug = ? ORDER BY ts DESC LIMIT 1", (slug,)).fetchone()
        if not row or row["status"] != "error":
            return None
        try:
            d = json.loads(row["detail"] or "{}")
        except ValueError:
            d = {}
        return {"ts": row["ts"], "choice": d.get("choice", ""), "errors": d.get("errors") or [],
                "archived": d.get("egeria_archived") or [], "unlinked": d.get("egeria_unlinked") or [],
                "remaining": d.get("egeria_remaining") or [], "left": d.get("egeria_left") or [],
                "foreign": d.get("egeria_foreign") or [], "local_deleted": False}

    # ── Archive proof rows for a deleted investigation (no DDL) ──
    #
    # One append-only row per Egeria element an investigation delete archived, in the commit-proof table the
    # catalogue already uses, under the key "investigation/<slug>" (a slash cannot occur in a database slug). They
    # are NEVER removed with the investigation: they are the history that links the archived Project's GUID, so a
    # restore stays possible. The status words on screen ("archived in Egeria · <date>") derive from these rows.
    ARCHIVE_NODE = "investigation_element"

    @staticmethod
    def investigation_proof_key(slug: str) -> str:
        return f"investigation/{slug}"

    def append_investigation_archive_proof(self, slug: str, *, proof: str, kind: str, element_guid: str,
                                           qualified_name: str = "", detail: dict | None = None,
                                           recorded_by: str = "", read_at: str | None = None) -> int:
        return self.append_catalogue_commit_proof(
            self.investigation_proof_key(slug), proof=proof, node_kind=self.ARCHIVE_NODE, schema_name=kind,
            element_guid=element_guid, qualified_name=qualified_name, detail=detail,
            recorded_by=recorded_by, read_at=read_at)

    def list_investigation_archive_proofs(self, slug: str) -> list[dict]:
        """Every archive observation for an investigation's Egeria elements, oldest first (survives its delete)."""
        return [r for r in self.list_catalogue_commit_proofs(self.investigation_proof_key(slug))
                if r["node_kind"] == self.ARCHIVE_NODE]

    def delete_investigation_local(self, slug: str, activity: "ActivityEntry | None" = None) -> dict:
        """Remove the investigation and everything that exists only for it, in ONE transaction, and write
        `activity` (when given) in that same transaction. Returns the rows removed per table.

        Removed: members and dispositions (the working-set members), the working-set and resource-list records
        (orphans of the derived `{slug}-folio` / `{slug}-ws-*` slugs too), every `INVESTIGATION_KEYED_TABLES` row
        (journal entries, context, tags, notes, ...) and any outbox row still waiting (pending or failed; the
        delete already cancelled them, this catches one queued since). Kept: the activity log, and done, dead and
        cancelled outbox rows (history). A saved work list that named it stays and is unlinked.
        A `running` outbox row is never deleted here: if a drain is writing one, this raises
        `InvestigationPublishRunning` before changing anything and the transaction rolls back.
        Nothing here touches Egeria; the caller has already done whatever Egeria side was asked for."""
        counts: dict[str, int] = {}
        cutoff = (datetime.utcnow() - timedelta(seconds=CLAIM_LEASE_SECONDS)).isoformat()
        with self._conn() as conn:
            running = conn.execute(
                "SELECT COUNT(*) AS n FROM egeria_outbox WHERE entity_type = 'investigation' AND entity_slug = ? "
                "AND status = 'running' AND claimed_at > ?", (slug, cutoff)).fetchone()["n"]
            if running:
                raise InvestigationPublishRunning(slug, int(running))
            for ws in self._investigation_working_set_slugs(conn, slug):
                counts["working_set_members"] = counts.get("working_set_members", 0) + conn.execute(
                    "DELETE FROM working_set_members WHERE working_set_slug = ?", (ws,)).rowcount
                counts["working_sets"] = counts.get("working_sets", 0) + conn.execute(
                    "DELETE FROM working_sets WHERE slug = ?", (ws,)).rowcount
            counts["investigation_resource_lists"] = conn.execute(
                "DELETE FROM investigation_resource_lists WHERE investigation_slug = ?", (slug,)).rowcount
            for table in self.INVESTIGATION_KEYED_TABLES:
                counts[table] = conn.execute(
                    f"DELETE FROM {table} WHERE entity_type = 'investigation' AND entity_slug = ?",  # noqa: S608
                    (slug,)).rowcount
            counts["egeria_outbox"] = conn.execute(
                "DELETE FROM egeria_outbox WHERE entity_type = 'investigation' AND entity_slug = ? "
                "AND status IN ('pending', 'failed')", (slug,)).rowcount
            counts["work_lists_unlinked"] = conn.execute(
                "UPDATE work_lists SET investigation = '' WHERE investigation = ?", (slug,)).rowcount
            counts["investigations"] = conn.execute(
                "DELETE FROM investigations WHERE slug = ?", (slug,)).rowcount
            if activity is not None:
                self._insert_activity(conn, activity)
        return {k: v for k, v in counts.items() if v}

    def set_working_set_egeria_collection(self, ws_slug: str, guid: str,
                                         qualified_name: str = "") -> dict | None:
        """Record the Egeria Collection this working set became.

        Without this the GUID returned by create_collection is discarded the
        moment it is used, so a second promotion cannot tell that a Collection
        already exists and would create another — orphaning the first.
        """
        with self._conn() as conn:
            conn.execute(
                """UPDATE working_sets
                   SET egeria_collection_guid = ?, egeria_collection_qualified_name = ?
                   WHERE slug = ?""",
                (guid, qualified_name, ws_slug),
            )
        return self.get_working_set(ws_slug)

    #: An investigation's lifecycle. `closed` used to be the only non-open
    #: value, and it meant three different things at once — finished, paused,
    #: and abandoned — while the only behaviour attached to it was the one that
    #: belongs to "finished". Naming them apart is what lets the UI say what a
    #: button will do.
    #:
    #:   open      — active work.
    #:   suspended — paused, will resume. Keeps its Egeria Project inheritance:
    #:               pausing the work does not unbind the resources from the
    #:               project they belong to.
    #:   closed    — finished. Stops inheriting, because the work is over.
    #:
    #: Nothing is ever deleted by any of them.
    INVESTIGATION_STATUSES = ("open", "suspended", "closed")

    def set_investigation_status(self, slug: str, status: str) -> dict | None:
        """Move an investigation through its lifecycle. Reversible, always."""
        if status not in self.INVESTIGATION_STATUSES:
            raise ValueError(
                f"unknown status {status!r}; valid: {list(self.INVESTIGATION_STATUSES)}"
            )
        if not self.get_investigation(slug):
            return None
        with self._conn() as conn:
            conn.execute(
                "UPDATE investigations SET status = ?, updated_at = ? WHERE slug = ?",
                (status, datetime.utcnow().isoformat(), slug),
            )
        return self.get_investigation(slug)

    def close_investigation(self, slug: str) -> dict | None:
        """Kept as the name the close route and its tests already use."""
        return self.set_investigation_status(slug, "closed")

    # Egeria Project context (Part 5) — see entity_egeria_project_context's
    # own docstring above for the status vocabulary. get_project_context()
    # returns None (not a default-shaped dict) when nothing has ever been
    # decided, so callers can distinguish "no row yet" from a row whose
    # status happens to be "unset" — both should be treated the same by the
    # publish gate (web/routes/egeria.py), but the distinction matters for
    # anything inspecting the row directly later.

    def set_project_context(
        self,
        entity_type: str,
        entity_slug: str,
        status: str,
        *,
        egeria_project_guid: str = "",
        egeria_project_qualified_name: str = "",
        free_text_name: str = "",
        user_id: str | None = None,
    ) -> dict:
        """Record the Egeria Project this caller is working under (plan §4).

        Scoped to the caller: two people can survey one repo under two
        different Egeria Projects, and before this column that was a
        last-write-wins collision nobody could see.
        """
        entity_slug = self._normalize_slug(entity_slug)
        user_id = current_user_id() if user_id is None else user_id
        decided_at = datetime.utcnow().isoformat()
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO entity_egeria_project_context
                       (entity_type, entity_slug, user_id, status, egeria_project_guid,
                        egeria_project_qualified_name, free_text_name, decided_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(entity_type, entity_slug, user_id) DO UPDATE SET
                       status = excluded.status,
                       egeria_project_guid = excluded.egeria_project_guid,
                       egeria_project_qualified_name = excluded.egeria_project_qualified_name,
                       free_text_name = excluded.free_text_name,
                       decided_at = excluded.decided_at""",
                (
                    entity_type, entity_slug, user_id, status, egeria_project_guid,
                    egeria_project_qualified_name, free_text_name, decided_at,
                ),
            )
        return self.get_project_context(entity_type, entity_slug, user_id=user_id)

    def get_project_context(
        self, entity_type: str, entity_slug: str, *, user_id: str | None = None,
    ) -> dict | None:
        """This caller's context row, falling back to the shared/legacy one.

        Still returns None (not a default-shaped dict) when nothing has ever
        been decided by anyone, so callers can keep distinguishing "no row yet"
        from a row whose status happens to be `unset` — see this table's own
        comment in `_init_schema`.
        """
        entity_slug = self._normalize_slug(entity_slug)
        user_id = current_user_id() if user_id is None else user_id
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM entity_egeria_project_context "
                "WHERE entity_type = ? AND entity_slug = ? AND user_id IN (?, ?)",
                (entity_type, entity_slug, user_id, SHARED_USER_ID),
            ).fetchall()
        if not rows:
            return None
        by_user = {r["user_id"]: r for r in rows}
        row = by_user.get(user_id) or by_user.get(SHARED_USER_ID)
        return dict(row) if row is not None else None

    def has_assigned_egeria_project(self, entity_type: str, entity_slug: str) -> bool:
        """The single, correct gate for "should this resource's survey results be
        automatically cataloged into Egeria" — used by both publish paths
        (survey_definition_executor.py's auto-publish and the Assessment/Analysis
        auto-publish added alongside it) rather than each re-deriving its own.

        Deliberately tighter than egeria.py's publish route's own inline check
        (`status != "unset"`), which also lets personal/deferred/declined pass —
        those are equally deliberate "not linked to Egeria" answers, and treating
        them as green-lighting an automatic Egeria write would be wrong. Only a
        real `linked` status with a `egeria_project_guid` counts here.

        Falls back to `inherited_egeria_project_context()` and WRITES it when
        found, same as the publish route already does inline — an inheritance
        that stayed read-only would make a resource's context depend on
        investigation membership at read time, so leaving the investigation's
        working set later would silently un-answer a question already settled.
        """
        from resource_explorer.catalogue_commit import PROJECT_UNANSWERED
        entity_slug = self._normalize_slug(entity_slug)
        context = self.get_project_context(entity_type, entity_slug)
        if not context or context.get("status") in PROJECT_UNANSWERED:
            inherited = self.inherited_egeria_project_context(entity_type, entity_slug)
            if not inherited:
                return False
            self.set_project_context(
                entity_type, entity_slug,
                status="linked",
                egeria_project_guid=inherited["egeria_project_guid"],
                egeria_project_qualified_name=inherited["egeria_project_qualified_name"],
                free_text_name=f"inherited from investigation '{inherited['_inherited_from_name']}'",
            )
            context = self.get_project_context(entity_type, entity_slug)
        return bool(context) and context.get("status") == "linked" and bool(context.get("egeria_project_guid"))

    # Automate (Part 4) — notification_subscriptions. See that table's own
    # docstring above for the local-first rationale. No hard delete —
    # deactivate/activate, matching the disposition/working-set convention
    # of never permanently destroying state elsewhere in this codebase.

    def create_subscription(self, entity_type: str, entity_slug: str, analysis_id: str, label: str = "") -> dict:
        entity_slug = self._normalize_slug(entity_slug)
        created_at = datetime.utcnow().isoformat()
        with self._conn() as conn:
            row = conn.execute(
                """INSERT INTO notification_subscriptions
                       (entity_type, entity_slug, analysis_id, label, active, created_at)
                   VALUES (?, ?, ?, ?, 1, ?) RETURNING id""",
                (entity_type, entity_slug, analysis_id, label, created_at),
            ).fetchone()
            sub_id = row["id"]
        return self.get_subscription(sub_id)

    def get_subscription(self, subscription_id: int) -> dict | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM notification_subscriptions WHERE id = ?", (subscription_id,)
            ).fetchone()
        return dict(row) if row else None

    def list_subscriptions(
        self, entity_type: str | None = None, entity_slug: str | None = None,
        analysis_id: str | None = None, active_only: bool = False,
    ) -> list[dict]:
        clauses, params = [], []
        if entity_type is not None:
            clauses.append("entity_type = ?"); params.append(entity_type)
        if entity_slug is not None:
            clauses.append("entity_slug = ?"); params.append(self._normalize_slug(entity_slug))
        if analysis_id is not None:
            clauses.append("analysis_id = ?"); params.append(analysis_id)
        if active_only:
            clauses.append("active = 1")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM notification_subscriptions {where} ORDER BY created_at DESC", params
            ).fetchall()
        return [dict(r) for r in rows]

    def set_subscription_active(self, subscription_id: int, active: bool) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE notification_subscriptions SET active = ? WHERE id = ?",
                (int(active), subscription_id),
            )

    def record_subscription_checked(self, subscription_id: int, checked_at: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE notification_subscriptions SET last_checked_at = ? WHERE id = ?",
                (checked_at, subscription_id),
            )

    def record_subscription_notified(self, subscription_id: int, notified_at: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE notification_subscriptions SET last_notified_at = ?, "
                "notification_count = notification_count + 1 WHERE id = ?",
                (notified_at, subscription_id),
            )

    def exists(self, slug: str) -> bool:
        return self.get(slug) is not None

    def _row_to_project(self, row: sqlite3.Row) -> Project:
        import dataclasses
        d = dict(row)
        d["collections"] = json.loads(d.get("collections") or "[]")
        d["extra_docs_paths"] = json.loads(d.get("extra_docs_paths") or "[]")
        d["status"] = ProjectStatus(d["status"])
        # Filter to only known Project fields to stay forward-compatible with schema changes
        known = {f.name for f in dataclasses.fields(Project)}
        return Project(**{k: v for k, v in d.items() if k in known})


    # ── database entity management ────────────────────────────────────────────

    def register_database(self, database: DatabaseEntity) -> None:
        """Register a database entity in the registry.

        `db_password` is encrypted at rest (`credential_crypto.
        encrypt_db_password`) before it ever reaches the `databases` table —
        see that module's docstring and design REPLY-DATABASE-CREDENTIAL-
        CAPABILITY-VISIBILITY.md §7. Callers (web/routes/databases.py,
        cli/main.py) always pass the plaintext password they received from
        the operator; encryption is the registry's job, not theirs.
        """
        from resource_explorer.credential_crypto import encrypt_db_password

        data = asdict(database)
        data["slug"] = self._normalize_slug(data["slug"])
        data["db_password"] = encrypt_db_password(data.get("db_password") or "")
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO databases (
                    slug, display_name, db_type, host, port, database_name,
                    description, connection_ref, status, registered_at,
                    last_surveyed_at, egeria_asset_guid, error_message,
                    db_user, db_password, egeria_host,
                    egeria_url, egeria_server, egeria_user, egeria_password,
                    server_slug, governance_state, group_slug
                ) VALUES (
                    :slug, :display_name, :db_type, :host, :port, :database_name,
                    :description, :connection_ref, :status, :registered_at,
                    :last_surveyed_at, :egeria_asset_guid, :error_message,
                    :db_user, :db_password, :egeria_host,
                    :egeria_url, :egeria_server, :egeria_user, :egeria_password,
                    :server_slug, :governance_state, :group_slug
                )""",
                data,
            )

    def get_database(self, slug: str, *, allow_unreadable: bool = False) -> DatabaseEntity | None:
        """Retrieve a database entity by slug.

        A row whose stored password cannot be decrypted raises
        `CredentialUnreadableError` (for THAT slug only) unless
        `allow_unreadable=True`, which returns the row with
        `credential_status == "unreadable"` and an empty `db_password`.
        Callers that only need existence/metadata pass True; anything that
        may connect with the credential must not, so it never connects with
        an empty password.
        """
        normalized = self._normalize_slug(slug)
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM databases WHERE slug = ?", (normalized,)).fetchone()
        if not row:
            return None
        entity = self._row_to_database(row)
        if entity.credential_status == "unreadable" and not allow_unreadable:
            from resource_explorer.credential_crypto import CredentialUnreadableError
            raise CredentialUnreadableError(entity.slug)
        return entity

    def list_databases(self, db_type: str | None = None, server_slug: str | None = None, governance_state: str | None = None) -> list[DatabaseEntity]:
        """List all registered databases, optionally filtered by type, server slug, or governance state."""
        with self._conn() as conn:
            query = "SELECT * FROM databases WHERE 1=1"
            params = []
            if server_slug:
                query += " AND server_slug = ?"
                params.append(self._normalize_slug(server_slug))
            if db_type:
                query += " AND db_type = ?"
                params.append(db_type)
            if governance_state:
                query += " AND governance_state = ?"
                params.append(governance_state)
            query += " ORDER BY display_name"
            
            rows = conn.execute(query, tuple(params)).fetchall()
        return [self._row_to_database(r) for r in rows]

    def update_database_description(self, slug: str, text: str, *, by: str = "") -> bool:
        """Set a database's description (registry only; nothing is sent to Egeria). One activity row when it changed,
        without the text. Returns whether it changed."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            row = conn.execute("SELECT description, display_name FROM databases WHERE slug = ?", (slug,)).fetchone()
            if row is None:
                raise KeyError(slug)
            old = row["description"] or ""
            if old == text:
                return False
            conn.execute("UPDATE databases SET description = ? WHERE slug = ?", (text, slug))
            changed = {"description": (old, text)}
            self._insert_activity(conn, ActivityEntry(
                id=str(uuid.uuid4()), ts=datetime.now(timezone.utc).isoformat(), operation="edit",
                intent="enrichment", entity_type="database", entity_slug=slug, entity_name=row["display_name"] or slug,
                status="ok", summary=_edit_summary(changed), detail=_edit_detail(changed, by)))
        return True

    def update_database_status(self, slug: str, status: ProjectStatus, error: str = "") -> None:
        """Update the status of a database entity."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            conn.execute(
                "UPDATE databases SET status = ?, error_message = ? WHERE slug = ?",
                (status.value, error, slug),
            )

    def update_database_credentials(self, slug: str, db_user: str, db_password: str) -> None:
        """Update the stored connection credentials for a database entity.

        Repoints an already-registered database at a different DB role/password
        without disturbing its registration history (slug, egeria_asset_guid,
        survey history, etc.) — the only supported way to change credentials;
        there is deliberately no broader multi-connection/credential-store model
        here (see docs/Backlog.md's "Database credential-capability model —
        awaiting the project owner's ruling").

        `db_password` is encrypted at rest (`credential_crypto.
        encrypt_db_password`), same as `register_database` — this is the
        registry-side half of the write; projecting the same credential into
        the `.omsecrets` file (design REPLY-DATABASE-CREDENTIAL-CAPABILITY-
        VISIBILITY.md §7) is the caller's job (web/routes/databases.py,
        cli/main.py) via `omsecrets_store.write_credential`, since this
        method only knows about the registry, not the deployment's
        `.omsecrets` path.

        Every change is recorded: an activity-log row naming the slug and the
        NEW user name (never the password or any value of it), and
        `credential_changed_at` set to now (UTC, seconds). A call that
        rewrites the same user and the same plaintext (the lazy re-encrypt in
        `_row_to_database`) still stores the new ciphertext but writes no row
        and leaves `credential_changed_at` alone: nothing changed.
        """
        from resource_explorer.credential_crypto import (
            decrypt_db_password,
            encrypt_db_password,
        )

        slug = self._normalize_slug(slug)
        encrypted = encrypt_db_password(db_password or "")
        with self._conn() as conn:
            prev = conn.execute(
                "SELECT db_user, db_password, display_name FROM databases WHERE slug = ?",
                (slug,),
            ).fetchone()
            changed = True
            display_name = ""
            if prev is not None:
                display_name = prev["display_name"] or ""
                try:
                    prev_plain = decrypt_db_password(prev["db_password"] or "")
                except ValueError:
                    prev_plain = None  # unreadable: cannot be "the same"
                changed = not (
                    (prev["db_user"] or "") == (db_user or "")
                    and prev_plain == (db_password or "")
                )
            if changed:
                now = datetime.now(timezone.utc).isoformat(timespec="seconds")
                conn.execute(
                    "UPDATE databases SET db_user = ?, db_password = ?, "
                    "credential_changed_at = ? WHERE slug = ?",
                    (db_user, encrypted, now, slug),
                )
            else:
                conn.execute(
                    "UPDATE databases SET db_user = ?, db_password = ? WHERE slug = ?",
                    (db_user, encrypted, slug),
                )
        if changed and prev is not None:
            self.write_activity(ActivityEntry(
                id=str(uuid.uuid4()), ts=now, operation="credential_change",
                intent="enrichment", entity_type="database", entity_slug=slug,
                entity_name=display_name, status="ok",
                summary=f"Credentials for {slug} changed: user is now {db_user}",
            ))

    def check_credential_drift(self, slug: str) -> dict:
        """Compare RE's registry against the `.omsecrets` file for one
        database's credential collection — design REPLY-DATABASE-CREDENTIAL-
        CAPABILITY-VISIBILITY.md §7's closing line: "Drift between the two
        is detectable by comparing collection names present on each side."

        This is deliberately a narrow point check, not a reconciliation
        UI: it answers "does this one database's collection name show up on
        both sides", not "repair the mismatch" or "scan every database" (a
        caller wanting the latter loops this over `list_databases()`). It
        also does not (yet) compare the actual `userId`/`clearPassword`
        values on each side, only whether both sides know about the same
        named collection at all — value-level drift (same collection name,
        different password on each side, e.g. one side rotated without the
        other) is a real gap left for later, noted rather than silently
        assumed away.

        Returns a dict rather than a dataclass so CLI/web callers can
        `json.dumps` it directly:
            {
                "slug": ..., "collection_name": ...,
                "in_registry": bool,   # RE has a non-empty db_password for this slug
                "in_omsecrets": bool,  # the collection name is a key in the .omsecrets file
                "omsecrets_configured": bool,  # False when no local path is set at all —
                                                # distinguishes "checked, and it's missing"
                                                # from "couldn't check" (find-absence-as-answer)
                "in_sync": bool,       # in_registry == in_omsecrets, only meaningful
                                       # when omsecrets_configured is True
            }
        """
        from resource_explorer.omsecrets_store import (
            collection_names,
            local_path,
            secrets_collection_name,
        )

        slug = self._normalize_slug(slug)
        database = self.get_database(slug)
        in_registry = bool(database and database.db_password)
        collection = secrets_collection_name(slug)
        configured = bool(local_path())
        present = collection_names()
        in_omsecrets = collection in present
        return {
            "slug": slug,
            "collection_name": collection,
            "in_registry": in_registry,
            "in_omsecrets": in_omsecrets,
            "omsecrets_configured": configured,
            "in_sync": (in_registry == in_omsecrets) if configured else None,
        }

    def update_database_surveyed_at(self, slug: str) -> None:
        """Update the last_surveyed_at timestamp for a database."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            conn.execute(
                "UPDATE databases SET last_surveyed_at = ? WHERE slug = ?",
                (datetime.utcnow().isoformat(), slug),
            )

    def database_slug_for_asset_guid(self, guid: str) -> str:
        """The slug of the registered database whose Egeria Asset is `guid`, or `""` for none.

        Unscoped, like `private_owner_for_entity`: the engine host asks it as a daemon, before it may
        claim an action, to find the resource the action targets and whether it is privately owned."""
        guid = (guid or "").strip()
        if not guid:
            return ""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT slug FROM databases WHERE egeria_asset_guid = ? ORDER BY slug LIMIT 1", (guid,)
            ).fetchone()
        return row["slug"] if row else ""

    def repo_slug_for_asset_guid(self, guid: str) -> str:
        """The slug of the registered repository whose Egeria Asset is `guid`, or `""` for none. Unscoped, like
        `database_slug_for_asset_guid`: the engine host asks it before it may claim an action (case 3 claims
        repository request types), to leave a privately owned target unclaimed."""
        guid = (guid or "").strip()
        if not guid:
            return ""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT slug FROM projects WHERE egeria_asset_guid = ? ORDER BY slug LIMIT 1", (guid,)
            ).fetchone()
        return row["slug"] if row else ""

    def engine_action_runs(self, engine_action_guid: str) -> list[dict]:
        """Every `engine_action` runs row (any state) whose target names this Egeria engine action, newest
        first. Parsed, not matched as text: the target is JSON."""
        guid = (engine_action_guid or "").strip()
        if not guid:
            return []
        with self._conn() as conn:
            # Text prefilter (parameterised), then the exact JSON compare below decides.
            rows = conn.execute("SELECT * FROM runs WHERE kind = 'engine_action' AND target LIKE ? "
                                "ORDER BY enqueued_at DESC", (f"%{guid}%",)).fetchall()
        out = []
        for row in rows:
            try:
                target = json.loads(row["target"] or "{}")
            except (TypeError, ValueError):
                target = None
            if not isinstance(target, dict):
                # It names the GUID (the prefilter) but cannot be read: it counts as existing, so the action is
                # never adopted a second time (and given a second report); the caller leaves it alone.
                if row["id"] not in _UNREADABLE_ENGINE_ROWS_WARNED:
                    _UNREADABLE_ENGINE_ROWS_WARNED.add(row["id"])
                    log.warning("runs row %s names engine action %s but its target is not readable JSON; it "
                                "counts as that action's run and is left alone", row["id"], guid)
                out.append({**dict(row), "target_unreadable": True})
            elif target.get("engine_action_guid") == guid:
                out.append(dict(row))
        return out

    def engine_action_runs_for_process_step(self, instance_guid: str, process_step_guid: str) -> list[dict]:
        """Every `engine_action` runs row (any state) for this step of this process run: its target names the same
        GovernanceActionProcessInstance and GovernanceActionProcessStep. Engine host case 3: a step Egeria started
        twice in one run (duplicate next-step links) is run once. Parsed, not matched as text."""
        instance_guid, process_step_guid = (instance_guid or "").strip(), (process_step_guid or "").strip()
        if not instance_guid or not process_step_guid:
            return []
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM runs WHERE kind = 'engine_action' AND target LIKE ? "
                                "ORDER BY enqueued_at", (f"%{instance_guid}%",)).fetchall()
        out = []
        for row in rows:
            try:
                target = json.loads(row["target"] or "{}")
            except (TypeError, ValueError):
                continue
            if (isinstance(target, dict) and target.get("process_instance_guid") == instance_guid
                    and target.get("process_step_guid") == process_step_guid):
                out.append(dict(row))
        return out

    def resource_kind_for_asset_guid(self, guid: str) -> str:
        """`"repo"` or `"filesystem"` when a resource of that kind is registered with this Egeria Asset GUID,
        else `""`. Unscoped, like `database_slug_for_asset_guid`: the engine host says which kind of thing an
        action's target is when it is not a database."""
        guid = (guid or "").strip()
        if not guid:
            return ""
        with self._conn() as conn:
            for kind, table in (("repo", "projects"), ("filesystem", "file_systems")):
                if conn.execute(f"SELECT 1 FROM {table} WHERE egeria_asset_guid = ? LIMIT 1",  # noqa: S608
                                (guid,)).fetchone():
                    return kind
        return ""

    def engine_action_run_exists(self, engine_action_guid: str) -> bool:
        """Any `engine_action` runs row (in any state) whose target names this Egeria engine action."""
        return bool(self.engine_action_runs(engine_action_guid))

    def merge_run_target(self, run_id: str, patch: dict) -> dict:
        """Merge `patch` into a runs row's `target` JSON and return the merged target. No DDL: the engine host
        keeps its outcome and its "completion recorded in Egeria" marker here (engine_host.py, E4/E5). Raises
        when the row is missing or its target is not a JSON object: an outcome that could not be stored must
        never be reported to Egeria as if it were."""
        with self._conn() as conn:
            row = conn.execute("SELECT target FROM runs WHERE id = ?", (run_id,)).fetchone()
            if row is None:
                raise KeyError(f"no runs row {run_id!r}")
            target = json.loads(row["target"] or "{}")
            if not isinstance(target, dict):
                raise ValueError(f"runs row {run_id!r} has a target that is not a JSON object")
            target.update(patch)
            conn.execute("UPDATE runs SET target = ? WHERE id = ?", (json.dumps(target, default=str), run_id))
        return target

    def set_database_egeria_guid(self, slug: str, guid: str) -> None:
        """Set the Egeria asset GUID for a database."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            conn.execute(
                "UPDATE databases SET egeria_asset_guid = ? WHERE slug = ?",
                (guid, slug),
            )

    def remove_database(self, slug: str) -> None:
        """Remove a database entity and all its survey records."""
        normalized = self._normalize_slug(slug)
        # No manual cache pop needed here (2026-09-29 hardening) —
        # `get_database_surveys`'s freshness-keyed cache detects this
        # delete on its own next read, from any instance, via
        # `_database_surveys_freshness`'s `count(*)` half. See that
        # method's docstring for why a single self-invalidating mechanism
        # replaced the old same-instance-only manual pop.
        with self._conn() as conn:
            # Child before parent — database_surveys has a real FK to
            # databases.slug; SQLite silently allows the reverse order
            # (foreign_keys pragma off by default), Postgres does not.
            conn.execute("DELETE FROM database_surveys WHERE database_slug = ?", (normalized,))
            conn.execute("DELETE FROM catalogue_scope_events WHERE database_slug = ?", (normalized,))
            conn.execute("DELETE FROM catalogue_scope_baselines WHERE database_slug = ?", (normalized,))
            conn.execute("DELETE FROM catalogue_commit_proofs WHERE database_slug = ?", (normalized,))
            # The structured detail tables are children too, and every one of
            # them has a real FK. Missing them here does not strand rows — it
            # makes the parent delete fail outright, on Postgres and on
            # SQLite alike (this connection sets foreign_keys=ON). Driven off
            # the spec map so a table added later is covered without a second
            # edit here.
            for _table, _spec in _DETAIL_TABLE_SPECS.items():
                if _spec.resource_type == "database":
                    conn.execute(
                        f"DELETE FROM {_table} WHERE {_spec.slug_column} = ?",
                        (normalized,),
                    )
            conn.execute(
                "DELETE FROM database_survey_coverage WHERE database_slug = ?",
                (normalized,),
            )
            conn.execute("DELETE FROM database_quality_verdicts WHERE database_slug = ?", (normalized,))
            conn.execute("DELETE FROM database_quality_rule_proofs WHERE database_slug = ?", (normalized,))
            conn.execute("DELETE FROM databases WHERE slug = ?", (normalized,))

    def record_database_survey(
        self,
        slug: str,
        schema_count: int,
        table_count: int,
        column_count: int,
        survey_data: dict,
        egeria_report_guid: str = "",
        source: str = "local",
        surveyed_at: str | None = None,
        surveyed_as: str = "",
    ) -> None:
        """Record a database survey result.

        `surveyed_at` defaults to "now" (unchanged behaviour) but a caller
        that already stamped its own results dict with a `surveyed_at` MUST
        pass it here — this method's internal `backfill_database_survey`
        call writes `database_table_activity` / `database_column_profiles`
        placeholder rows from the SAME blob, keyed `(slug, surveyed_at,
        source)`. A caller writing its own, richer detail rows for those same
        tables after calling this method needs them keyed under the exact
        same `surveyed_at`, or the two writes land under different keys and
        `query_detail_rows`'s "latest wins" lookup can pick the older,
        thinner one. Found live in Phase 1 slice 7's own tests: with two
        independently-generated timestamps, `postgres_schema_and_stats`'s
        real tuple counters were silently shadowed by this method's
        `last_vacuum`/`last_analyze`-only backfill row, because the backfill
        call's freshly-generated timestamp happened to sort later.
        """
        slug = self._normalize_slug(slug)
        surveyed_at = surveyed_at or now_utc_iso()
        merged = False
        with self._conn() as conn:
            # One scan, one snapshot (Brief D 7f.1): the steps of a scan share
            # a `surveyed_at`, so a second write under the same
            # (slug, surveyed_at, source) MERGES into the row the scan already
            # has instead of adding a near-identical one. The caller's blob is
            # already cumulative (each step folds the prior row's sections in),
            # so the new blob replaces the old. The row is replaced rather than
            # UPDATEd so its id moves -- the freshness signature below sees an
            # in-place merge from any process, which `(max(surveyed_at),
            # count)` alone could not -- and the publish marks the old row
            # already carried (published_at, report guid, invalid marks) are
            # carried forward, never dropped.
            prior = conn.execute(
                """SELECT egeria_report_guid, published_at, invalid_at, invalid_reason
                   FROM database_surveys
                   WHERE database_slug = ? AND surveyed_at = ? AND source = ?""",
                (slug, surveyed_at, source),
            ).fetchall()
            carried = dict(prior[0]) if prior else {}
            if prior:
                merged = True
                conn.execute(
                    "DELETE FROM database_surveys "
                    "WHERE database_slug = ? AND surveyed_at = ? AND source = ?",
                    (slug, surveyed_at, source),
                )
            conn.execute(
                """INSERT INTO database_surveys
                   (database_slug, surveyed_at, egeria_report_guid, schema_count,
                    table_count, column_count, survey_data, source, surveyed_as,
                    published_at, invalid_at, invalid_reason)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (slug, surveyed_at,
                 egeria_report_guid or carried.get("egeria_report_guid") or "",
                 schema_count, table_count, column_count,
                 json.dumps(survey_data), source, surveyed_as or "",
                 carried.get("published_at"), carried.get("invalid_at"),
                 carried.get("invalid_reason") or ""),
            )
            # Keep the databases row in sync so API responses reflect current counts
            conn.execute(
                """UPDATE databases
                   SET schema_count=?, table_count=?, column_count=?,
                       last_surveyed_at=?
                   WHERE slug=?""",
                (schema_count, table_count, column_count, surveyed_at, slug),
            )
        if merged:
            # The signature moves for other processes (the row id changes);
            # this instance simply drops its own copy too.
            self._database_surveys_cache.pop(slug, None)
        # No manual cache pop needed here (2026-09-29 hardening) — see
        # `remove_database`'s comment and `get_database_surveys`'s
        # docstring: the freshness-keyed cache detects this insert on its
        # own, from any instance.
        # Materialise the structured detail rows from the same blob, so a
        # survey run today is queryable without waiting for a back-fill
        # (design §5.7). Done here rather than in each surveyor because every
        # database survey path — local, hybrid and the Egeria-adaptive
        # handler — already funnels through this one method, so one seam
        # covers all three and no surveyor has to remember.
        #
        # Deliberately not fatal: a conversion bug must not cost the survey
        # result that was just recorded above. The blob is still the raw
        # record, so a failure here is recoverable by re-running the back-fill
        # script — but it is logged loudly rather than swallowed, because a
        # silently empty detail table is exactly the absence this design is
        # trying to stop rendering as "nothing found".
        try:
            from resource_explorer.surveyors.result_materializer import (
                backfill_database_survey,
            )
            backfill_database_survey(self, slug, surveyed_at, survey_data, source=source,
                                     merge=merged)
        except Exception as exc:
            log.warning(
                "Structured detail rows not written for database %s @ %s (%s): %s. "
                "The survey_data blob was stored; re-run "
                "scripts/backfill_structured_tables.py to recover the rows.",
                slug, surveyed_at, source, exc,
            )

    def _database_surveys_freshness(self, slug: str) -> tuple:
        """A cheap freshness signature for `slug`'s stored surveys.

        `(max(surveyed_at), count(*))` rather than just a row count: a
        row count alone cannot distinguish "the newest survey got replaced"
        from "nothing changed" when the total stays the same (it can't —
        `record_database_survey` only ever inserts, never updates or
        deletes, but `remove_database` deletes and a future write path
        could too), and `max(surveyed_at)` alone cannot distinguish
        "unchanged" from "a row was added/removed elsewhere with an older
        timestamp" (backfills, imports). The pair is the smallest signature
        that is wrong only if two writes land with an identical
        `(max(surveyed_at), count)` pair, which `record_database_survey`'s
        own `datetime.utcnow().isoformat()` (microsecond precision) makes
        vanishingly unlikely for two real writes.

        Measured directly against Postgres on a 57-row/61MB survey history
        (the same fixture `PER-REQUEST-SERVER-LATENCY-IMPLEMENTED.md`
        profiled): 0.4-1.2ms — negligible next to the ~500-600ms full fetch
        it guards, so paying it on every `get_database_surveys` call (cache
        hit or miss) does not reintroduce the latency problem this cache
        exists to fix.
        """
        with self._conn() as conn:
            row = conn.execute(
                "SELECT max(surveyed_at), count(*), max(id) FROM database_surveys "
                "WHERE database_slug = ? AND invalid_at IS NULL",
                (slug,),
            ).fetchone()
        # `max(id)` (Brief D): a scan's later steps merge into its row by
        # replacing it, which keeps `(max(surveyed_at), count)` identical.
        return (row[0], row[1], row[2]) if row else (None, 0, None)

    def get_database_surveys(self, slug: str, include_invalid: bool = False,
                             with_survey_data: bool = True) -> list[dict]:
        """Return all survey records for a database, newest first.

        Rows marked invalid (`invalid_at IS NOT NULL` — see
        `mark_database_survey_invalid`) are excluded unless
        `include_invalid=True`, which bypasses the cache.

        Cached per-instance, keyed on a freshness signature (2026-09-29,
        PER-REQUEST-SERVER-LATENCY-IMPLEMENTED.md; hardened
        2026-09-29 against cross-instance/cross-process staleness — see that
        doc's "Registry cache staleness" addendum): this fetches every
        historical survey's full `survey_data` blob — for
        `laz_local_adventureworks`, 57 rows totalling ~61MB — and callers
        that legitimately re-read the same slug more than once within one
        `ProjectRegistry` instance's lifetime (e.g.
        `prerequisite_resolver.resolve()`'s per-step loop, via
        `credential_capability.stored_probe`, re-checking a database's
        `credential_capability` probe for each of a survey run's
        `requires_context` steps) would otherwise pay the full ~500-600ms
        fetch again on every repeat read — measured directly: 6 back-to-back
        uncached reads of the same slug cost ~3.4s versus ~0ms for cached
        repeats.

        The cache entry is `(freshness_signature, result)`, not just
        `result` — see `_database_surveys_freshness`'s docstring for why a
        `(max(surveyed_at), count(*))` pair, and why that check (0.4-1.2ms)
        is cheap enough to pay unconditionally. This is what makes the
        cache self-invalidating rather than only correct for writes that
        happen to go through THIS SAME instance: a stale entry is detected
        and refetched the moment its freshness signature no longer matches
        the table, no matter which `ProjectRegistry` instance or process
        wrote the newer row. The query and its "search every stored survey"
        semantics are otherwise unchanged.
        """
        slug = self._normalize_slug(slug)
        if include_invalid:
            # `with_survey_data=False` (the history table, G3 / PI-037) leaves the
            # blob out of the SELECT: a database with 57 surveys holds ~61MB of it,
            # and a table of dates and counts needs none of it.
            blob = "survey_data, " if with_survey_data else ""
            with self._conn() as conn:
                rows = conn.execute(
                    f"""SELECT database_slug, surveyed_at, egeria_report_guid,
                              schema_count, table_count, column_count, {blob}source,
                              surveyed_as, invalid_at, invalid_reason, published_at
                       FROM database_surveys
                       WHERE database_slug = ?
                       ORDER BY surveyed_at DESC""",
                    (slug,),
                ).fetchall()
            return [dict(r) for r in rows]
        freshness = self._database_surveys_freshness(slug)
        cached = self._database_surveys_cache.get(slug)
        if cached is not None and cached[0] == freshness:
            return cached[1]
        with self._conn() as conn:
            rows = conn.execute(
                """SELECT database_slug, surveyed_at, egeria_report_guid,
                          schema_count, table_count, column_count, survey_data, source,
                          surveyed_as, published_at
                   FROM database_surveys
                   WHERE database_slug = ? AND invalid_at IS NULL
                   ORDER BY surveyed_at DESC""",
                (slug,),
            ).fetchall()
        result = [dict(r) for r in rows]
        self._database_surveys_cache[slug] = (freshness, result)
        return result

    def get_latest_database_survey(self, slug: str) -> dict | None:
        """Return the most recent survey record for a database, or None.

        A dedicated `LIMIT 1` query as of 2026-09-29
        (PER-REQUEST-SERVER-LATENCY-IMPLEMENTED.md) —
        this used to delegate to `get_database_surveys` and take `[0]`,
        which fetches (and JSON-decodes) `survey_data` for EVERY historical
        survey of this database, not just the one actually used. Profiled
        directly: for `laz_local_adventureworks` (57 accumulated survey
        rows, ~61MB of `survey_data` combined) a single board's
        `build_survey_results` calls this method 5 times via
        `_credential_capability_results`/`_credential_scope_status`, each
        paying the full 57-row/61MB fetch — 1.85s of a 1.94s total board
        read, ~95%, per `cProfile`. `get_database_surveys` itself is left
        untouched: several real callers (survey-history views, trend
        stats) genuinely want every row, so this is a second, narrower
        query for the one caller that only ever wanted the first.
        """
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            rows = conn.execute(
                """SELECT database_slug, surveyed_at, egeria_report_guid,
                          schema_count, table_count, column_count, survey_data, source,
                          surveyed_as
                   FROM database_surveys
                   WHERE database_slug = ? AND invalid_at IS NULL
                   ORDER BY surveyed_at DESC
                   LIMIT 1""",
                (slug,),
            ).fetchall()
        return dict(rows[0]) if rows else None

    # ── Catalogue scope storage (append-only; see the DDL for the shape) ──

    def append_catalogue_scope_event(self, slug: str, *, node_kind: str, author: str,
                                     schema_name: str = "", table_name: str = "",
                                     choice: str = "", action: str = "set",
                                     source: str = "person", proposal_rule: str = "",
                                     proposal_choice: str = "", reason: str = "",
                                     measured_at: str = "", measured: dict | None = None,
                                     changed_at: str | None = None) -> None:
        """Append one scope change. Never updates or removes a row."""
        slug = self._normalize_slug(slug)
        if not author:
            raise ValueError("a catalog scope change needs an author")
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO catalogue_scope_events
                   (database_slug, node_kind, schema_name, table_name, choice, action,
                    source, proposal_rule, proposal_choice, reason, measured_at,
                    measured_json, author, changed_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (slug, node_kind, schema_name or "", table_name or "", choice or "", action,
                 source, proposal_rule, proposal_choice, reason, measured_at or "",
                 json.dumps(measured or {}), author,
                 changed_at or datetime.utcnow().isoformat()),
            )

    def list_catalogue_scope_events(self, slug: str) -> list[dict]:
        """Every scope change for a database, oldest first."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            rows = conn.execute(
                """SELECT id, database_slug, node_kind, schema_name, table_name, choice,
                          action, source, proposal_rule, proposal_choice, reason,
                          measured_at, measured_json, author, changed_at
                   FROM catalogue_scope_events WHERE database_slug = ? ORDER BY id""",
                (slug,),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["measured"] = json.loads(d.pop("measured_json") or "{}")
            except (ValueError, TypeError):
                d["measured"] = {}
            out.append(d)
        return out

    # ── Catalogue commit proofs (append-only; see the DDL for the shape) ──

    def append_catalogue_commit_proof(self, slug: str, *, proof: str, node_kind: str = "schema",
                                      schema_name: str = "", table_name: str = "",
                                      curation_id: str = "", element_guid: str = "",
                                      target_guid: str = "", qualified_name: str = "",
                                      outbox_id: int | None = None, detail: dict | None = None,
                                      recorded_by: str = "", read_at: str | None = None) -> int:
        """Append one read-back observation. Never updates or removes a row."""
        slug = self._normalize_slug(slug)
        if not proof:
            raise ValueError("a commit proof row needs a proof kind")
        with self._conn() as conn:
            cur = conn.execute(
                """INSERT INTO catalogue_commit_proofs
                   (database_slug, curation_id, node_kind, schema_name, table_name, proof,
                    element_guid, target_guid, qualified_name, outbox_id, detail_json,
                    recorded_by, read_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (slug, curation_id or "", node_kind, schema_name or "", table_name or "", proof,
                 element_guid or "", target_guid or "", qualified_name or "", outbox_id,
                 json.dumps(detail or {}), recorded_by or "",
                 read_at or datetime.utcnow().isoformat()),
            )
            row_id = getattr(cur, "lastrowid", None)
            if row_id is None:
                row_id = conn.execute(
                    "SELECT MAX(id) AS id FROM catalogue_commit_proofs WHERE database_slug = ?",
                    (slug,)).fetchone()["id"]
        return int(row_id)

    def list_catalogue_commit_proofs(self, slug: str) -> list[dict]:
        """Every commit proof row for a database, oldest first."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            rows = conn.execute(
                """SELECT id, database_slug, curation_id, node_kind, schema_name, table_name,
                          proof, element_guid, target_guid, qualified_name, outbox_id,
                          detail_json, recorded_by, read_at
                   FROM catalogue_commit_proofs WHERE database_slug = ? ORDER BY id""",
                (slug,),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["detail"] = json.loads(d.pop("detail_json") or "{}")
            except (ValueError, TypeError):
                d["detail"] = {}
            out.append(d)
        return out

    def get_egeria_reset_at(self, slug: str) -> str:
        """When Egeria was last reset, for this resource: the newer of the newest `egeria_reset` marker's
        `read_at` (the reset time, not the time the marker was written) and the latest recorded reset in
        `egeria_resets` (`latest_egeria_reset_at`, which applies to every resource), or '' when there is neither.
        Two small reads, so list routes can afford it per resource."""
        slug = self._normalize_slug(slug)
        from resource_explorer.catalogue_commit import _ts
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT read_at FROM catalogue_commit_proofs "
                "WHERE database_slug = ? AND proof = 'egeria_reset'", (slug,)).fetchall()
        # the newest by PARSED time (not MAX() over text, which orders 'Z', '+00:00' and spaces wrongly)
        marks = [r["read_at"] or "" for r in rows] + [self.latest_egeria_reset_at() or ""]
        return max(marks, key=_ts, default="")

    # ── the record of Egeria resets (EGERIA_RESETS_DDL) ──────────────────────

    def _egeria_reset_rows(self) -> list[dict]:
        """Every `egeria_resets` row that still counts: a row named by a later row's `supersedes #<id>` note
        (`record_egeria_reset(supersedes=...)`, the correction of a mistyped reset) is left out."""
        with self._conn() as conn:
            rows = [dict(r) for r in conn.execute("SELECT id, reset_at, note FROM egeria_resets").fetchall()]
        gone = {int(m.group(1)) for r in rows if (m := _SUPERSEDES_NOTE.match(r.get("note") or ""))}
        return [r for r in rows if int(r["id"]) not in gone]

    def latest_egeria_reset_at(self) -> str | None:
        """The latest recorded reset of Egeria's metadata database (`egeria_resets.reset_at`, the newest by
        PARSED time among the rows not superseded by a correction), or None when no reset was ever recorded: then
        every status derivation behaves as before."""
        from resource_explorer.catalogue_commit import _known, _ts

        known = [r["reset_at"] for r in self._egeria_reset_rows() if _known(r["reset_at"])]
        return max(known, key=_ts) if known else None

    def record_egeria_reset(self, *, reset_at: str, old_platform_digest: str = "", new_platform_digest: str = "",
                            old_commit: str = "", new_commit: str = "", recorded_by: str = "", note: str = "",
                            supersedes: int | None = None, now: datetime | None = None) -> int:
        """Append ONE reset row (the coordinator, once per reset). `reset_at` is stored normalised to UTC
        ('YYYY-MM-DDTHH:MM:SSZ'). Refuses (ValueError, nothing written) a time that does not parse, a bare date, a
        time with no `Z` or explicit UTC offset (a naive time would be read as UTC silently), one in the future,
        and one that is not newer than the latest recorded reset (an out-of-order or repeated record).

        `supersedes` corrects a mistyped reset: the new row's `note` starts "supersedes #<id>", the named row
        stops counting (`_egeria_reset_rows`), and the order check runs against the rows that are left, so the
        correction may be earlier or later than the row it replaces. The named row must exist and still count.
        Append-only: no row is ever updated. Returns the new row's id."""
        from resource_explorer.catalogue_commit import _known, _ts

        text = str(reset_at or "").strip()
        if not _RESET_AT_WITH_ZONE.match(text):
            raise ValueError(f"reset_at {reset_at!r} needs a date, a time and Z or an explicit offset "
                             "(e.g. 2026-10-24T09:00Z or 2026-10-24T05:00-04:00)")
        if not _known(text):
            raise ValueError(f"reset_at {reset_at!r} is not a time")
        if _SUPERSEDES_NOTE.match(note or ""):
            raise ValueError("a note starting 'supersedes #' is written only by --supersedes")
        at = _ts(text)
        ref = (now or datetime.now(timezone.utc))
        ref = ref.astimezone(timezone.utc).replace(tzinfo=None) if ref.tzinfo else ref
        if at > ref.isoformat(timespec="seconds"):
            raise ValueError(f"reset_at {at}Z is in the future (now {ref.isoformat(timespec='seconds')}Z)")
        rows = self._egeria_reset_rows()
        if supersedes is not None:
            if not any(int(r["id"]) == int(supersedes) for r in rows):
                raise ValueError(f"row {supersedes} is not a recorded reset that still counts")
            rows = [r for r in rows if int(r["id"]) != int(supersedes)]
            note = f"supersedes #{int(supersedes)}" + (f" · {note}" if note else "")
        known = [r["reset_at"] for r in rows if _known(r["reset_at"])]
        latest = max(known, key=_ts) if known else None
        if latest is not None and at <= _ts(latest):
            raise ValueError(f"reset_at {at}Z is not newer than the latest recorded reset {_ts(latest)}Z")
        with self._conn() as conn:
            row = conn.execute(
                "INSERT INTO egeria_resets (reset_at, old_platform_digest, new_platform_digest, old_commit, "
                "new_commit, recorded_by, note) VALUES (?, ?, ?, ?, ?, ?, ?) RETURNING id",
                (f"{at}Z", old_platform_digest or "", new_platform_digest or "", old_commit or "", new_commit or "",
                 recorded_by or "", note or "")).fetchone()
        return int(row["id"])

    def list_catalogue_outbox_rows(self, slug: str) -> list[dict]:
        """The outbox rows a catalogue commit queued for one database, oldest first.

        Read straight from egeria_outbox so a "queued" or "failed" word on the
        scope tree is the row's own status, never a flag kept beside it."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            rows = conn.execute(
                """SELECT id, run_id, element_kind, qualified_name, payload_json, status,
                          attempts, last_error, egeria_guid, created_at, completed_at
                   FROM egeria_outbox
                   WHERE entity_type = 'database' AND entity_slug = ?
                     AND element_kind IN ('catalogue_schema_attach', 'catalogue_schema_leave_out')
                   ORDER BY id""",
                (slug,),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["payload"] = json.loads(d.pop("payload_json") or "{}")
            except (ValueError, TypeError):
                d["payload"] = {}
            out.append(d)
        return out

    def append_catalogue_scope_baseline(self, slug: str, *, baseline: dict, survey_at: str,
                                        author: str, kind: str = "first",
                                        declared_at: str | None = None) -> None:
        slug = self._normalize_slug(slug)
        if not author:
            raise ValueError("a catalog scope declaration needs an author")
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO catalogue_scope_baselines
                   (database_slug, kind, baseline_json, survey_at, declared_by, declared_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (slug, kind, json.dumps(baseline), survey_at or "", author,
                 declared_at or datetime.utcnow().isoformat()),
            )

    def list_catalogue_scope_baselines(self, slug: str) -> list[dict]:
        """Every declaration baseline for a database, oldest first."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            rows = conn.execute(
                """SELECT id, database_slug, kind, baseline_json, survey_at,
                          declared_by, declared_at
                   FROM catalogue_scope_baselines WHERE database_slug = ? ORDER BY id""",
                (slug,),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["baseline"] = json.loads(d.pop("baseline_json") or "{}")
            except (ValueError, TypeError):
                d["baseline"] = {}
            out.append(d)
        return out

    def latest_measured_database_survey(self, slug: str) -> dict | None:
        """Newest row of `slug` that `is_measured_survey` accepts, or None.

        Newest-first over the valid rows: a newer empty/egeria-published row
        never hides an older real measurement.
        """
        for row in self.get_database_surveys(slug) or []:
            if is_measured_survey(row):
                return row
        return None

    def mark_database_survey_invalid(self, slug: str, surveyed_at: str, source: str,
                                     reason: str) -> int:
        """Soft-mark one survey row invalid (never deletes). Returns rows marked.

        Idempotent: an already-marked row is left alone. Re-syncs the
        `databases` summary counts/last_surveyed_at to the newest valid row,
        because `record_database_survey` copied the false values there.
        """
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE database_surveys SET invalid_at = ?, invalid_reason = ? "
                "WHERE database_slug = ? AND surveyed_at = ? AND source = ? "
                "AND invalid_at IS NULL",
                (datetime.utcnow().isoformat(), reason, slug, surveyed_at, source),
            )
            n = cur.rowcount or 0
        if n:
            self.resync_database_summary_from_surveys(slug)
        return n

    def resync_database_summary_from_surveys(self, slug: str) -> None:
        """Point the `databases` row's counts/last_surveyed_at at the newest
        valid survey (or clear them if none is left)."""
        slug = self._normalize_slug(slug)
        latest = self.get_latest_database_survey(slug)
        with self._conn() as conn:
            if latest:
                conn.execute(
                    "UPDATE databases SET schema_count=?, table_count=?, column_count=?, "
                    "last_surveyed_at=? WHERE slug=?",
                    (latest["schema_count"], latest["table_count"],
                     latest["column_count"], latest["surveyed_at"], slug),
                )
            else:
                conn.execute(
                    "UPDATE databases SET schema_count=0, table_count=0, column_count=0, "
                    "last_surveyed_at=NULL WHERE slug=?", (slug,))

    def find_false_zero_database_surveys(self) -> list[dict]:
        """Every not-yet-marked row showing the false-zero damage, ANY slug.

        Keyed on the damage itself (source is a publish source AND empty
        schema_info), not on a slug or a timestamp.
        """
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT database_slug, surveyed_at, source, egeria_report_guid, survey_data "
                "FROM database_surveys WHERE invalid_at IS NULL AND source = ? "
                "ORDER BY database_slug, surveyed_at",
                ("egeria-published",),
            ).fetchall()
        return [dict(r) for r in rows if is_false_zero_survey(dict(r))]

    def record_database_survey_published(self, slug: str, surveyed_at: str,
                                         report_guid: str) -> int:
        """Record a publish OUTCOME on the measured row it published.

        A publish measures nothing, so it never inserts a survey row; it
        stamps `published_at` and `egeria_report_guid` on the existing
        measured row identified by (slug, surveyed_at). Never touches a
        publish-sourced row. Returns rows updated (0 = no such measured row).
        """
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE database_surveys SET published_at = ?, egeria_report_guid = ? "
                "WHERE database_slug = ? AND surveyed_at = ? AND source <> ? "
                "AND invalid_at IS NULL",
                (datetime.utcnow().isoformat(), report_guid or "", slug, surveyed_at,
                 "egeria-published"),
            )
            n = cur.rowcount or 0
        # The freshness signature (max(surveyed_at), count) does not move on
        # an UPDATE, so drop this instance's cached list explicitly.
        self._database_surveys_cache.pop(slug, None)
        return n

    def find_latest_database_survey_with_key(self, slug: str, key: str) -> dict | None:
        """The most recent stored survey for `slug` whose `survey_data` JSON
        has a truthy top-level `key`, or None if none do.

        The query-pushed-to-Postgres version of "search every stored survey
        newest-first for one that has X" — `_credential_capability_results`'s
        own deliberate pattern (`surveyors/database/survey_definition_adapter.py`),
        kept correct by `tests/test_schema_inventory_headline.py`'s
        `test_credential_totals_from_an_older_survey_still_show_when_the_latest_run_omits_the_probe`
        (the 2026-09-26 fix this exists not to regress). Added 2026-09-29
        round 2 (PER-REQUEST-SERVER-LATENCY-ROUND-2-IMPLEMENTED.md)
        after the round-1 per-instance cache (`get_database_surveys`'s
        docstring) removed the *redundant* repeat fetches within one board
        read but left the one real fetch — 688-905ms on a 57-row/61MB
        history — as the dominant remaining cost.

        On Postgres this uses `jsonb_exists(survey_data::jsonb, %s)` as a
        WHERE filter with `LIMIT 1`, pushing the scan into Postgres instead
        of transferring every historical blob to filter in Python (measured
        directly: ~300-500ms vs ~700-900ms). Deliberately NOT the `?`
        operator: `PostgresCursorWrapper._translate_sql` does a blind
        `sql.replace('?', '%s')` for this codebase's `?`-as-bind-placeholder
        convention, which would corrupt a literal `?` operator in the SQL
        text itself — `jsonb_exists(...)` is the operator's function form
        and uses no `?` character at all, sidestepping that collision
        entirely rather than working around it.

        Every write to `database_surveys` goes through `record_database_
        survey`'s `json.dumps`, so the `::jsonb` cast is safe by
        construction — there is no other write path (verified: `grep -n
        "INSERT INTO database_surveys" resource_explorer/registry.py`
        finds exactly one). Even so, this can never be LESS correct than
        the linear scan it replaces: the fast path's single candidate is
        verified truthy in Python before being trusted, and both a query
        error and a falsy/missing candidate fall through to the same
        newest-first Python loop over `get_database_surveys` that
        `_credential_capability_results` used before this method existed —
        so SQLite (no native jsonb) and any registry stub that only
        implements `get_database_surveys` (e.g. tests' `_FakeRegistry`)
        both keep working unchanged via that fallback.

        Cached per-instance, per `(slug, key)` — a single board read calls
        this up to 5 times (`_credential_capability_results` has that many
        distinct call sites: `_schema_inventory_results`, `_schema_
        inventory_headline`, `_schema_inventory_container_rows`, and
        `_credential_scope_status`'s own two callers), each paying the full
        query without it. Deliberately a SEPARATE cache attribute from
        `get_database_surveys`'s own (`_database_surveys_cache`) — lazily
        created here via `self.__dict__.setdefault(...)` rather than a line
        in `__init__`, and with no write-path invalidation hook in
        `record_database_survey` — both to avoid touching either of those
        while a separate, concurrent fix addresses THAT cache's staleness
        for the long-lived-registry holders (`run_queue.py`, `egeria_
        resync.py`). Confirmed safe on its own terms, not just by avoidance:
        `grep` finds neither file calling into this method, `_credential_
        capability_results`, or any of its board-reader callers at all —
        every real caller is a request handler that constructs a fresh
        `ProjectRegistry()` per request, so this cache's worst case is
        "possibly stale for the remainder of one HTTP request that both
        reads and writes the same database's surveys," not the
        cross-process/long-lived staleness the other fix addresses.
        """
        slug = self._normalize_slug(slug)
        cache = self.__dict__.setdefault("_survey_with_key_cache", {})
        cache_key = (slug, key)
        if cache_key in cache:
            return cache[cache_key]
        result = self._find_latest_database_survey_with_key_uncached(slug, key)
        cache[cache_key] = result
        return result

    def _find_latest_database_survey_with_key_uncached(self, slug: str, key: str) -> dict | None:
        if self.database_url.startswith("postgresql"):
            import psycopg2
            import sqlalchemy.exc

            try:
                with self._conn() as conn:
                    rows = conn.execute(
                        """SELECT database_slug, surveyed_at, egeria_report_guid,
                                  schema_count, table_count, column_count, survey_data, source,
                                  surveyed_as
                           FROM database_surveys
                           WHERE database_slug = ? AND invalid_at IS NULL
                             AND jsonb_exists(survey_data::jsonb, ?)
                           ORDER BY surveyed_at DESC
                           LIMIT 1""",
                        (slug, key),
                    ).fetchall()
                if rows:
                    candidate = dict(rows[0])
                    try:
                        survey_data = json.loads(candidate.get("survey_data") or "{}")
                    except (ValueError, TypeError):
                        survey_data = None
                    if survey_data and survey_data.get(key):
                        return candidate
                    # Candidate had the key but a falsy value (e.g. `{}`) —
                    # extremely unlikely in practice (the surveyor either
                    # omits the key or writes a real reading) but fall
                    # through to the exhaustive scan rather than assume.
            except (psycopg2.Error, sqlalchemy.exc.SQLAlchemyError):
                # Narrowed from a bare `except Exception` (test_no_silent_
                # success.py's ratchet correctly flagged the broad form as
                # a new silent-success site) to exactly the DB-layer errors
                # this fallback exists for: `psycopg2.Error` for a query
                # that fails once it reaches Postgres (a genuinely
                # malformed `survey_data` cast — expected to be rare, every
                # write goes through `record_database_survey`'s
                # `json.dumps`, so the cast is safe by construction, see
                # this method's own docstring) and `sqlalchemy.exc.
                # SQLAlchemyError` for a connection-acquisition failure
                # (`self._conn()`'s `raw_connection()` checkout, which can
                # raise SQLAlchemy's own wrapper types rather than a bare
                # psycopg2 error on a pool/pre_ping failure). A bug in
                # unrelated Python code above (a `TypeError`/`AttributeError`
                # from a caller mistake) must still raise and be visible,
                # not be silently absorbed into "fall back to the slow path
                # and carry on".
                logging.getLogger(__name__).warning(
                    "find_latest_database_survey_with_key: fast path failed "
                    "for %s/%s, falling back to a full scan", slug, key,
                    exc_info=True,
                )
        for survey in self.get_database_surveys(slug) or []:
            try:
                survey_data = json.loads(survey.get("survey_data") or "{}")
            except (ValueError, TypeError):
                continue
            if survey_data.get(key):
                return survey
        return None

    # ── structured DB/FS detail rows (design §5.7, §6) ────────────────────────
    #
    # One generic writer and one generic reader, rather than ten near-identical
    # pairs. The tables differ only in their columns and their slug column, and
    # both of those are derived from the DDL above, so adding a column to a
    # CREATE TABLE is enough — there is no second list to keep in step. That
    # matters here because these ten tables were written at once and would
    # otherwise drift silently the first time one of them gained a column.

    def write_detail_rows(
        self,
        table: str,
        slug: str,
        surveyed_at: str,
        source: str = SOURCE_LOCAL,
        rows: list[dict] | None = None,
        *,
        state: str = STATE_MEASURED,
        coverage_section: str | None = None,
        coverage_state: str | None = None,
        coverage_detail: str = "",
    ) -> int:
        """Replace this (slug, surveyed_at, source)'s rows in `table`.

        Returns the number of rows written. Replace rather than append, so
        re-materialising the same survey report is idempotent — a native
        survey that is read back twice must not double its rows.

        `coverage_section`, when given, also records a coverage
        row. Pass it for every section a survey *attempted*, including the ones
        that came back empty: an empty section with no coverage row is
        indistinguishable from a section the survey never looked at, which is
        exactly the collapse `STATE_*` exists to prevent. When
        `coverage_state` is omitted it is inferred as STATE_MEASURED for a
        non-empty result and STATE_EMPTY for an empty one — an inference that
        is only correct because the caller has asserted, by passing
        `coverage_section` at all, that the attempt was made.
        """
        if table not in _DETAIL_TABLE_SPECS:
            raise ValueError(
                f"{table!r} is not a structured detail table; known: "
                f"{sorted(_DETAIL_TABLE_SPECS)}"
            )
        spec = _DETAIL_TABLE_SPECS[table]
        slug = self._normalize_slug(slug)
        rows = rows or []

        with self._conn() as conn:
            conn.execute(
                f"DELETE FROM {table} WHERE {spec.slug_column} = ? "
                f"AND surveyed_at = ? AND source = ?",
                (slug, surveyed_at, source),
            )
            if rows:
                payload = []
                for row in rows:
                    values = [slug, surveyed_at, source]
                    for col in spec.value_columns:
                        if col == "state":
                            values.append(row.get("state", state))
                        else:
                            values.append(_detail_value(row.get(col)))
                    payload.append(tuple(values))
                placeholders = ", ".join("?" for _ in spec.insert_columns)
                conn.executemany(
                    f"INSERT INTO {table} ({', '.join(spec.insert_columns)}) "
                    f"VALUES ({placeholders})",
                    payload,
                )

        if coverage_section is not None:
            if coverage_state is None:
                coverage_state = STATE_MEASURED if rows else STATE_EMPTY
            self.record_section_coverage(
                resource_type=spec.resource_type,
                slug=slug,
                surveyed_at=surveyed_at,
                source=source,
                section=coverage_section,
                state=coverage_state,
                row_count=len(rows),
                detail=coverage_detail,
            )
        return len(rows)

    def query_detail_rows(
        self,
        table: str,
        slug: str,
        surveyed_at: str | None = None,
        source: str | None = None,
    ) -> list[dict]:
        """Rows from `table` for a slug.

        With no `surveyed_at`, returns the most recent run's rows — and
        `source` narrows *which* run that is, so a caller asking for the
        latest native run does not get a later local one. With neither, the
        latest run of any source wins, which is the "what do we currently
        know" question the UI asks.
        """
        if table not in _DETAIL_TABLE_SPECS:
            raise ValueError(f"{table!r} is not a structured detail table")
        spec = _DETAIL_TABLE_SPECS[table]
        slug = self._normalize_slug(slug)

        where = [f"{spec.slug_column} = ?"]
        params: list = [slug]
        if source is not None:
            where.append("source = ?")
            params.append(source)
        if surveyed_at is None:
            with self._conn() as conn:
                row = conn.execute(
                    f"SELECT MAX(surveyed_at) AS latest FROM {table} "
                    f"WHERE {' AND '.join(where)}",
                    tuple(params),
                ).fetchone()
            surveyed_at = (dict(row).get("latest") if row else None) or None
            if surveyed_at is None:
                return []
        where.append("surveyed_at = ?")
        params.append(surveyed_at)

        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM {table} WHERE {' AND '.join(where)} "
                f"ORDER BY {spec.order_by}",
                tuple(params),
            ).fetchall()
        return [_decode_detail_row(dict(r)) for r in rows]

    def find_latest_detail_surveyed_at(
        self, table: str, slug: str, *, source: str | None = None,
        require_any_non_null: tuple[str, ...] | None = None,
    ) -> str | None:
        """`MAX(surveyed_at)` for `table`/`slug` [/`source`], one query —
        the set-based replacement for "walk survey history newest-first,
        calling `query_detail_rows` for each candidate until one comes back
        non-empty" (`db_derived.py`'s `_resolve_table_surveyed_at`, before
        2026-09-29 round 3, PER-REQUEST-SERVER-LATENCY-ROUND-3-IMPLEMENTED.md).

        Provably equivalent to that walk, not just usually faster: the only
        `surveyed_at` values that can ever appear as a row in `table` are
        ones some run actually wrote there, so `MAX(surveyed_at)` computed
        directly on `table` can never return a value the walk would have
        skipped for being absent — the walk's entire purpose (skip a run
        that touched a DIFFERENT table but not this one) is already what
        aggregating over `table`'s own rows does, for free, by construction.

        `require_any_non_null`, when given, additionally requires at least
        one of the named columns be non-NULL on the winning row — the
        `database_table_activity`-specific case where a row can exist for a
        `surveyed_at` (the step ran) with every counter NULL (nothing was
        actually measured, e.g. `pg_stat_user_tables` had nothing), which
        must not count as "this run has the answer" either
        (`_has_measured_counter`'s own docstring). This is the one piece
        the walk needed real per-row inspection for, still expressed as one
        query (an `OR ... IS NOT NULL` predicate) rather than N.
        """
        if table not in _DETAIL_TABLE_SPECS:
            raise ValueError(
                f"{table!r} is not a structured detail table — expected one of "
                f"{sorted(_DETAIL_TABLE_SPECS)}"
            )
        spec = _DETAIL_TABLE_SPECS[table]
        slug = self._normalize_slug(slug)
        where = [f"{spec.slug_column} = ?"]
        params: list = [slug]
        if source is not None:
            where.append("source = ?")
            params.append(source)
        if require_any_non_null:
            clause = " OR ".join(f"{col} IS NOT NULL" for col in require_any_non_null)
            where.append(f"({clause})")
        with self._conn() as conn:
            row = conn.execute(
                f"SELECT MAX(surveyed_at) AS latest FROM {table} WHERE {' AND '.join(where)}",
                tuple(params),
            ).fetchone()
        return (dict(row).get("latest") if row else None) or None

    def record_section_coverage(
        self,
        resource_type: str,
        slug: str,
        surveyed_at: str,
        section: str,
        state: str,
        source: str = SOURCE_LOCAL,
        row_count: int | None = None,
        detail: str = "",
    ) -> None:
        """Record that a survey run did (or could not) measure one section.

        This is the row that lets a consumer tell "no grants exist" from "we
        never read pg_roles" from "the survey user could not". Without it the
        only evidence is an empty table, which says all three at once.
        """
        table, slug_column = self._coverage_table(resource_type)
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            conn.execute(
                f"""INSERT INTO {table}
                   ({slug_column}, surveyed_at, source, section,
                    state, row_count, detail)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT({slug_column}, surveyed_at, source, section)
                   DO UPDATE SET state=excluded.state,
                                 row_count=excluded.row_count,
                                 detail=excluded.detail""",
                (slug, surveyed_at, source, section, state, row_count, detail),
            )

    @staticmethod
    def _coverage_table(resource_type: str) -> tuple[str, str]:
        try:
            return _COVERAGE_TABLES[resource_type]
        except KeyError:
            raise ValueError(
                f"no coverage table for resource type {resource_type!r}; "
                f"known: {sorted(_COVERAGE_TABLES)}"
            ) from None

    def get_section_coverage(
        self,
        resource_type: str,
        slug: str,
        surveyed_at: str | None = None,
        source: str | None = None,
    ) -> dict[str, dict]:
        """Coverage rows for a run, keyed by section name.

        A section absent from this mapping was never recorded at all, which is
        weaker than STATE_NOT_MEASURED: it means nothing claimed to have
        tried. Callers should render that as unknown, not as none.
        """
        table, slug_column = self._coverage_table(resource_type)
        slug = self._normalize_slug(slug)
        where = [f"{slug_column} = ?"]
        params: list = [slug]
        if source is not None:
            where.append("source = ?")
            params.append(source)
        if surveyed_at is None:
            with self._conn() as conn:
                row = conn.execute(
                    f"SELECT MAX(surveyed_at) AS latest FROM {table} "
                    f"WHERE {' AND '.join(where)}",
                    tuple(params),
                ).fetchone()
            surveyed_at = (dict(row).get("latest") if row else None) or None
            if surveyed_at is None:
                return {}
        where.append("surveyed_at = ?")
        params.append(surveyed_at)
        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM {table} WHERE {' AND '.join(where)}",
                tuple(params),
            ).fetchall()
        return {dict(r)["section"]: dict(r) for r in rows}

    def get_detail_run_timestamps(
        self, table: str, slug: str, source: str | None = None
    ) -> list[str]:
        """Distinct `surveyed_at` values present in `table`, newest first.

        The seam the diff and trend consumers need: "which runs do I have
        structured rows for", which is not the same as which rows
        `database_surveys` has, since a run that predates these tables has a
        blob and no rows until the back-fill runs.
        """
        if table not in _DETAIL_TABLE_SPECS:
            raise ValueError(f"{table!r} is not a structured detail table")
        spec = _DETAIL_TABLE_SPECS[table]
        slug = self._normalize_slug(slug)
        where = [f"{spec.slug_column} = ?"]
        params: list = [slug]
        if source is not None:
            where.append("source = ?")
            params.append(source)
        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT DISTINCT surveyed_at FROM {table} "
                f"WHERE {' AND '.join(where)} ORDER BY surveyed_at DESC",
                tuple(params),
            ).fetchall()
        return [dict(r)["surveyed_at"] for r in rows]

    def database_exists(self, slug: str) -> bool:
        """Check if a database entity exists."""
        return self.get_database(slug, allow_unreadable=True) is not None

    def _row_to_database(self, row: sqlite3.Row) -> DatabaseEntity:
        """Convert a database row to a DatabaseEntity dataclass.

        Decrypts `db_password` (`credential_crypto.decrypt_db_password`) so
        every caller of `get_database`/`list_databases`/etc. sees plaintext,
        exactly as before encryption was added — the ciphertext never
        escapes the registry layer.

        Lazy migration: a row written before encryption shipped stores
        `db_password` as clear text, which `decrypt_db_password` detects by
        format (no `enc:v1:` prefix) and returns unchanged. When that
        happens here, the row is re-encrypted and written back immediately,
        so the migration is "on next read" rather than a separate startup
        pass — chosen over a `_init_schema()` ALTER-TABLE-style migration
        (the `surveyed_as` pattern, #253) because encrypting a column's
        existing values needs the encryption key and the plaintext at the
        same time, and by `_init_schema()` time neither this call path's
        `db_password` values nor a guarantee the key is configured yet are
        available in the same way a simple `ADD COLUMN` is. A row that is
        never read again (e.g. an abandoned/never-surveyed database) stays
        clear-text until it is; this only matters for rows still in active
        use, which are exactly the ones a lazy migration reaches.
        """
        import dataclasses

        from resource_explorer.credential_crypto import (
            decrypt_db_password,
            is_encrypted,
        )

        d = dict(row)
        d["status"] = ProjectStatus(d["status"])
        raw_password = d.get("db_password") or ""
        if raw_password and not is_encrypted(raw_password):
            plaintext = raw_password
            try:
                slug = d.get("slug")
                if slug:
                    self.update_database_credentials(slug, d.get("db_user") or "", plaintext)
            except (sqlite3.Error, OSError) as exc:
                # Narrowed to the write-back failing (DB error, e.g. a
                # locked file or a Postgres connection hiccup) — not a bare
                # `except Exception`, so a bug in `encrypt_db_password`
                # itself (a real, unrelated defect) still propagates instead
                # of being swallowed here. The read must still succeed even
                # when the migration write-back fails: the row simply stays
                # clear-text and is retried on the next read.
                log.warning(
                    "registry: failed to lazily migrate db_password to "
                    "encrypted storage for database slug=%r: %s", d.get("slug"), exc
                )
            d["db_password"] = plaintext
            d["credential_status"] = "ok"
        else:
            try:
                d["db_password"] = decrypt_db_password(raw_password)
                d["credential_status"] = "ok" if raw_password else "none"
            except ValueError as exc:
                # Per-row tolerance: one undecryptable row must not take down
                # every list. Never the password, ciphertext or exc text (it
                # names the key env vars): slug and class name only, once.
                d["db_password"] = ""
                d["credential_status"] = "unreadable"
                slug = d.get("slug") or ""
                if slug not in _UNREADABLE_LOGGED:
                    _UNREADABLE_LOGGED.add(slug)
                    log.warning(
                        "registry: stored credential for database slug=%r is unreadable (%s); "
                        "listing it as 'credential unreadable'", slug, type(exc).__name__)
        # Filter to only known DatabaseEntity fields
        known = {f.name for f in dataclasses.fields(DatabaseEntity)}
        return DatabaseEntity(**{k: v for k, v in d.items() if k in known})

    # ── database server management ────────────────────────────────────────────

    def register_server(self, server: DatabaseServer) -> None:
        """Register a database server in the registry."""
        data = asdict(server)
        data["slug"] = self._normalize_slug(data["slug"])
        data["status"] = data["status"] if isinstance(data["status"], str) else data["status"]
        # A new registration has never run; the INSERT leaves both columns NULL.
        data.pop("last_run_at", None)
        data.pop("last_run_candidates", None)
        with self._conn() as conn:
            conn.execute("""INSERT INTO db_servers (
                slug, display_name, db_type, host, port, description,
                db_user, db_password, egeria_host,
                egeria_url, egeria_server, egeria_user, egeria_password,
                status, registered_at, error_message, group_slug
            ) VALUES (
                :slug, :display_name, :db_type, :host, :port, :description,
                :db_user, :db_password, :egeria_host,
                :egeria_url, :egeria_server, :egeria_user, :egeria_password,
                :status, :registered_at, :error_message, :group_slug
            )""", data)

    def update_egeria_host(self, entity_type: str, slug: str, egeria_host: str) -> None:
        """Set ONLY egeria_host on a database or a server (no other field, no history touched)."""
        table = {"database": "databases", "server": "db_servers"}[entity_type]
        with self._conn() as conn:
            conn.execute(f"UPDATE {table} SET egeria_host = ? WHERE slug = ?",
                         (egeria_host, self._normalize_slug(slug)))

    def get_server(self, slug: str) -> DatabaseServer | None:
        """Retrieve a database server by slug."""
        normalized = self._normalize_slug(slug)
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM db_servers WHERE slug = ?", (normalized,)).fetchone()
        return self._row_to_server(row) if row else None

    def list_servers(self) -> list[DatabaseServer]:
        """List all registered database servers."""
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM db_servers ORDER BY display_name").fetchall()
        return [self._row_to_server(r) for r in rows]

    def record_server_run(self, slug: str, run_at: str, candidate_keys: list[str]) -> None:
        """Remember this run's candidate set (resource_keys) and when it ran,
        replacing the previous run's. Called by the Run route AFTER it has
        compared against the previous set, so "n new since" always means "since
        the run before this one"."""
        import json
        with self._conn() as conn:
            conn.execute(
                "UPDATE db_servers SET last_run_at = ?, last_run_candidates = ? WHERE slug = ?",
                (run_at, json.dumps(sorted(set(candidate_keys))), self._normalize_slug(slug)),
            )

    def remove_server(self, slug: str) -> None:
        """Remove a database server and all its linked databases."""
        normalized = self._normalize_slug(slug)
        with self._conn() as conn:
            conn.execute(
                "DELETE FROM database_surveys WHERE database_slug IN "
                "(SELECT slug FROM databases WHERE server_slug = ?)",
                (normalized,),
            )
            conn.execute("DELETE FROM databases WHERE server_slug = ?", (normalized,))
            conn.execute("DELETE FROM db_servers WHERE slug = ?", (normalized,))

    def _row_to_server(self, row: sqlite3.Row) -> DatabaseServer:
        """Convert a db_servers row to a DatabaseServer dataclass."""
        import dataclasses
        d = dict(row)
        d["status"] = ProjectStatus(d.get("status", "active"))
        raw = d.get("last_run_candidates")
        if raw is None or raw == "":
            d["last_run_candidates"] = None
        else:
            import json
            try:
                d["last_run_candidates"] = [str(k) for k in json.loads(raw)]
            except (TypeError, ValueError):
                d["last_run_candidates"] = None
        d["last_run_at"] = d.get("last_run_at") or None
        known = {f.name for f in dataclasses.fields(DatabaseServer)}
        return DatabaseServer(**{k: v for k, v in d.items() if k in known})

    # ── file system entity management ──────────────────────────────────────────

    def _apply_filesystem_remote_reach_columns(self, conn) -> None:
        """ALTER TABLE ... ADD COLUMN for each of FILE_SYSTEMS_REMOTE_REACH_COLUMNS not yet present. Checked against the
        live column list, so it is a no-op once applied."""
        existing = self._get_table_columns(conn, "file_systems")
        for col, ddl in FILE_SYSTEMS_REMOTE_REACH_COLUMNS:
            if col not in existing:
                conn.execute(f"ALTER TABLE file_systems ADD COLUMN {col} {ddl}")

    def _apply_filesystem_reach_provenance_columns(self, conn) -> None:
        """ALTER TABLE ... ADD COLUMN for each of FILE_SYSTEMS_REACH_PROVENANCE_COLUMNS not yet present (a no-op once
        applied)."""
        existing = self._get_table_columns(conn, "file_systems")
        for col, ddl in FILE_SYSTEMS_REACH_PROVENANCE_COLUMNS:
            if col not in existing:
                conn.execute(f"ALTER TABLE file_systems ADD COLUMN {col} {ddl}")

    def _apply_filesystem_mount_source_columns(self, conn) -> None:
        """ALTER TABLE ... ADD COLUMN for each of FILE_SYSTEMS_MOUNT_SOURCE_COLUMNS not yet present (a no-op once applied)."""
        existing = self._get_table_columns(conn, "file_systems")
        for col, ddl in FILE_SYSTEMS_MOUNT_SOURCE_COLUMNS:
            if col not in existing:
                conn.execute(f"ALTER TABLE file_systems ADD COLUMN {col} {ddl}")

    def update_filesystem_fields(self, slug: str, fields: dict) -> None:
        """Set a file system's mount-source fields (mount_source.FIELDS only; anything else is refused)."""
        allowed = {c for c, _ in FILE_SYSTEMS_MOUNT_SOURCE_COLUMNS}
        bad = set(fields) - allowed
        if bad:
            raise ValueError(f"not a mount-source field: {', '.join(sorted(bad))}")
        if not fields:
            return
        cols = sorted(fields)
        with self._conn() as conn:
            conn.execute(f"UPDATE file_systems SET {', '.join(f'{c} = ?' for c in cols)} WHERE slug = ?",
                         (*[str(fields[c] or '') for c in cols], self._normalize_slug(slug)))

    def register_filesystem(self, fs: FileSystemEntity) -> None:
        """Register a filesystem entity in the registry."""
        data = asdict(fs)
        data["slug"] = self._normalize_slug(data["slug"])
        data["status"] = data["status"].value if not isinstance(data["status"], str) else data["status"]
        data["path_style"] = 1 if data.get("path_style") else 0
        data["tls_verify"] = 1 if data.get("tls_verify", True) else 0
        data["protocol"] = (data.get("protocol") or "local").strip().lower()
        data["lab_no_egeria"] = 1 if data.get("lab_no_egeria") else 0
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO file_systems (
                    slug, display_name, local_mount_point, canonical_mount_point,
                    description, status, registered_at, last_surveyed_at,
                    egeria_asset_guid, error_message, egeria_url, egeria_server,
                    egeria_user, egeria_password, governance_state, group_slug,
                    protocol, endpoint_url, region, bucket, root_prefix, path_style, tls_verify,
                    credential_kind, credential_ref, access_key_id,
                    reach_mode, reach_host, mount_kind, copied_at, copy_source, lab_no_egeria,
                    mount_fstype, mount_server, mount_share, mount_point, mount_seen_at,
                    file_count, data_file_count
                ) VALUES (
                    :slug, :display_name, :local_mount_point, :canonical_mount_point,
                    :description, :status, :registered_at, :last_surveyed_at,
                    :egeria_asset_guid, :error_message, :egeria_url, :egeria_server,
                    :egeria_user, :egeria_password, :governance_state, :group_slug,
                    :protocol, :endpoint_url, :region, :bucket, :root_prefix, :path_style, :tls_verify,
                    :credential_kind, :credential_ref, :access_key_id,
                    :reach_mode, :reach_host, :mount_kind, :copied_at, :copy_source, :lab_no_egeria,
                    :mount_fstype, :mount_server, :mount_share, :mount_point, :mount_seen_at,
                    :file_count, :data_file_count
                )""",
                data,
            )

    def get_filesystem(self, slug: str) -> FileSystemEntity | None:
        """Retrieve a filesystem entity by slug."""
        normalized = self._normalize_slug(slug)
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM file_systems WHERE slug = ?", (normalized,)).fetchone()
        return self._row_to_filesystem(row) if row else None

    def list_filesystems(self, governance_state: str | None = None) -> list[FileSystemEntity]:
        """List all registered filesystems, optionally filtered by governance state."""
        with self._conn() as conn:
            query = "SELECT * FROM file_systems WHERE 1=1"
            params = []
            if governance_state:
                query += " AND governance_state = ?"
                params.append(governance_state)
            query += " ORDER BY display_name"
            rows = conn.execute(query, tuple(params)).fetchall()
        return [self._row_to_filesystem(r) for r in rows]

    def filesystem_exists(self, slug: str) -> bool:
        """Check if a filesystem entity exists."""
        return self.get_filesystem(slug) is not None

    def remove_filesystem(self, slug: str) -> None:
        """Remove a filesystem and all its linked surveys."""
        normalized = self._normalize_slug(slug)
        with self._conn() as conn:
            conn.execute("DELETE FROM filesystem_surveys WHERE filesystem_slug = ?", (normalized,))
            # The walk's per-file rows carry a real FK too (filesystem_walk_files, Files build step 1).
            conn.execute("DELETE FROM filesystem_walk_files WHERE filesystem_slug = ?", (normalized,))
            # The data-file column profiles (filesystem_file_columns, Files build step 5).
            conn.execute("DELETE FROM filesystem_file_columns WHERE filesystem_slug = ?", (normalized,))
            # Same reason as remove_database: these carry real FKs, so
            # skipping them fails the parent delete rather than stranding
            # rows.
            for _table, _spec in _DETAIL_TABLE_SPECS.items():
                if _spec.resource_type == "filesystem":
                    conn.execute(
                        f"DELETE FROM {_table} WHERE {_spec.slug_column} = ?",
                        (normalized,),
                    )
            # resource_reachability is excluded from _DETAIL_TABLE_SPECS (see
            # _parse_detail_table_spec's docstring) since it doesn't fit the
            # generic detail-row shape, so it needs its own explicit cleanup
            # here rather than riding the loop above -- same FK-before-parent
            # reasoning as every other child table in this method.
            conn.execute(
                "DELETE FROM resource_reachability WHERE filesystem_slug = ?",
                (normalized,),
            )
            conn.execute(
                "DELETE FROM filesystem_survey_coverage WHERE filesystem_slug = ?",
                (normalized,),
            )
            # The root-folder proof rows (below) live in catalogue_commit_proofs under a namespaced key.
            conn.execute("DELETE FROM catalogue_commit_proofs WHERE database_slug = ?",
                         (self._filesystem_proof_key(normalized),))
            conn.execute("DELETE FROM file_systems WHERE slug = ?", (normalized,))

    # ── Root-folder proof rows (Files step 1; no DDL) ──
    #
    # What attaching a file system's root folder READ BACK from Egeria, one append-only row per observation, in
    # the commit-proof table the database catalogue already uses (its columns are generic: a key, a proof word,
    # the element GUID, who, and the time Egeria was read). The key is "filesystem/<slug>": a slash cannot occur
    # in a database slug, so the two never meet. The "attached" state on screen derives from the NEWEST row.

    FS_ROOT_NODE = "filesystem_root"
    FS_ROOT_ATTACHED = "folder_attached"

    @staticmethod
    def _filesystem_proof_key(normalized_slug: str) -> str:
        return f"filesystem/{normalized_slug}"

    def append_filesystem_root_proof(self, slug: str, *, proof: str, element_guid: str = "",
                                     qualified_name: str = "", detail: dict | None = None,
                                     recorded_by: str = "", read_at: str | None = None) -> int:
        """Append one root-folder observation: `folder_attached` (the read-back by GUID matched) or another word
        naming why it did not. Never updates or removes a row."""
        return self.append_catalogue_commit_proof(
            self._filesystem_proof_key(self._normalize_slug(slug)), proof=proof, node_kind=self.FS_ROOT_NODE,
            element_guid=element_guid, qualified_name=qualified_name, detail=detail,
            recorded_by=recorded_by, read_at=read_at)

    def filesystem_reset_at(self, slug: str) -> str:
        """When Egeria was last reset for this file system: the newest `egeria_reset` marker under the plain slug
        (where the reset script writes one) or under the namespaced proof key; '' when there is none."""
        from resource_explorer.catalogue_commit import _ts

        norm = self._normalize_slug(slug)
        marks = [self.get_egeria_reset_at(norm), self.get_egeria_reset_at(self._filesystem_proof_key(norm))]
        return max((m for m in marks if m), key=_ts, default="")

    def latest_filesystem_root_proof(self, slug: str) -> dict | None:
        """The newest root-folder observation for a file system, or None when nothing was read back SINCE Egeria
        was last reset. The same tie rule as `catalogue_commit.derive_commit_state`: a proof read AT or after the
        reset time is live; one read earlier describes what Egeria once held, and one whose time cannot be read
        is neither live nor earlier, so it makes no claim."""
        from resource_explorer.catalogue_commit import _ts

        norm = self._normalize_slug(slug)
        rows = [r for r in self.list_catalogue_commit_proofs(self._filesystem_proof_key(norm))
                if r.get("node_kind") == self.FS_ROOT_NODE]
        reset = self.filesystem_reset_at(norm)
        if reset:
            cutoff = _ts(reset)
            rows = [r for r in rows if _ts(r.get("read_at")) >= cutoff]
        return rows[-1] if rows else None

    def update_filesystem_status(self, slug: str, status: ProjectStatus, error_message: str = "") -> None:
        """Update status and last error message for a filesystem."""
        with self._conn() as conn:
            conn.execute(
                "UPDATE file_systems SET status = ?, error_message = ? WHERE slug = ?",
                (status.value, error_message, self._normalize_slug(slug)),
            )

    def update_filesystem_surveyed_at(self, slug: str, surveyed_at: str) -> None:
        """Update last surveyed timestamp of a filesystem."""
        with self._conn() as conn:
            conn.execute(
                "UPDATE file_systems SET last_surveyed_at = ? WHERE slug = ?",
                (surveyed_at, self._normalize_slug(slug)),
            )

    #: The file-system fields an edit may change (PATCH /api/filesystems/{slug}); nothing else is writable that way.
    FILESYSTEM_EDITABLE = ("description", "reach_mode", "reach_host", "mount_kind", "copied_at", "copy_source",
                           "lab_no_egeria")

    def update_filesystem_details(self, slug: str, *, by: str = "", **fields) -> dict:
        """One UPDATE of the named editable columns (only the keys given), and one activity row naming each change as
        "field old → new" (a description change is recorded without its text). Registry only: nothing is sent to Egeria.
        Returns {field: (old, new)} for the fields that changed ({} when nothing did)."""
        bad = sorted(set(fields) - set(self.FILESYSTEM_EDITABLE))
        if bad:
            raise ValueError(f"not editable: {', '.join(bad)}")
        normalized = self._normalize_slug(slug)
        fs = self.get_filesystem(normalized)
        if fs is None:
            raise KeyError(slug)
        changed: dict = {}
        for key, new in fields.items():
            old = getattr(fs, key)
            if key == "lab_no_egeria":
                new = bool(new)
            elif new is None:
                continue
            if new != old:
                changed[key] = (old, new)
        if not changed:
            return {}
        cols = ", ".join(f"{k} = ?" for k in changed)
        values = [(1 if v[1] else 0) if k == "lab_no_egeria" else v[1] for k, v in changed.items()]
        now = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            conn.execute(f"UPDATE file_systems SET {cols} WHERE slug = ?", (*values, normalized))
            self._insert_activity(conn, ActivityEntry(
                id=str(uuid.uuid4()), ts=now, operation="edit", intent="enrichment", entity_type="filesystem",
                entity_slug=normalized, entity_name=fs.display_name, entity_location=fs.local_mount_point,
                status="ok", summary=_edit_summary(changed), detail=_edit_detail(changed, by)))
        return changed

    def set_filesystem_egeria_guid(self, slug: str, guid: str) -> None:
        """Set Egeria asset GUID for a filesystem."""
        with self._conn() as conn:
            conn.execute(
                "UPDATE file_systems SET egeria_asset_guid = ? WHERE slug = ?",
                (guid, self._normalize_slug(slug)),
            )

    def record_reachability_check(
        self,
        filesystem_slug: str,
        *,
        probed_at: str,
        outcome: str,
        probed_from: str = "",
        error_code: str = "",
        error_detail: str = "",
        latency_ms: int | None = None,
        engine_action_guid: str = "",
        resource_type: str = "filesystem",
    ) -> None:
        """Record one reachability probe result (Phase 1 slice #13).

        Every call writes a NEW row -- this is a history table, not a
        single "current status" row, the same choice `database_settings`/
        `database_grants` etc. make and for the same reason: "reachable at
        T1, unreachable at T2" is itself a fact worth keeping, not just the
        latest value. `get_latest_reachability` is the "current status" read.

        `outcome` must be one of `REACHABILITY_OUTCOMES` (validated here,
        not just by convention) -- see reachability.py's
        classify_check_asset_result() for how a live CHECK_ASSET result maps
        onto this vocabulary, taken verbatim from egeria-support-for-multi-
        resource.md §5 rather than invented for this table.
        """
        if outcome not in REACHABILITY_OUTCOMES:
            raise ValueError(
                f"outcome={outcome!r} is not one of {sorted(REACHABILITY_OUTCOMES)}"
            )
        normalized = self._normalize_slug(filesystem_slug)
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO resource_reachability (
                    resource_type, filesystem_slug, probed_at, probed_from,
                    outcome, error_code, error_detail, latency_ms,
                    engine_action_guid
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    resource_type, normalized, probed_at, probed_from,
                    outcome, error_code, error_detail, latency_ms,
                    engine_action_guid,
                ),
            )

    def get_latest_reachability(self, filesystem_slug: str) -> dict | None:
        """Most recent reachability probe for this filesystem, or None if it
        has never been checked -- the "never checked" state of the
        three-state absence discipline (rule: absence of a row, not a
        sentinel value, means "never checked"). Distinct from a row that
        exists with `outcome='unknown'`, which means "checked, and the
        CHECK_ASSET call itself did not complete/could not be evaluated"."""
        normalized = self._normalize_slug(filesystem_slug)
        with self._conn() as conn:
            row = conn.execute(
                """SELECT * FROM resource_reachability
                   WHERE filesystem_slug = ?
                   ORDER BY probed_at DESC, id DESC LIMIT 1""",
                (normalized,),
            ).fetchone()
        return dict(row) if row else None

    def list_reachability_history(self, filesystem_slug: str, limit: int = 20) -> list[dict]:
        """Reachability probes for this filesystem, most recent first."""
        normalized = self._normalize_slug(filesystem_slug)
        with self._conn() as conn:
            rows = conn.execute(
                """SELECT * FROM resource_reachability
                   WHERE filesystem_slug = ?
                   ORDER BY probed_at DESC, id DESC LIMIT ?""",
                (normalized, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def add_filesystem_survey(
        self,
        fs_slug: str,
        surveyed_at: str,
        survey_data: dict,
        egeria_report_guid: str = "",
        source: str = "local",
    ) -> None:
        """Add a survey run to the database and update file counts on the filesystem row.

        A count the survey did not take is stored as NULL on its survey row, never 0: 0 reads "none found", where the
        truth is "not counted". The file system row keeps its last taken count for a count this survey did not take
        (Start's read-back review, T71-4 Part 2: unmeasured counts defaulted to 0)."""
        normalized = self._normalize_slug(fs_slug)
        file_count = survey_data.get("total_files")
        data_file_count = survey_data.get("total_data_files")
        total_size_bytes = survey_data.get("total_size_bytes", 0)

        with self._conn() as conn:
            conn.execute(
                """INSERT INTO filesystem_surveys (
                    filesystem_slug, surveyed_at, egeria_report_guid,
                    file_count, data_file_count, total_size_bytes,
                    survey_data, source
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    normalized,
                    surveyed_at,
                    egeria_report_guid,
                    file_count,
                    data_file_count,
                    total_size_bytes,
                    json.dumps(survey_data),
                    source,
                ),
            )
            # Keep the file_systems row in sync so API responses reflect current counts
            conn.execute(
                """UPDATE file_systems
                   SET file_count = CASE WHEN ? IS NOT NULL THEN ? WHEN COALESCE(last_surveyed_at, '') = '' THEN NULL
                                         ELSE file_count END,
                       data_file_count = CASE WHEN ? IS NOT NULL THEN ? WHEN COALESCE(last_surveyed_at, '') = ''
                                              THEN NULL ELSE data_file_count END,
                       last_surveyed_at = ?
                   WHERE slug = ?""",
                (file_count, file_count, data_file_count, data_file_count, surveyed_at, normalized),
            )
        # Structured detail rows from the same blob — see the equivalent note
        # in record_database_survey for why this lives here and why a failure
        # is logged rather than raised.
        try:
            from resource_explorer.surveyors.result_materializer import (
                backfill_filesystem_survey,
            )
            backfill_filesystem_survey(
                self, normalized, surveyed_at, survey_data, source=source
            )
        except Exception as exc:
            log.warning(
                "Structured detail rows not written for filesystem %s @ %s (%s): %s. "
                "The survey_data blob was stored; re-run "
                "scripts/backfill_structured_tables.py to recover the rows.",
                normalized, surveyed_at, source, exc,
            )

    # ── the walk's per-file rows, kept per run (Files build step 1) ─────────────────────────────────────────────────

    #: Runs of per-file rows kept per file system (see walk_extensions.WALK_RUNS_KEPT).
    _WALK_COLUMNS = ("file_path", "folder_path", "folder_depth", "size_bytes", "modified_at", "accessed_at", "owner_name",
                     "group_name", "mode_octal", "world_readable", "content_hash", "hash_state")

    def add_filesystem_walk_files(self, fs_slug: str, run_id: str, rows: list[dict], *, led_by: str = "re",
                                  egeria_report_guid: str = "", keep_runs: int | None = None) -> dict:
        """Store one run's per-file rows (all or none: one transaction), then remove the runs older than the newest
        `keep_runs`. Returns {rows, run_id, pruned_runs}. The rows hold no content, only names, sizes, owner, mode and a hash."""
        from resource_explorer.surveyors.filesystem.walk_extensions import WALK_RUNS_KEPT

        keep = WALK_RUNS_KEPT if keep_runs is None else keep_runs
        normalized = self._normalize_slug(fs_slug)
        cols = self._WALK_COLUMNS
        head = f"INSERT INTO filesystem_walk_files (filesystem_slug, run_id, {', '.join(cols)}, led_by, egeria_report_guid) "
        sql = head + f"VALUES ({', '.join('?' for _ in range(len(cols) + 4))})"
        with self._conn() as conn:
            conn.execute("DELETE FROM filesystem_walk_files WHERE filesystem_slug = ? AND run_id = ?", (normalized, run_id))

            def flush(batch: list[tuple]) -> None:
                if not batch:
                    return
                if conn.is_postgres:
                    # one multi-row INSERT per page, not one round trip per row
                    from psycopg2.extras import execute_values

                    execute_values(conn.cursor().raw_cursor, head + "VALUES %s", batch, page_size=2000)
                else:
                    conn.executemany(sql, batch)

            batch: list[tuple] = []
            for r in rows:
                batch.append((normalized, run_id, *(r.get(c) for c in cols), led_by, egeria_report_guid))
                if len(batch) >= 2000:
                    flush(batch)
                    batch = []
            flush(batch)
            runs = [r[0] for r in conn.execute(
                "SELECT DISTINCT run_id FROM filesystem_walk_files WHERE filesystem_slug = ? ORDER BY run_id DESC",
                (normalized,)).fetchall()]
            pruned = runs[keep:] if keep >= 0 else []
            for old in pruned:
                conn.execute("DELETE FROM filesystem_walk_files WHERE filesystem_slug = ? AND run_id = ?", (normalized, old))
        return {"rows": len(rows), "run_id": run_id, "pruned_runs": pruned}

    # ── the data-file column profiles, kept per run (Files build step 5, file_profiles) ─────────────────────────────

    FILE_COLUMN_FIELDS = ("file_path", "column_name", "ordinal", "declared_type", "inferred_general_type", "record_ct",
                          "value_ct", "null_ct", "distinct_ct", "min_text", "max_text", "min_len", "max_len",
                          "sample_ratio", "stats_source", "egeria_report_guid", "egeria_datafield_guid", "state")

    def _file_column_tuple(self, slug: str, run_id: str, r: dict) -> tuple:
        defaults = {"column_name": "", "ordinal": 0, "declared_type": "", "inferred_general_type": "", "stats_source": "",
                    "egeria_report_guid": "", "egeria_datafield_guid": "", "state": "measured"}
        return (slug, run_id, *((r.get(c) if r.get(c) is not None else defaults.get(c)) for c in self.FILE_COLUMN_FIELDS))

    def add_filesystem_file_columns(self, fs_slug: str, run_id: str, rows: list[dict], *,
                                    keep_runs: int | None = None, keep_also: tuple | list = ()) -> dict:
        """Store one profile run's rows (all or none: one transaction), then remove the runs older than the newest
        `keep_runs`, except the runs in `keep_also` (the last published run, the baseline the next publish diffs
        against). Returns {rows, run_id, pruned_runs}."""
        from resource_explorer.surveyors.filesystem.file_profiles import RUNS_KEPT

        keep = RUNS_KEPT if keep_runs is None else keep_runs
        normalized = self._normalize_slug(fs_slug)
        cols = ("filesystem_slug", "run_id", *self.FILE_COLUMN_FIELDS)
        sql = f"INSERT INTO filesystem_file_columns ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})"
        with self._conn() as conn:
            conn.execute("DELETE FROM filesystem_file_columns WHERE filesystem_slug = ? AND run_id = ?", (normalized, run_id))
            batch = [self._file_column_tuple(normalized, run_id, r) for r in rows]
            if batch:
                conn.executemany(sql, batch)
            runs = [r[0] for r in conn.execute(
                "SELECT DISTINCT run_id FROM filesystem_file_columns WHERE filesystem_slug = ? ORDER BY run_id DESC",
                (normalized,)).fetchall()]
            pruned = [r for r in runs[keep:] if r not in set(keep_also)] if keep >= 0 else []
            for old in pruned:
                conn.execute("DELETE FROM filesystem_file_columns WHERE filesystem_slug = ? AND run_id = ?", (normalized, old))
        return {"rows": len(rows), "run_id": run_id, "pruned_runs": pruned}

    # ── repo_branch_runs (TR-132 C1) ───────────────────────────────────────────────────────────────────────────

    REPO_BRANCH_FIELDS = ("ref_name", "ref_kind", "surveyed_commit", "tier", "is_default", "protected", "compared_to",
                          "changed_paths", "deleted_paths", "egeria_folder_guid", "words")

    @staticmethod
    def _branch_row_bool(value):
        """1 / 0 for a known flag, None (stored NULL) for an unknown one: never false for "not known"."""
        return None if value is None else (1 if value else 0)

    def record_repo_branch_runs(self, slug: str, run_id: str, rows: list[dict], *, keep_runs: int | None = None) -> dict:
        """Store one survey run's refs (all or none: one transaction). A second call for the SAME run replaces only that
        run's rows; every other run's rows are untouched. Then the runs older than the newest `keep_runs` go. Returns
        {rows, run_id, pruned_runs}."""
        keep = REPO_BRANCH_RUNS_KEPT if keep_runs is None else keep_runs
        normalized = self._normalize_slug(slug)
        now = datetime.utcnow().isoformat()
        cols = ("slug", "run_id", *self.REPO_BRANCH_FIELDS, "recorded_at")
        sql = f"INSERT INTO repo_branch_runs ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})"
        batch = []
        for r in rows:
            batch.append((normalized, run_id, r["ref_name"], r.get("ref_kind") or "branch", r.get("surveyed_commit") or "",
                          r.get("tier") or "listed", 1 if r.get("is_default") else 0, self._branch_row_bool(r.get("protected")),
                          r.get("compared_to"), r.get("changed_paths"), r.get("deleted_paths"),
                          r.get("egeria_folder_guid"), r.get("words") or "", now))
        with self._conn() as conn:
            conn.execute("DELETE FROM repo_branch_runs WHERE slug = ? AND run_id = ?", (normalized, run_id))
            if batch:
                conn.executemany(sql, batch)
            runs = [x[0] for x in conn.execute(
                "SELECT DISTINCT run_id FROM repo_branch_runs WHERE slug = ? ORDER BY run_id DESC", (normalized,)).fetchall()]
            pruned = runs[keep:] if keep >= 0 else []
            for old in pruned:
                conn.execute("DELETE FROM repo_branch_runs WHERE slug = ? AND run_id = ?", (normalized, old))
        return {"rows": len(batch), "run_id": run_id, "pruned_runs": pruned}

    def list_repo_branch_runs(self, slug: str, run_id: str | None = None) -> list[dict]:
        """The refs of ONE run: `run_id`, or the newest run when it is None. Surveyed rows first, then the default branch,
        then by name. [] when the repository has never been surveyed with this recording (never a made-up row)."""
        normalized = self._normalize_slug(slug)
        with self._conn() as conn:
            if run_id is None:
                found = conn.execute("SELECT MAX(run_id) FROM repo_branch_runs WHERE slug = ?", (normalized,)).fetchone()
                run_id = found[0] if found else None
                if not run_id:
                    return []
            cur = conn.execute(
                "SELECT slug, run_id, " + ", ".join(self.REPO_BRANCH_FIELDS) + ", recorded_at FROM repo_branch_runs "
                "WHERE slug = ? AND run_id = ? ORDER BY CASE tier WHEN 'surveyed' THEN 0 ELSE 1 END, "
                "is_default DESC, ref_name", (normalized, run_id))
            out = []
            for row in cur.fetchall():
                d = dict(row)
                d["is_default"] = bool(d["is_default"])
                d["protected"] = None if d["protected"] is None else bool(d["protected"])
                out.append(d)
        return out

    def set_repo_branch_outcome(self, slug: str, run_id: str, ref_name: str, ref_kind: str, *, words: str,
                                egeria_folder_guid: str | None = None) -> int:
        """What came of setting the Branch classification on this ref's folder: the words, and the folder's GUID when there
        was one. Returns the rows changed (0 when the run has no such row)."""
        normalized = self._normalize_slug(slug)
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE repo_branch_runs SET words = ?, egeria_folder_guid = ? "
                "WHERE slug = ? AND run_id = ? AND ref_name = ? AND ref_kind = ?",
                (words, egeria_folder_guid, normalized, run_id, ref_name, ref_kind))
            return cur.rowcount or 0

    def replace_filesystem_file_profile(self, fs_slug: str, run_id: str, file_path: str, rows: list[dict]) -> int:
        """Replace ONE file's rows within a run (Egeria's report read back for a file that was submitted). One transaction."""
        normalized = self._normalize_slug(fs_slug)
        cols = ("filesystem_slug", "run_id", *self.FILE_COLUMN_FIELDS)
        sql = f"INSERT INTO filesystem_file_columns ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})"
        with self._conn() as conn:
            conn.execute("DELETE FROM filesystem_file_columns WHERE filesystem_slug = ? AND run_id = ? AND file_path = ?",
                         (normalized, run_id, file_path))
            batch = [self._file_column_tuple(normalized, run_id, {**r, "file_path": file_path}) for r in rows]
            if batch:
                conn.executemany(sql, batch)
        return len(rows)

    def list_filesystem_file_column_runs(self, fs_slug: str) -> list[str]:
        """The profile runs that still have rows, newest first."""
        normalized = self._normalize_slug(fs_slug)
        with self._conn() as conn:
            return [r[0] for r in conn.execute(
                "SELECT DISTINCT run_id FROM filesystem_file_columns WHERE filesystem_slug = ? ORDER BY run_id DESC",
                (normalized,)).fetchall()]

    def list_filesystem_file_columns(self, fs_slug: str, run_id: str, *, file_path: str | None = None) -> list[dict]:
        """One run's rows, by file then ordinal."""
        normalized = self._normalize_slug(fs_slug)
        sql = ("SELECT " + ", ".join(self.FILE_COLUMN_FIELDS) + " FROM filesystem_file_columns "
               "WHERE filesystem_slug = ? AND run_id = ?")
        params: list = [normalized, run_id]
        if file_path is not None:
            sql += " AND file_path = ?"
            params.append(file_path)
        sql += " ORDER BY file_path, ordinal"
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(sql, tuple(params)).fetchall()]

    def filesystem_file_profile_states(self, fs_slug: str, run_id: str) -> list[dict]:
        """Per file of one run: its state, source, columns and sample ratio, counted from the stored rows (what the card
        says comes from here, never from the branch the run took)."""
        normalized = self._normalize_slug(fs_slug)
        with self._conn() as conn:
            rows = conn.execute(
                """SELECT file_path, MAX(state) AS state, MAX(stats_source) AS stats_source,
                          SUM(CASE WHEN column_name <> '' THEN 1 ELSE 0 END) AS columns,
                          MIN(sample_ratio) AS sample_ratio, MAX(egeria_report_guid) AS egeria_report_guid
                   FROM filesystem_file_columns WHERE filesystem_slug = ? AND run_id = ?
                   GROUP BY file_path ORDER BY file_path""",
                (normalized, run_id),
            ).fetchall()
        return [dict(r) for r in rows]

    def list_filesystem_walk_runs(self, fs_slug: str) -> list[dict]:
        """The runs that still have per-file rows, newest first, each with what is stored (counted from the rows)."""
        normalized = self._normalize_slug(fs_slug)
        with self._conn() as conn:
            rows = conn.execute(
                """SELECT run_id, COUNT(*) AS files, COALESCE(SUM(size_bytes), 0) AS bytes,
                          SUM(CASE WHEN hash_state = 'hashed' THEN 1 ELSE 0 END) AS hashed,
                          MAX(led_by) AS led_by, MAX(egeria_report_guid) AS egeria_report_guid
                   FROM filesystem_walk_files WHERE filesystem_slug = ?
                   GROUP BY run_id ORDER BY run_id DESC""",
                (normalized,),
            ).fetchall()
        return [dict(r) for r in rows]

    def list_filesystem_walk_files(self, fs_slug: str, run_id: str, *, folder: str | None = None,
                                   limit: int | None = None) -> list[dict]:
        """One run's per-file rows, by path. `folder` limits to the files directly in that folder ('' = the root's)."""
        normalized = self._normalize_slug(fs_slug)
        sql = ("SELECT " + ", ".join(self._WALK_COLUMNS) + ", led_by, egeria_report_guid FROM filesystem_walk_files "
               "WHERE filesystem_slug = ? AND run_id = ?")
        params: list = [normalized, run_id]
        if folder is not None:
            sql += " AND folder_path = ?"
            params.append(folder)
        sql += " ORDER BY file_path"
        if limit:
            sql += " LIMIT ?"
            params.append(int(limit))
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(sql, tuple(params)).fetchall()]

    def filesystem_walk_folder_totals(self, fs_slug: str, run_id: str) -> list[dict]:
        """Files and bytes held DIRECTLY in each folder of one run, derived from the stored rows (a second way to get the
        walk's folder numbers, used to prove them)."""
        normalized = self._normalize_slug(fs_slug)
        with self._conn() as conn:
            rows = conn.execute(
                """SELECT folder_path, MIN(folder_depth) AS folder_depth, COUNT(*) AS files, COALESCE(SUM(size_bytes), 0) AS bytes
                   FROM filesystem_walk_files WHERE filesystem_slug = ? AND run_id = ?
                   GROUP BY folder_path ORDER BY folder_path""",
                (normalized, run_id),
            ).fetchall()
        return [dict(r) for r in rows]

    def set_filesystem_walk_report(self, fs_slug: str, run_id: str, egeria_report_guid: str, *, led_by: str = "egeria") -> int:
        """Name the Egeria folder-survey report a run's rows complement (read back after Egeria's survey completes)."""
        normalized = self._normalize_slug(fs_slug)
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE filesystem_walk_files SET egeria_report_guid = ?, led_by = ? WHERE filesystem_slug = ? AND run_id = ?",
                (egeria_report_guid, led_by, normalized, run_id))
            return cur.rowcount

    def get_latest_filesystem_survey(self, fs_slug: str) -> dict | None:
        """Retrieve the latest filesystem survey run. Ties on surveyed_at: measurement rows first, then the later-written
        row (the larger id), as in every reader of these rows (FILESYSTEM_SURVEYS_NEWEST_FIRST; D-107-12/13)."""
        normalized = self._normalize_slug(fs_slug)
        with self._conn() as conn:
            row = conn.execute(
                f"""SELECT * FROM filesystem_surveys
                   WHERE filesystem_slug = ?
                   ORDER BY {FILESYSTEM_SURVEYS_NEWEST_FIRST} LIMIT 1""",
                (normalized,),
            ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["survey_data"] = _json_sanitize(json.loads(d.pop("survey_data") or "{}"))
        return d

    def latest_filesystem_survey_id(self, fs_slug: str) -> int | None:
        """TR-107 P1b: the id of the row `get_latest_filesystem_survey` would return, without reading or decoding its
        survey_data. The WHERE and ORDER BY are exactly that method's (ties: measurement rows first, then the later-written
        row; D-107-12/13), so
        `survey_memo.SurveyMemo` can hand back the same row from its one list read."""
        normalized = self._normalize_slug(fs_slug)
        with self._conn() as conn:
            row = conn.execute(
                f"""SELECT id FROM filesystem_surveys
                   WHERE filesystem_slug = ?
                   ORDER BY {FILESYSTEM_SURVEYS_NEWEST_FIRST} LIMIT 1""",
                (normalized,),
            ).fetchone()
        return int(row["id"]) if row else None

    def filesystem_counted_at(self, fs_slug: str) -> dict[str, str]:
        """When each of the file system row's counts was last taken: the newest survey row that took `file_count`, and
        the one that took `data_file_count` ("" when none did). A count a later survey did not take is kept on the row
        (`add_filesystem_survey`); this says which survey it came from. One query, no survey blob read."""
        normalized = self._normalize_slug(fs_slug)
        with self._conn() as conn:
            row = conn.execute(
                """SELECT MAX(CASE WHEN file_count IS NOT NULL THEN surveyed_at END) AS file_count,
                          MAX(CASE WHEN data_file_count IS NOT NULL THEN surveyed_at END) AS data_file_count
                   FROM filesystem_surveys WHERE filesystem_slug = ?""",
                (normalized,),
            ).fetchone()
        return {k: str((dict(row) if row else {}).get(k) or "") for k in ("file_count", "data_file_count")}

    def list_filesystem_surveys(self, fs_slug: str) -> list[dict]:
        """List all survey runs for a filesystem, newest first; rows with the same surveyed_at come measurement rows first
        (a publish proof after them; nothing is left out), then later-written (larger id) first, so a reader taking the
        first or the max of the newest agrees with get_latest_filesystem_survey (D-107-12/13)."""
        normalized = self._normalize_slug(fs_slug)
        with self._conn() as conn:
            rows = conn.execute(
                f"""SELECT id, filesystem_slug, surveyed_at, egeria_report_guid,
                          file_count, data_file_count, total_size_bytes, source, survey_data
                   FROM filesystem_surveys
                   WHERE filesystem_slug = ?
                   ORDER BY {FILESYSTEM_SURVEYS_NEWEST_FIRST}""",
                (normalized,),
            ).fetchall()
        result = []
        for r in rows:
            d = dict(r)
            d["survey_data"] = _json_sanitize(json.loads(d.pop("survey_data") or "{}"))
            result.append(d)
        return result

    def newest_narratives_survey(self, fs_slug: str) -> dict | None:
        """TR-107 D-107-9: the survey row `narrative_docs.newest_narratives` selects, decoding rows one at a time instead
        of all of them. A read only; not a survey writer.

        The row ids and surveyed_at are read with `list_filesystem_surveys`' own WHERE and ORDER BY (no blob), then put in
        a stable Python sort on surveyed_at, descending: a Python string comparison like `max`'s, whatever the
        backend's collation, with equal values left in the SQL order (ties: measurement rows first, then the later-written
        row; D-107-12/13). Rows are decoded in that order, each exactly as
        `list_filesystem_surveys` decodes it, and the first whose `folder_narratives` is a list is returned (None when
        none is).

        Exact because every writer of `folder_narratives` (walk_extensions.attach_extensions and its two callers) stores
        the walk's `surveyed_at` as `walk_extensions.run_id`, as the blob's `surveyed_at` and as the column, so a
        narrative row's selection key IS its column value. `newest_narratives` falls back to the full read when the row
        returned here breaks that. Not covered: an OLDER narrative row edited by hand so that its key is larger than
        its column; today's full read would pick that row, this read picks the newer one (stated difference, D-107-9).
        """
        normalized = self._normalize_slug(fs_slug)
        with self._conn() as conn:
            heads = [dict(h) for h in conn.execute(
                f"""SELECT id, surveyed_at
                   FROM filesystem_surveys
                   WHERE filesystem_slug = ?
                   ORDER BY {FILESYSTEM_SURVEYS_NEWEST_FIRST}""",
                (normalized,),
            ).fetchall()]
            for head in sorted(heads, key=lambda h: h.get("surveyed_at") or "", reverse=True):
                row = conn.execute(
                    """SELECT id, filesystem_slug, surveyed_at, egeria_report_guid,
                              file_count, data_file_count, total_size_bytes, source, survey_data
                       FROM filesystem_surveys
                       WHERE id = ?""",
                    (head["id"],),
                ).fetchone()
                if row is None:
                    continue
                d = dict(row)
                d["survey_data"] = _json_sanitize(json.loads(d.pop("survey_data") or "{}"))
                if isinstance((d.get("survey_data") or {}).get("folder_narratives"), list):
                    return d
        return None

    def _row_to_filesystem(self, row: sqlite3.Row) -> FileSystemEntity:
        """Convert a file_systems row to a FileSystemEntity dataclass."""
        import dataclasses
        d = dict(row)
        d["status"] = ProjectStatus(d["status"])
        d["protocol"] = d.get("protocol") or "local"
        for flag, default in (("path_style", False), ("tls_verify", True), ("lab_no_egeria", False)):
            d[flag] = default if d.get(flag) is None else bool(d[flag])
        known = {f.name for f in dataclasses.fields(FileSystemEntity)}
        return FileSystemEntity(**{k: v for k, v in d.items() if k in known})

    # ── activity log ──────────────────────────────────────────────────────────

    def write_activity(self, entry: ActivityEntry) -> None:
        with self._conn() as conn:
            self._insert_activity(conn, entry)

    def write_activity_once(self, entry: ActivityEntry) -> bool:
        """Insert `entry` only if no row has its id; True when this call wrote it. A row that closes another is keyed
        on the closed row's id, so two closes racing write one row and the loser changes nothing (never an upsert:
        the first close's outcome stands)."""
        with self._conn() as conn:
            n = conn.execute(
                """INSERT INTO activity_log
                   (id, ts, operation, intent, entity_type, entity_slug,
                    entity_name, entity_location, status, summary, detail,
                    items_json, annotations_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO NOTHING""",
                (entry.id, entry.ts, entry.operation, entry.intent, entry.entity_type, entry.entity_slug,
                 entry.entity_name, entry.entity_location, entry.status, entry.summary, entry.detail,
                 json.dumps(entry.items), json.dumps(entry.annotations)),
            ).rowcount
        return bool(n)

    def activity_ids_present(self, ids: list[str]) -> set[str]:
        """Which of `ids` have an activity row, however old (asked by id, not by scanning the newest N rows)."""
        want = [str(i) for i in ids if i]
        found: set[str] = set()
        with self._conn() as conn:
            for k in range(0, len(want), 500):
                part = want[k:k + 500]
                rows = conn.execute(f"SELECT id FROM activity_log WHERE id IN ({','.join('?' * len(part))})",  # noqa: S608
                                    tuple(part)).fetchall()
                found.update(str(r["id"] if hasattr(r, "keys") else r[0]) for r in rows)
        return found

    @staticmethod
    def _insert_activity(conn, entry: ActivityEntry) -> None:
        """The activity upsert, on a connection the caller owns (so a write can put its activity row in the same
        transaction as the change it records)."""
        conn.execute(
            """INSERT INTO activity_log
               (id, ts, operation, intent, entity_type, entity_slug,
                entity_name, entity_location, status, summary, detail,
                items_json, annotations_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET
                 status=excluded.status,
                 summary=excluded.summary,
                 detail=excluded.detail,
                 items_json=excluded.items_json,
                 annotations_json=excluded.annotations_json""",
            (
                entry.id, entry.ts, entry.operation, entry.intent,
                entry.entity_type, entry.entity_slug, entry.entity_name,
                entry.entity_location, entry.status, entry.summary, entry.detail,
                json.dumps(entry.items), json.dumps(entry.annotations),
            ),
        )

    def list_activity(
        self,
        entity_type: str | None = None,
        entity_slug: str | None = None,
        intent: str | None = None,
        operation: str | None = None,
        status: str | None = None,
        since: str | None = None,
        limit: int = 200,
        exclude_operations: "tuple[str, ...] | list[str] | None" = None,
    ) -> list[dict]:
        filters: list[str] = []
        params: list = []
        if exclude_operations:
            filters.append(f"operation NOT IN ({','.join('?' * len(exclude_operations))})")
            params.extend(exclude_operations)
        if entity_type:
            filters.append("entity_type = ?")
            params.append(entity_type)
        if entity_slug:
            filters.append("entity_slug = ?")
            params.append(entity_slug)
        if intent:
            filters.append("intent = ?")
            params.append(intent)
        if operation:
            filters.append("operation = ?")
            params.append(operation)
        if status:
            filters.append("status = ?")
            params.append(status)
        if since:
            filters.append("ts >= ?")
            params.append(since)
        where = ("WHERE " + " AND ".join(filters)) if filters else ""
        params.append(limit)
        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM activity_log {where} ORDER BY ts DESC LIMIT ?",  # noqa: S608
                params,
            ).fetchall()
        result = []
        for r in rows:
            d = dict(r)
            d["items"] = json.loads(d.pop("items_json") or "[]")
            d["annotations"] = json.loads(d.pop("annotations_json") or "[]")
            result.append(d)
        return self._attach_publish_proofs(result)

    def rfa_row_exists_for_finding_key(self, entity_slug: str, key: str) -> bool:
        """Whether an RFA activity row for this file-system finding key exists (TR-109 W3), however old. Asked of the
        store by key, not by scanning the newest N entries. The key is a substring of the row's annotations JSON, so the
        SQL narrows (LIKE, escaped) and the JSON confirms: a key that only looks like another's never matches."""
        like = json.dumps(key).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT annotations_json FROM activity_log WHERE entity_slug = ? AND operation = 'rfa' "
                "AND annotations_json LIKE ? ESCAPE '\\'", (entity_slug, f"%{like}%")).fetchall()
        for r in rows:
            try:
                anns = json.loads(dict(r)["annotations_json"] or "[]")
            except ValueError:
                continue
            if any(isinstance(a, dict) and a.get("finding_key") == key for a in anns):
                return True
        return False

    def get_activity(self, entry_id: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM activity_log WHERE id = ?", (entry_id,)
            ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["items"] = json.loads(d.pop("items_json") or "[]")
        d["annotations"] = json.loads(d.pop("annotations_json") or "[]")
        return self._attach_publish_proofs([d])[0]

    def get_survey_definition_last_activity(
        self, entity_type: str, entity_slug: str, limit: int = 500,
    ) -> dict[str, dict]:
        """Latest known run/publish info per Survey Definition qualified_name
        for this entity, keyed by the `survey_definition_ref` that
        survey_definitions.py's run route and egeria.py's publish route embed
        in their activity_log `detail` JSON (added 2026-08-24 — direct
        feedback: Discovery's Survey Definition cards had no last-run/last-
        published signal at all). Scans the most recent `limit` rows for this
        entity — bounded, not a full table scan — ordered ts DESC, so the
        first hit per ref per operation kind is already the most recent.

        Falls back to `process_qualified_name` when `survey_definition_ref`
        is absent (added 2026-08-24, found live: monocle2ai/monocle's real,
        recent Scouting Survey runs showed "Never" despite genuinely having
        run — their activity_log rows predate/bypass the ref-tagging above
        and only carry `process_qualified_name`, which SurveyDefinitionExecutor
        always sets natively and which is the same qualified_name value in
        practice). Rows with neither key (or from genuinely unrelated
        operations) are silently skipped — those candidates just show no
        last-run/last-published data, same as one that's genuinely never
        run.

        Publish attribution has the same "who triggered it" gap `run` did:
        egeria.py's publish route only tags `survey_definition_ref` when the
        request came from a Survey Definition candidate's own "☁ Publish"
        button (renderSurveyPanel) — the far more common whole-repo "Publish
        survey →" button (publishSurvey()) has no single candidate to
        attribute to, so its `catalog` row carries no ref at all (found
        live, 2026-08-24: a genuinely published repo showed every candidate
        as never-published even though `Project.is_published` was true).
        Second pass below: the most recent untagged `catalog` row is treated
        as "the whole repo was published as of this timestamp" and applied
        to every candidate whose own last run happened at or before it —
        their findings were necessarily included in that publish, even
        though it wasn't scoped to them specifically. Marked
        `last_published_scope: 'repo'` (vs `'candidate'` for a real per-ref
        match) so the UI can render the distinction honestly rather than
        implying a precision that isn't there."""
        result: dict[str, dict] = {}
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, operation, ts, status, detail, publish_run_id FROM activity_log "
                "WHERE entity_type = ? AND entity_slug = ? AND operation IN ('survey', 'catalog') "
                "ORDER BY ts DESC LIMIT ?",
                (entity_type, entity_slug, limit),
            ).fetchall()
        # A row that names a publish run is a publish only once that run is read back (2026-10-14): its word, and
        # whether it counts as a publish at all, come from the run's proof rows.
        proofs = self.publish_proofs([r["publish_run_id"] for r in rows if r["publish_run_id"]])
        # ONE reset read per call, shared by every row's pre-reset check (`_pre_reset_publish_proof`).
        reset_cache: dict = {}
        repo_wide_publish_at = ""  # most recent catalog row with no ref at all
        for row in rows:
            try:
                detail = json.loads(row["detail"] or "{}")
            except (TypeError, ValueError):
                continue
            if not isinstance(detail, dict):
                continue
            proof = proofs.get(row["publish_run_id"] or "")
            ref = detail.get("survey_definition_ref") or detail.get("process_qualified_name")
            if not ref:
                if (row["operation"] == "catalog" and not repo_wide_publish_at
                        and (not row["publish_run_id"] or (proof or {}).get("state") == "read_back")):
                    repo_wide_publish_at = row["ts"]
                continue
            entry = result.setdefault(ref, {})
            if row["operation"] == "survey" and "last_run_at" not in entry:
                entry["last_run_at"] = row["ts"]
                entry["last_run_status"] = row["status"]
                entry["last_run_activity_id"] = row["id"]   # lets the page follow a run that is still going
                # The run's own step report — carried so the UI's "ran but
                # something failed" indicator can open what actually failed
                # instead of only flagging that something did (found live
                # 2026-09-26: the ⚠ beside "ran Xm ago" on a Survey
                # Definition card did nothing on click). Empty list on a
                # clean run, never absent, so the frontend can tell
                # "no errors" from "not fetched yet".
                entry["last_run_errors"] = detail.get("errors") or []
                # Engine-note persistence (2026-09-28, ENGINE-NOTE-PERSISTENCE-IMPLEMENTED.md):
                # SurveyDefinitionExecutor
                # already writes `engine_note` into this same `detail` JSON
                # (which engine actually ran the definition — Prefect, or a
                # local fallback and why). The /next pane used to render it as
                # a transient DOM write appended after the run and then
                # immediately wipe it by reloading the pane. Carrying it here,
                # on the same row this function already reconstructs from the
                # activity log, means the engine line is derived from
                # persisted data — it survives any re-render and shows up for
                # historical runs too, not only the one just launched.
                entry["last_run_engine_note"] = detail.get("engine_note") or ""
                # Engine host case 3 (C4): who coordinated the run and who pressed Run, as the run wrote them.
                entry["last_run_started_by"] = detail.get("started_by") or ""
                entry["last_run_by"] = detail.get("started_by_person") or ""
                if proof:
                    entry["last_publish_proof"] = self._pre_reset_publish_proof(proof, entity_slug, row["ts"],
                                                                           reset_cache)
                # SurveyDefinitionExecutor.run() (added 2026-08-27) publishes
                # BEFORE it logs the 'survey' row that records the run itself
                # — adapter.publish() runs first, its own untagged 'catalog'
                # row lands a few ms earlier, and this row's timestamp always
                # ends up >= repo_wide_publish_at below as a result. That
                # ordering permanently defeats the repo-wide fallback's
                # `last_run_at <= repo_wide_publish_at` check for every future
                # auto-published run — confirmed live 2026-08-28 running
                # RepoCoarseScout against egeria_docs: publish genuinely
                # succeeded (a real 'catalog' row exists) yet the candidate
                # still showed unpublished. The executor already puts its own
                # outcome in this very row's detail (`"published": bool`) —
                # trust that directly instead of leaning on the fuzzy
                # timestamp heuristic for runs that carry it.
                if detail.get("published") is True:
                    entry["last_published_at"] = row["ts"]
                    entry["last_published_scope"] = "candidate"
            elif (row["operation"] == "catalog" and "last_published_at" not in entry
                  and (not row["publish_run_id"] or (proof or {}).get("state") == "read_back")):
                # A ref-tagged catalog row is a publish only once its run is read back (same gate as the
                # untagged branch above); an older row with no run id keeps its old meaning.
                entry["last_published_at"] = row["ts"]
                entry["last_published_scope"] = "candidate"
        if repo_wide_publish_at:
            for entry in result.values():
                if "last_published_at" in entry:
                    continue
                # `entry.get("last_run_at", "")` used to fall through to "" for a
                # candidate that has an entry (via a ref-tagged catalog row) but no
                # matching survey row — and "" <= anything is always True in Python
                # string comparison, so a candidate that never ran still got
                # last_published_scope: 'repo' stamped on it. Confirmed live
                # 2026-08-27: this is what produced "Never Run" + "Published today"
                # on the same card. A candidate can only have "necessarily been
                # included" in a repo-wide publish if it actually ran.
                last_run_at = entry.get("last_run_at")
                if last_run_at and last_run_at <= repo_wide_publish_at:
                    entry["last_published_at"] = repo_wide_publish_at
                    entry["last_published_scope"] = "repo"
        return result

    def list_survey_definition_runs(self, entity_type: str, entity_slug: str, limit: int = 500) -> list[dict]:
        """Every run RE's own executor logged for a Survey Definition on this resource, newest first, from the same
        activity rows `get_survey_definition_last_activity` reads (the 'survey' operation, tagged with the
        definition's ref): {ref, when, status, activity_id, started_by, by}. A read; the Egeria-coordinated runs
        live in the native-survey rows and are merged on top by `native_survey_run.definition_run_history`."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, ts, status, detail FROM activity_log "
                "WHERE entity_type = ? AND entity_slug = ? AND operation = 'survey' ORDER BY ts DESC LIMIT ?",
                (entity_type, entity_slug, limit)).fetchall()
        out = []
        for row in rows:
            try:
                detail = json.loads(row["detail"] or "{}")
            except (TypeError, ValueError):
                continue
            if not isinstance(detail, dict):
                continue
            ref = detail.get("survey_definition_ref") or detail.get("process_qualified_name")
            if not ref:
                continue
            out.append({"ref": ref, "when": row["ts"], "status": row["status"], "activity_id": row["id"],
                        "started_by": detail.get("started_by") or "", "by": detail.get("started_by_person") or ""})
        return out

    # ── board_summary — the By-analysis fast-read path ──────────────────
    #
    # See board_summary's CREATE TABLE comment above for the full design.
    # These two methods are the entire interface: a writer calls
    # `write_board_summary` once, at run completion, with the exact
    # dashboard dict `build_survey_results` would otherwise have to
    # recompute; a reader calls `get_board_summary` and gets that dict back
    # verbatim, or `None` when no summary has ever been written for this
    # board (the pre-existing expensive path is the only fallback then).
    def write_board_summary(
        self, entity_type: str, slug: str, board_id: str, summary: dict,
        source_run_at: str = "",
    ) -> None:
        """Persist `summary` (the exact dict `build_survey_results(...,
        board_id=board_id)` would return for this one board) as the fast-read
        row for (entity_type, slug, board_id).

        `source_run_at` is the `last_run_at` of the analysis run this summary
        reflects (from `get_analysis_last_run`) — the staleness anchor a
        reader compares against, NOT when this row was written. Callers that
        don't have a run timestamp handy (e.g. a lazy recompute-and-persist
        on the read path, which already has a fresh answer but has not
        necessarily also re-derived a run timestamp) may pass `""`; a reader
        then treats the summary as always-fresh-enough-to-use-once-written
        rather than comparing against a run it cannot name — see
        `get_board_summary`'s docstring.
        """
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO board_summary
                   (entity_type, slug, board_id, summary_json, source_run_at, computed_at)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(entity_type, slug, board_id) DO UPDATE SET
                     summary_json=excluded.summary_json,
                     source_run_at=excluded.source_run_at,
                     computed_at=excluded.computed_at""",
                (entity_type, slug, board_id, json.dumps(summary),
                 source_run_at or "", datetime.utcnow().isoformat()),
            )

    def get_board_summary(self, entity_type: str, slug: str, board_id: str) -> dict | None:
        """{"summary": dict, "source_run_at": str, "computed_at": str} for
        this board, or `None` if nothing has ever been written.

        Returns the raw row rather than deciding freshness itself — that
        comparison needs `get_analysis_last_run`'s answer for the board's own
        analysis_id(s), which is a different query this method has no
        opinion about; `build_survey_results` (workflows/analysis.py) is
        where the two are compared.
        """
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            row = conn.execute(
                "SELECT summary_json, source_run_at, computed_at FROM board_summary "
                "WHERE entity_type = ? AND slug = ? AND board_id = ?",
                (entity_type, slug, board_id),
            ).fetchone()
        if not row:
            return None
        try:
            summary = json.loads(row["summary_json"] or "{}")
        except (TypeError, ValueError):
            return None
        return {
            "summary": summary,
            "source_run_at": row["source_run_at"] or "",
            "computed_at": row["computed_at"] or "",
        }

    def get_analysis_last_run(
        self, entity_type: str, entity_slug: str, limit: int = 500,
    ) -> dict[str, dict]:
        """{analysis_id: {last_run_at, last_run_status}} for this entity's
        local AnalysisKind cards — the Analyses-card equivalent of
        get_survey_definition_last_activity() above, added the same day for
        the same reason (direct feedback: Analyses cards had no last-run
        signal at all, unlike Survey Definition cards).

        Generalized beyond repo (docs/Backlog.md: "Database/filesystem
        Analyses cards never showed a last-run/published badge" — the UI only
        ever fetched this for entity_type='repo', so database/filesystem
        cards could not show a badge no matter how many surveys had run).
        `entity_type` selects the step map via `_analysis_step_map()`/
        `_analysis_derived_sources()` above; the SQL and the attribution
        logic below are unchanged and identical for every entity_type.

        Reads TWO kinds of activity row, because an analysis can be invoked two
        ways and reading only one made almost everything look never-run:

        * operation='analysis_run' — the per-analysis "Run →" button.
        * operation='survey' — a Survey Definition run, whose detail records
          every step it executed. These are the NORMAL path (scheduled runs,
          "Run" on a survey card) and never write analysis_run rows. The whole
          database held 17 analysis_run rows against 116 survey rows, so every
          analysis on every repo reported "Never run" while its results sat in
          the findings tables and its annotations sat published — the card said
          "Never run" and "Published today" side by side.

        Each step's `re_analysis_step` key (recorded directly in `detail.steps`
        by survey_definition_executor as of this same change — previously only
        the step's qualifiedName was recorded, and callers had to assume its
        last `::`-separated segment equalled the re_analysis_step key, which
        held for repo's own authoring convention but is NOT guaranteed by
        anything in the schema; falls back to that same qualifiedName-suffix
        parse for historical rows that predate the field) is looked up in
        `_analysis_step_map(entity_type)`'s inversion.

        For repo, REPO_ANALYSIS_STEP_MAP partitions step keys across
        analyses — each key belongs to exactly one — so attribution is exact.
        For database, a single coarse step (e.g. "db_derived") is the source
        of SEVERAL analysis_catalog entries at once (see
        DATABASE_ANALYSIS_RE_STEP_MAP's docstring) — that fan-out is real and
        intentional, not a guess, so one step run credits every analysis_id
        it names, not just one.

        An analysis owning several step keys counts as run when ANY of them
        ran: it did real work then, and calling that "never run" is the larger
        error. `last_run_partial` says whether the run covered all its steps.
        """
        step_owner = self._step_key_to_analysis_ids(entity_type)
        owned_counts = {a: len(k) for a, k in _analysis_step_map(entity_type).items()}
        result: dict[str, dict] = {}

        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, ts, status, detail, operation, publish_run_id FROM activity_log "
                "WHERE entity_type = ? AND entity_slug = ? "
                "AND operation IN ('analysis_run', 'survey') "
                "ORDER BY ts DESC LIMIT ?",
                (entity_type, entity_slug, limit),
            ).fetchall()
        # The last run's publish word, from that run's proof rows (2026-10-14).
        proofs = self.publish_proofs([r["publish_run_id"] for r in rows if r["publish_run_id"]])
        # ONE reset read per call, shared by every row's pre-reset check (`_pre_reset_publish_proof`).
        reset_cache: dict = {}

        # step_runs: one row per step EXECUTION, written by the step-cost
        # observer on every path (survey, Run button, Prefect or local). It is
        # the record that exists when the activity_log survey row carries no
        # `steps` (measured 2026-10-13 on marquez: both 2026-10-11 surveys had
        # empty detail, so the card said "never run" / "predate per-step
        # recording" for cve_scan and dependency_support while the compile --
        # which reads the stored findings -- packed their real results).
        step_runs = self._step_run_times(entity_type, entity_slug)
        unattributable = 0
        for row in rows:
            try:
                detail = json.loads(row["detail"] or "{}")
            except (TypeError, ValueError):
                detail = {}
            if not isinstance(detail, dict):
                detail = {}
            if row["operation"] == "survey" and not (detail.get("steps") or []):
                # A real survey happened; its row names no steps. That is "we
                # cannot say which analyses ran", not "none did" -- UNLESS
                # step_runs recorded steps starting shortly before it ended,
                # in which case step_runs is the attribution (credited below).
                if not self._covered_by_step_runs(row["ts"], step_runs):
                    unattributable += 1
                continue

            if row["operation"] == "analysis_run":
                analysis_id = detail.get("analysis_id")
                # A DERIVED analysis runs steps it does not own, so this row is
                # also evidence that the owners of those steps just ran. Credited
                # here rather than at write time so the correction applies to
                # rows already in the log — measured 2026-09-09, an
                # architecture_diagram run had rewritten architecture_recovery's
                # data minutes earlier while its card still read ten days stale.
                # Newest-first, so this loses to any more recent row of the
                # source's own, exactly like the survey-step branch below.
                for source_id, keys in _analysis_derived_sources(
                        entity_type, analysis_id or "").items():
                    if source_id in result:
                        continue
                    result[source_id] = {
                        "last_run_at": row["ts"],
                        # The derived run's own status. It dispatched these steps,
                        # so if it failed we cannot claim the source succeeded.
                        "last_run_status": row["status"],
                        # Named distinctly from "analysis": nobody ran the source
                        # directly, and a reader deciding whether to trust this
                        # freshness should be able to see that.
                        "last_run_via": "derived",
                        "last_run_partial": len(keys) < owned_counts.get(source_id, 0),
                        "last_publish_failed": False,
                        "last_run_derived_from": analysis_id,
                    }
                if analysis_id and analysis_id not in result:
                    result[analysis_id] = {
                        "last_run_at": row["ts"], "last_run_status": row["status"],
                        "last_run_via": "analysis", "last_run_partial": False,
                        # True only when this run's auto-publish attempt
                        # (projects.py's run_single_analysis) actually failed —
                        # None (never attempted: unassigned, or no annotations)
                        # is NOT a failure and must not read as one. The
                        # frontend's ☁ Publish button uses this to decide
                        # whether it's a recovery action worth showing.
                        "last_publish_failed": detail.get("published") is False,
                        # Who a credential-override run (brief section 8) ran as, and the
                        # row's own statement that it is not retried; None for every other run.
                        "ran_as": detail.get("ran_as") or None,
                        "not_retried": detail.get("not_retried") or "",
                    }
                    if proofs.get(row["publish_run_id"] or ""):
                        result[analysis_id]["last_publish_proof"] = self._pre_reset_publish_proof(
                            proofs[row["publish_run_id"]], entity_slug, row["ts"], reset_cache)
                continue

            per_card = str(detail.get("survey_definition_ref") or "").startswith("synthetic::")
            ran: dict[str, list] = {}
            for step in (detail.get("steps") or []):
                # `re_analysis_step` is the real key, recorded directly since
                # this same change; a historical row that predates it falls
                # back to the qualifiedName-suffix parse repo always relied on.
                key = step.get("re_analysis_step") or str(step.get("step") or "").rsplit("::", 1)[-1]
                for owner in step_owner.get(key, []):
                    ran.setdefault(owner, []).append(step.get("status") or "")
            for analysis_id, statuses in ran.items():
                if analysis_id in result:
                    continue    # newest-first, so the first win stands
                result[analysis_id] = {
                    "last_run_at": detail.get("surveyed_at") or row["ts"],
                    # The steps' own status, not the survey's: a survey that
                    # errored elsewhere still ran this analysis successfully.
                    "last_run_status": "error" if any(s == "error" for s in statuses) else "ok",
                    # A per-card Run → runs as a one-analysis survey (`synthetic::` ref): "via survey" was literally
                    # true and misleading (W56), so it is named, with the survey row's id.
                    "last_run_via": "per_card" if per_card else "survey",
                    **({"last_run_survey_id": str(row["id"] or "")} if per_card else {}),
                    "last_run_partial": len(statuses) < owned_counts.get(analysis_id, 0),
                }
                if proofs.get(row["publish_run_id"] or ""):
                    # A run read back before the latest Egeria reset is history, never "published · read back".
                    result[analysis_id]["last_publish_proof"] = self._pre_reset_publish_proof(
                        proofs[row["publish_run_id"]], entity_slug, row["ts"], reset_cache)
        # Credit analyses whose steps have a step_runs row newer than (or
        # missing from) what the activity_log gave. Same ownership map, same
        # "any owned step ran counts" rule as the survey branch above.
        newest: dict[str, str] = {}
        for step_key, ts in step_runs:
            for owner in step_owner.get(step_key, []):
                newest.setdefault(owner, ts)   # step_runs is newest-first
        for analysis_id, ts in newest.items():
            have = result.get(analysis_id)
            if have and str(have.get("last_run_at") or "")[:19] >= ts[:19]:
                continue
            ran_keys = {k for k, t in step_runs
                        if t == ts and analysis_id in step_owner.get(k, [])}
            result[analysis_id] = {
                "last_run_at": ts,
                # step_runs rows are also written for a step that RAISED
                # (survey_orchestrator.py: record() sits outside the try, "a
                # step that RAISED is still measured") and carry no outcome, so
                # success is not claimed: the distinct word is "recorded".
                "last_run_status": "recorded",
                "last_run_via": "step_runs",
                "last_run_partial": len(ran_keys) < owned_counts.get(analysis_id, 0),
            }
        if unattributable:
            # Recorded against a reserved key rather than spread across every
            # analysis: the point is that we do not know which ones ran, and
            # marking them all "ran" would be the same lie in the other
            # direction. Callers read it to choose "not established" over
            # "never run" for analyses with no row of their own.
            result["__unattributed_surveys__"] = {
                "count": unattributable, "last_run_at": "", "last_run_status": "",
                "last_run_via": "", "last_run_partial": False,
            }
        return result

    def _step_run_times(self, entity_type: str, slug: str,
                        limit: int = 3000) -> list[tuple[str, str]]:
        """[(step_key, surveyed_at)] newest first from step_runs, [] if the
        table cannot be read (an older registry): absence of this source must
        fall back to the activity_log, never raise."""
        try:
            with self._conn() as conn:
                rows = conn.execute(
                    "SELECT step_key, surveyed_at FROM step_runs "
                    "WHERE entity_type = ? AND slug = ? "
                    "ORDER BY surveyed_at DESC LIMIT ?",
                    (entity_type, slug, limit),
                ).fetchall()
        except Exception:
            return []
        found = [(r["step_key"], str(r["surveyed_at"])) for r in rows if r["surveyed_at"]]
        if entity_type == "filesystem":
            # C1: a completed Egeria Folder Survey (report read back) is a run of filesystem_inventory, where Egeria leads.
            found = sorted(found + [("filesystem_inventory", ts) for ts in self._completed_native_survey_times(slug)],
                           key=lambda kv: kv[1], reverse=True)
            # TR-106: an RE-led walk keeps its totals on a stored survey row and writes no step run of its own: it is a run
            # of filesystem_inventory too, or the inventory reads "not measured" over a file system RE has walked.
            found = sorted(found + [("filesystem_inventory", ts) for ts in self._walk_survey_times(slug)],
                           key=lambda kv: kv[1], reverse=True)
        return found

    def _walk_survey_times(self, slug: str) -> list[str]:
        """`surveyed_at` of this file system's stored survey rows that carry the walk's totals (`total_files`) and are not an
        Egeria publish proof, newest first. Empty when it could not be read: nothing is credited on a guess."""
        try:
            return [str((r.get("survey_data") or {}).get("surveyed_at") or r.get("surveyed_at"))
                    for r in self.list_filesystem_surveys(slug)
                    if is_re_walk_row(r) and (r["survey_data"].get("surveyed_at") or r.get("surveyed_at"))]
        except Exception:
            return []

    def _completed_native_survey_times(self, slug: str) -> list[str]:
        """`surveyed_at` of the `egeria-native:*` rows of this file system whose engine action succeeded AND whose
        survey report was read back (a GUID, a read time and a stored count). A submitted, running, failed or
        report-less row proves nothing and credits nothing. Empty when Egeria is not what leads the file system: its
        inventory then reads RE's own walk rows, and a native run would credit a reader that has nothing of it."""
        from resource_explorer.native_survey_run import SUCCESS_STATUSES

        statuses = sorted(SUCCESS_STATUSES)
        try:
            with self._conn() as conn:
                rows = conn.execute(
                    "SELECT surveyed_at FROM step_runs WHERE entity_type = 'filesystem' AND slug = ? "
                    "AND step_key LIKE ? AND engine_action_guid <> '' "
                    f"AND engine_action_status IN ({', '.join('?' for _ in statuses)}) "
                    "AND COALESCE(survey_report_guid, '') <> '' AND COALESCE(report_read_at, '') <> '' "
                    "AND report_annotation_count IS NOT NULL ORDER BY surveyed_at DESC",
                    (slug, NATIVE_SURVEY_STEP_PREFIX + "%", *statuses),
                ).fetchall()
            if not rows:
                return []
            from resource_explorer import file_reach

            fs = self.get_filesystem(slug)
            if fs is None or file_reach.fork_for(self, fs).surveyor != file_reach.SURVEYOR_EGERIA:
                return []
        except Exception:
            return []
        return [str(r["surveyed_at"]) for r in rows if r["surveyed_at"]]

    @staticmethod
    def _covered_by_step_runs(survey_ts: str, step_runs: list[tuple[str, str]],
                              window_s: int = 7200) -> bool:
        """Whether some step_runs snapshot started within `window_s` before this
        survey row was written -- i.e. the survey's steps are on record."""
        from datetime import datetime, timezone

        def _t(v: str):
            try:
                d = datetime.fromisoformat(v)
            except ValueError:
                return None
            return d if d.tzinfo else d.replace(tzinfo=timezone.utc)

        end = _t(str(survey_ts))
        if end is None:
            return False
        for _, ts in step_runs:
            start = _t(ts)
            if start is not None and 0 <= (end - start).total_seconds() <= window_s:
                return True
        return False

    def analysis_run_activity_seconds(
        self, analysis_ids: list[str], *, status: str = "ok", limit: int = 2000,
    ) -> dict[str, list[tuple[float | None, float | None]]]:
        """{analysis_id: [(steps_seconds, publish_seconds), ...]} from
        `analysis_run` activity_log rows whose `detail` carries the per-phase
        split — added when `execute_and_record_analysis` started writing
        `steps_seconds`/`publish_seconds` into each terminal row's `detail`
        (the designer's ruling, 2026-09-13: wall clock belongs where someone
        is deciding, and always split). A row from before that change carries
        neither key and is skipped here, the same way a row whose `detail`
        fails to parse is skipped elsewhere in this class — absence of the
        instrumentation is not a zero-second measurement.

        Scoped to `analysis_ids` because every caller (today, just
        `estimate_run_cost`) already knows exactly which ids it needs — an
        analysis and its derived sources — cheaper than scanning every
        analysis in the log. `status` defaults to `'ok'`, the terminal status
        `execute_and_record_analysis` writes on success (`runs`' vocabulary
        calls the same thing 'succeeded').

        `publish_seconds` can be `None` inside an otherwise-qualifying row
        (`publish_mode: "not-attempted"` — no assigned Egeria project, or no
        annotations) — callers must drop those `None`s before taking a
        publish median rather than let a not-attempted run count as an
        instant one.
        """
        if not analysis_ids:
            return {}
        wanted = set(analysis_ids)
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT detail FROM activity_log WHERE operation = 'analysis_run' "
                "AND status = ? ORDER BY ts DESC LIMIT ?",
                (status, limit),
            ).fetchall()
        out: dict[str, list[tuple[float | None, float | None]]] = {
            aid: [] for aid in analysis_ids
        }
        for row in rows:
            try:
                detail = json.loads(row["detail"] or "{}")
            except (TypeError, ValueError):
                continue
            if not isinstance(detail, dict):
                continue
            aid = detail.get("analysis_id")
            if aid not in wanted:
                continue
            steps = detail.get("steps_seconds")
            publish = detail.get("publish_seconds")
            if steps is None and publish is None:
                continue  # pre-split row — carries neither, not a data point
            out[aid].append((steps, publish))
        return out

    @staticmethod
    def _step_key_to_analysis_ids(entity_type: str) -> dict[str, list[str]]:
        """Inverse of `_analysis_step_map(entity_type)`: step_key ->
        [analysis_id, ...]. A list, not a single id, because database's
        `DATABASE_ANALYSIS_RE_STEP_MAP` genuinely fans one step key out to
        several analysis_ids (e.g. "db_derived" -> six analyses) — unlike
        repo's REPO_ANALYSIS_STEP_MAP, which partitions the step-key space so
        this inversion happens to be 1:1 there. `setdefault(...).append(...)`
        preserves every owner rather than the dict-comprehension overwrite
        `_repo_analysis_step_map`'s own docstring warns can silently drop
        one when two analyses declare the same key by mistake."""
        out: dict[str, list[str]] = {}
        for analysis_id, keys in _analysis_step_map(entity_type).items():
            for key in keys:
                out.setdefault(key, []).append(analysis_id)
        return out

    def update_activity_status(
        self,
        entry_id: str,
        status: str,
        summary: str = "",
        detail: str = "",
        annotations: list[dict] | None = None,
        publish_run_id: str = "",
    ) -> None:
        """Finalise a 'running' activity entry.

        `publish_run_id` (added for background/deferred publish — run-in-
        background plan): the outbox run_id this entry's publish was enqueued
        under, when `detail`'s `published` is `"queued"`. Lets
        `complete_publish_run_if_done()` find this exact row later and flip it
        to `published: True`, without scanning every row's `detail` JSON.
        Empty (the default) leaves the column untouched, same CASE-guarded
        convention `summary`/`detail`/`annotations_json` already use — a
        caller with nothing to add must not erase what the entry already
        carried.

        `annotations` added 2026-09-02. Without it, every Analyses-card run
        wrote its entry with an empty annotations list while its summary said
        "N annotation(s)" — so GET /api/activity/rfas, which flattens
        entry["annotations"] and keeps the RequestForAction ones, could not
        see a single RFA produced by that path. Measured on `workshops`: the
        run produced 3 RequestForAction annotations ("No SECURITY.md found",
        "No CI configuration detected", "No license file detected") and the
        drawer count stayed at 1, where the 1 came from an older full survey.
        Two of the three had never been visible at all.

        Same defect tests/test_rfa_visibility.py documents for log_rfa, in a
        different writer — which is why that test did not catch it.

        An empty list is NOT written over an existing value: a caller with
        nothing to add must not erase what the entry already carried.
        """
        # default=str, not bare dumps: a single unserialisable field in one
        # annotation would otherwise raise here and lose the ENTIRE activity
        # update — status, summary and all — turning a successful run into a
        # crash report. Degrading one field to its repr is strictly better
        # than losing the record of what ran.
        anns_json = json.dumps(annotations, default=str) if annotations else ""
        with self._conn() as conn:
            conn.execute(
                "UPDATE activity_log SET status = ?, "
                "summary = CASE WHEN ? != '' THEN ? ELSE summary END, "
                "detail  = CASE WHEN ? != '' THEN ? ELSE detail  END, "
                "annotations_json = CASE WHEN ? != '' THEN ? ELSE annotations_json END, "
                "publish_run_id = CASE WHEN ? != '' THEN ? ELSE publish_run_id END "
                "WHERE id = ?",
                (status, summary, summary, detail, detail,
                 anns_json, anns_json, publish_run_id, publish_run_id, entry_id),
            )

    def tag_activity_publish_run(self, entry_id: str, publish_run_id: str) -> None:
        """Name the publish run an activity entry is about, so its publish word is read from that run's proof rows
        (`publish_proofs`). Never clears a tag."""
        if not entry_id or not publish_run_id:
            return
        with self._conn() as conn:
            conn.execute("UPDATE activity_log SET publish_run_id = ? WHERE id = ?", (publish_run_id, entry_id))

    def close_activity_if_running(self, entry_id: str, status: str, summary: str) -> bool:
        """Finalise an activity entry ONLY if it is still 'running'. Returns whether it closed one.

        For the queue worker, which closes the entry of any run it finishes: a handler that already wrote
        its own terminal status (analysis runs do) is left exactly as it wrote it, and an entry that was
        reconciled or finished elsewhere is never overwritten. The condition is in the UPDATE itself, so a
        concurrent finisher cannot be clobbered between a read and a write. `detail` is not touched.
        """
        if not entry_id:
            return False
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE activity_log SET status = ?, summary = ? WHERE id = ? AND status = 'running'",
                (status, summary, entry_id),
            )
        return (cur.rowcount or 0) > 0

    # reconcile_orphaned_running_activity() lived here briefly (2026-08-26) —
    # removed in favor of resource_explorer/run_reconciler.py's
    # ownership-based (pid + process-start-time) reconciliation, wired into
    # web/app.py's _lifespan(). This method's blanket "every running row is
    # orphaned on any startup" was unsafe: multiple RE processes routinely
    # share one database, so it would falsely resolve a peer's still-live
    # run out from under it.

    # ── RFA actions (local response tracking — see PATCH /api/activity/rfas/{rfa_id}
    # in web/routes/activity.py) ─────────────────────────────────────────────
    #
    # RFAs themselves aren't first-class rows — GET /rfas flattens
    # RequestForAction-tagged entries out of each activity_log row's
    # annotations_json at read time. This table is keyed on the same
    # synthetic id that flatten step mints positionally
    # (f"{entry_id}::{annotation_index}"), and overlays a real, updatable
    # status/assignee/defer/resolution onto each flattened RFA.
    #
    # Egeria ToDo sync (docs/rfa-egeria-todo-followup.md, decided
    # 2026-08-15/implemented 2026-08-16): activity_status/due_time/
    # start_time/priority mirror ToDoProperties directly (Egeria's own
    # ACTIVITY_STATUS vocabulary — REQUESTED/WAITING/IN_PROGRESS/COMPLETED/
    # etc.) alongside rfa_status/defer_until (RE's own friendly verbs —
    # open/deferred/reassigned/completed — still the API/frontend's wire
    # contract, unchanged this pass). One translation seam, in
    # web/routes/activity.py, maps friendly verb -> activity_status exactly
    # once; rfa_egeria_sync.py (the module that actually talks to Egeria)
    # reads activity_status/due_time straight through, no re-translation.
    # egeria_todo_guid/synced_at/sync_error track the real Egeria ToDo this
    # row is synced with, per the "local write is authoritative, Egeria
    # call attempted non-blocking, both-direction reconciliation" sync
    # design in that doc.

    def upsert_rfa_action(
        self,
        rfa_id: str,
        entry_id: str,
        annotation_index: int,
        status: str,
        activity_status: str,
        assignee: str = "",
        defer_until: str = "",
        start_time: str = "",
        priority: int = 0,
        resolution_note: str = "",
    ) -> None:
        """Local write — authoritative for the API response regardless of
        Egeria's reachability (sync mechanics point 1). Callers attempt the
        matching Egeria sync (rfa_egeria_sync.sync_rfa_action) separately,
        after this write succeeds.

        `status` (RE's friendly verb — open/deferred/reassigned/completed,
        the drawer's own wire contract, unchanged) and `activity_status`
        (Egeria's real ToDoProperties.activityStatus value the route maps
        it to — see activity.py's _STATUS_TO_ACTIVITY_STATUS) are stored
        separately, not derived from one another here — the translation
        happens exactly once, at the route layer, not duplicated into the
        registry. `defer_until` is stored verbatim under both its original
        column and `due_time` (same value/semantics, no translation
        needed — due_time is just the ToDoProperties-named read path
        rfa_egeria_sync.py uses)."""
        updated_at = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO rfa_actions
                   (id, entry_id, annotation_index, rfa_status, activity_status,
                    assignee, defer_until, due_time, start_time, priority,
                    resolution_note, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET
                     rfa_status=excluded.rfa_status,
                     activity_status=excluded.activity_status,
                     assignee=excluded.assignee,
                     defer_until=excluded.defer_until,
                     due_time=excluded.due_time,
                     start_time=excluded.start_time,
                     priority=excluded.priority,
                     resolution_note=excluded.resolution_note,
                     updated_at=excluded.updated_at""",
                (
                    rfa_id, entry_id, annotation_index, status, activity_status,
                    assignee, defer_until, defer_until, start_time, priority,
                    resolution_note, updated_at,
                ),
            )

    def upsert_rfa_note(self, rfa_id: str, entry_id: str, annotation_index: int, notes: str) -> None:
        """Real, persisted free-text notes on an RFA — addable independent
        of any status change (unlike resolution_note, recorded only when
        completing). Real bug fixed 2026-08-16: the drawer's "Record answer"
        button previously called a purely client-side, in-memory logOp() —
        never a backend call, so nothing survived a page reload. Upserts a
        fresh row (status defaults to 'open'/'REQUESTED') when this RFA has
        no prior response-action row yet — a note can be the first
        interaction with an RFA, not just something added after Defer/
        Reassign/Complete."""
        updated_at = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO rfa_actions (id, entry_id, annotation_index, notes, updated_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET notes=excluded.notes, updated_at=excluded.updated_at""",
                (rfa_id, entry_id, annotation_index, notes, updated_at),
            )

    def get_rfa_action(self, rfa_id: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM rfa_actions WHERE id = ?", (rfa_id,)
            ).fetchone()
        return dict(row) if row else None

    def list_rfa_action_overrides(self) -> dict[str, dict]:
        """All rfa_actions rows, keyed by id — used to overlay live status
        onto the read-time-flattened RFA list without a per-row query."""
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM rfa_actions").fetchall()
        return {r["id"]: dict(r) for r in rows}

    # ── RFA dismissals ──────────────────────────────────────────────────
    # See the rfa_dismissals DDL above for why this is a content-keyed table
    # of its own rather than another rfa_status on rfa_actions.

    RFA_DISMISSAL_REASONS = ("not_applicable", "wont_do")

    # Subject of a dismissal for an RFA that belongs to no resource (a sweep
    # summary, a publish-queue alert). It is an explicit marker, never an
    # empty slug: the key still carries the RFA's producer (analysis_name) and
    # its own summary, so it matches that one finding and nothing else.
    RFA_SYSTEM_SCOPE = "__system__"

    @classmethod
    def rfa_dismissal_subject(cls, entry: dict, ann: dict, member: dict | None) -> tuple[str, str, str, str]:
        """(entity_type, entity_slug, analysis_name, summary_key) for an RFA's dismissal.

        The one place the listing, the dismiss route and the sweep derive it, so
        they cannot drift. An RFA that belongs to a resource keys on that
        resource. One that belongs to none (empty slug) is keyed under the
        explicit system scope marker plus its producer (the entry's operation
        and analysis name) and its own summary, so it matches only that finding:
        never every resource-less RFA, and never any resource's RFA."""
        slug = entry.get("entity_slug", "") or ""
        analysis = ann.get("analysis_name", "") or ""
        summary = (member or ann).get("summary", "") or ann.get("summary", "") or ""
        if not slug.strip():
            slug = cls.RFA_SYSTEM_SCOPE
            analysis = f"{entry.get('operation', '') or 'rfa'}:{analysis}"
        return entry.get("entity_type", ""), slug, analysis, summary

    @staticmethod
    def rfa_dismissal_key(
        entity_type: str, entity_slug: str, analysis_name: str, summary_key: str
    ) -> str:
        """The one place the content key is derived.

        Both the write path (dismiss_rfa) and the read path
        (active_rfa_dismissals) call this — a dismissal that hashed
        differently from the lookup that has to find it would suppress
        nothing, silently, with no error anywhere. One function, so the two
        cannot drift apart.

        Whitespace-normalised and case-folded so a summary that gains a
        trailing space between runs still matches; NOT otherwise fuzzy (see
        the known limit in the DDL comment)."""
        parts = [
            (entity_type or "").strip().lower(),
            (entity_slug or "").strip().lower(),
            (analysis_name or "").strip().lower(),
            " ".join((summary_key or "").split()).lower(),
        ]
        return hashlib.sha256("\u001f".join(parts).encode("utf-8")).hexdigest()[:32]

    def dismiss_rfa(
        self,
        entity_type: str,
        entity_slug: str,
        analysis_name: str,
        summary_key: str,
        reason: str,
        note: str = "",
        created_by: str = "",
    ) -> dict:
        """Record that a finding is not going to be acted on here.

        Re-dismissing a previously cleared dismissal reinstates it in place
        (same row, cleared_at/cleared_by blanked, created_at restamped)
        rather than accumulating a second row for the same finding — the
        table answers "is this suppressed right now", and one finding has one
        answer.

        Raises ValueError on an unknown reason: an unrecognised value would
        otherwise be stored and then never match any filter, which is the
        silent-no-op shape this whole table exists to avoid."""
        if reason not in self.RFA_DISMISSAL_REASONS:
            raise ValueError(
                f"Unknown dismissal reason {reason!r} — expected one of "
                f"{', '.join(self.RFA_DISMISSAL_REASONS)}"
            )
        if not (entity_slug or "").strip():
            raise ValueError("entity_slug is required — a dismissal with no subject matches everything")
        if entity_slug.strip() == self.RFA_SYSTEM_SCOPE and not (
            (analysis_name or "").strip() and (summary_key or "").strip()
        ):
            # A system-scope dismissal is only specific because of its producer and summary;
            # without both it would suppress every resource-less RFA.
            raise ValueError(
                "a system-scope dismissal needs both analysis_name and summary_key "
                "— without them it matches every RFA that has no resource"
            )
        did = self.rfa_dismissal_key(entity_type, entity_slug, analysis_name, summary_key)
        now = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO rfa_dismissals
                       (id, entity_type, entity_slug, analysis_name, summary_key,
                        reason, note, created_by, created_at, cleared_at, cleared_by)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '', '')
                   ON CONFLICT(id) DO UPDATE SET
                       reason = excluded.reason,
                       note = excluded.note,
                       created_by = excluded.created_by,
                       created_at = excluded.created_at,
                       cleared_at = '',
                       cleared_by = ''""",
                (did, entity_type, entity_slug, analysis_name, summary_key,
                 reason, note, created_by, now),
            )
            row = conn.execute("SELECT * FROM rfa_dismissals WHERE id = ?", (did,)).fetchone()
        return dict(row)

    def clear_rfa_dismissal(self, dismissal_id: str, cleared_by: str = "") -> dict | None:
        """Reverse a dismissal, keeping the record.

        Returns the updated row, or None if no such dismissal exists —
        distinguishable by the caller from "cleared it", so a stale id
        reports as not-found instead of as success. Clearing an
        already-cleared dismissal is a no-op that still returns the row."""
        now = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM rfa_dismissals WHERE id = ?", (dismissal_id,)
            ).fetchone()
            if row is None:
                return None
            if not (row["cleared_at"] or ""):
                conn.execute(
                    "UPDATE rfa_dismissals SET cleared_at = ?, cleared_by = ? WHERE id = ?",
                    (now, cleared_by, dismissal_id),
                )
                row = conn.execute(
                    "SELECT * FROM rfa_dismissals WHERE id = ?", (dismissal_id,)
                ).fetchone()
        return dict(row)

    def active_rfa_dismissals(self) -> dict[str, dict]:
        """Currently-suppressing dismissals, keyed by content key.

        Only rows with an empty cleared_at — a cleared dismissal stays in the
        table as history and must not go on suppressing anything."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM rfa_dismissals WHERE COALESCE(cleared_at, '') = ''"
            ).fetchall()
        return {r["id"]: dict(r) for r in rows}

    def list_rfa_dismissals(self, include_cleared: bool = False) -> list[dict]:
        """Every dismissal, newest first — the listing a future admin surface
        reads to review and reverse past decisions. Cleared ones are excluded
        by default so the common read is "what is suppressed now"."""
        sql = "SELECT * FROM rfa_dismissals"
        if not include_cleared:
            sql += " WHERE COALESCE(cleared_at, '') = ''"
        sql += " ORDER BY created_at DESC"
        with self._conn() as conn:
            rows = conn.execute(sql).fetchall()
        return [dict(r) for r in rows]

    def mark_rfa_synced(self, rfa_id: str, egeria_todo_guid: str) -> None:
        """Record a successful Egeria ToDo sync — clears any prior
        sync_error (a retry that finally succeeds shouldn't keep showing
        stale failure state)."""
        synced_at = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            conn.execute(
                "UPDATE rfa_actions SET egeria_todo_guid = ?, synced_at = ?, sync_error = '' WHERE id = ?",
                (egeria_todo_guid, synced_at, rfa_id),
            )

    def mark_rfa_sync_error(self, rfa_id: str, error: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE rfa_actions SET sync_error = ? WHERE id = ?",
                (error, rfa_id),
            )

    def list_unsynced_rfa_actions(self) -> list[dict]:
        """Rows needing a write-direction sync retry (reconciliation pass,
        write direction) — never synced yet, or synced but a later local
        write failed to propagate."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM rfa_actions WHERE egeria_todo_guid = '' OR sync_error != ''"
            ).fetchall()
        return [dict(r) for r in rows]

    def list_synced_rfa_actions(self) -> list[dict]:
        """Rows with a real Egeria ToDo behind them — read-direction
        reconciliation pulls each one's current remote state and reconciles
        it against these local rows."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM rfa_actions WHERE egeria_todo_guid != '' AND sync_error = ''"
            ).fetchall()
        return [dict(r) for r in rows]

    def update_rfa_from_remote(
        self, rfa_id: str, activity_status: str, due_time: str = "", start_time: str = "", priority: int = 0,
    ) -> None:
        """Read-direction reconciliation write — a change made by another
        Egeria client (not through RE's own drawer) is pulled in here.
        Doesn't touch egeria_todo_guid/sync_error (those are write-direction
        bookkeeping); does bump updated_at/synced_at since this is a real,
        confirmed-current state refresh."""
        now = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            conn.execute(
                "UPDATE rfa_actions SET activity_status = ?, due_time = ?, start_time = ?, "
                "priority = ?, updated_at = ?, synced_at = ? WHERE id = ?",
                (activity_status, due_time, start_time, priority, now, now, rfa_id),
            )

    def mark_rfa_notelog(self, rfa_id: str, notelog_guid: str) -> None:
        """Cache the Egeria NoteLog GUID created on this RFA's ToDo, so
        later note edits reuse it instead of creating a new NoteLog every
        time (rfa_egeria_sync.sync_rfa_note)."""
        with self._conn() as conn:
            conn.execute(
                "UPDATE rfa_actions SET egeria_notelog_guid = ? WHERE id = ?",
                (notelog_guid, rfa_id),
            )

    def mark_rfa_note_synced(self, rfa_id: str, notes_value: str) -> None:
        """Record that `notes_value` was successfully pushed to Egeria as
        an ActivityEntry — the comparison point for "has this note text
        already been synced" (sync_rfa_note skips re-pushing an unchanged
        note as a duplicate ActivityEntry)."""
        with self._conn() as conn:
            conn.execute(
                "UPDATE rfa_actions SET notes_synced_value = ?, notes_sync_error = '' WHERE id = ?",
                (notes_value, rfa_id),
            )

    def mark_rfa_note_sync_error(self, rfa_id: str, error: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE rfa_actions SET notes_sync_error = ? WHERE id = ?",
                (error, rfa_id),
            )

    def list_unsynced_rfa_notes(self) -> list[dict]:
        """Rows with a real ToDo, real note text, and that note text not
        yet (successfully) pushed to Egeria — write-direction retry target
        for sync_rfa_note, mirroring list_unsynced_rfa_actions' shape for
        the status/ToDo sync. A note added before any status action ever
        ran (no egeria_todo_guid yet) is correctly excluded here — it picks
        up automatically once a later Defer/Reassign/Complete creates the
        ToDo and the next reconciliation pass runs."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM rfa_actions WHERE egeria_todo_guid != '' AND notes != '' "
                "AND notes != notes_synced_value"
            ).fetchall()
        return [dict(r) for r in rows]

    def update_governance_state(self, entity_type: str, slug: str, state: str) -> None:
        """Update the governance state of a registered resource."""
        slug = self._normalize_slug(slug)
        table_map = {
            "repo": "projects",
            "database": "databases",
            "filesystem": "file_systems"
        }
        table = table_map.get(entity_type)
        if not table:
            raise ValueError(f"Unknown entity_type: {entity_type}")
        with self._conn() as conn:
            conn.execute(f"UPDATE {table} SET governance_state = ? WHERE slug = ?", (state, slug))

    def list_annotation_types(self) -> list[dict]:
        """List all annotation types in the registry."""
        with self._conn() as conn:
            rows = conn.execute(
                """SELECT annotation_type, display_name, description, properties, egeria_type, python_class
                   FROM annotation_types
                   ORDER BY annotation_type"""
            ).fetchall()
        result = []
        for r in rows:
            d = dict(r)
            try:
                d["properties"] = json.loads(d["properties"] or "[]")
            except Exception:
                d["properties"] = []
            result.append(d)
        return result

    def get_annotation_type(self, annotation_type: str) -> dict | None:
        """Get a single annotation type by name."""
        with self._conn() as conn:
            row = conn.execute(
                """SELECT annotation_type, display_name, description, properties, egeria_type, python_class
                   FROM annotation_types
                   WHERE annotation_type = ?""",
                (annotation_type,),
            ).fetchone()
        if not row:
            return None
        d = dict(row)
        try:
            d["properties"] = json.loads(d["properties"] or "[]")
        except Exception:
            d["properties"] = []
        return d

    def register_annotation_type(
        self,
        annotation_type: str,
        display_name: str,
        description: str = "",
        properties: list[str] | str = "[]",
        egeria_type: str = "",
        python_class: str = "",
    ) -> None:
        """Register a new annotation type."""
        if isinstance(properties, list):
            properties_str = json.dumps(properties)
        else:
            properties_str = properties
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO annotation_types (
                    annotation_type, display_name, description, properties, egeria_type, python_class
                ) VALUES (?, ?, ?, ?, ?, ?)""",
                (annotation_type, display_name, description, properties_str, egeria_type, python_class),
            )

    def update_annotation_type(
        self,
        annotation_type: str,
        display_name: str,
        description: str = "",
        properties: list[str] | str = "[]",
        egeria_type: str = "",
        python_class: str = "",
    ) -> None:
        """Update an existing annotation type."""
        if isinstance(properties, list):
            properties_str = json.dumps(properties)
        else:
            properties_str = properties
        with self._conn() as conn:
            conn.execute(
                """UPDATE annotation_types
                   SET display_name = ?, description = ?, properties = ?, egeria_type = ?, python_class = ?
                   WHERE annotation_type = ?""",
                (display_name, description, properties_str, egeria_type, python_class, annotation_type),
            )

    def delete_annotation_type(self, annotation_type: str) -> None:
        """Delete an annotation type from the registry."""
        with self._conn() as conn:
            conn.execute(
                "DELETE FROM annotation_types WHERE annotation_type = ?",
                (annotation_type,),
            )

    # ── project group management ─────────────────────────────────────────────

    def create_group(self, slug: str, display_name: str, description: str = "") -> None:
        """Create (or rename) an umbrella project group."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO project_groups (slug, display_name, description, created_at) "
                "VALUES (?, ?, ?, ?) "
                "ON CONFLICT (slug) DO UPDATE SET "
                "display_name = excluded.display_name, description = excluded.description, "
                "created_at = excluded.created_at",
                (slug, display_name, description, datetime.utcnow().isoformat()),
            )

    def get_group(self, slug: str) -> ProjectGroup | None:
        """Retrieve a project group by slug."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM project_groups WHERE slug = ?", (slug,)).fetchone()
        return ProjectGroup(**dict(row)) if row else None

    def list_groups(self) -> list[ProjectGroup]:
        """List all project groups."""
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM project_groups ORDER BY display_name").fetchall()
        return [ProjectGroup(**dict(r)) for r in rows]

    class GroupMembersChanged(ValueError):
        """`delete_group(expected_members=...)` found members other than the ones the caller checked."""

        def __init__(self, added: set, gone: set):
            self.added, self.gone = added, gone
            super().__init__(f"the group's members changed: added {sorted(added)}, gone {sorted(gone)}")

    def delete_group(self, slug: str, expected_members: "set[tuple[str, str]] | None" = None) -> int:
        """Delete a group. Member resources are ungrouped, not removed.

        `expected_members` ({(entity_type, slug)}) is the set the caller checked (Brief T round 3: a group delete
        detaches each member's Folio membership, so each is access-checked first). Read again in the SAME
        transaction as the delete; any difference raises `GroupMembersChanged` and nothing changes, so a member
        added after the check is never ungrouped unchecked."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            if expected_members is not None:
                now = {(t, r["slug"]) for t, table in (("repo", "projects"), ("database", "databases"),
                                                       ("filesystem", "file_systems"))
                       for r in conn.execute(f"SELECT slug FROM {table} WHERE group_slug = ?",  # noqa: S608
                                             (slug,)).fetchall()}
                expected = {(t, self._normalize_slug(s)) for t, s in expected_members}
                if now != expected:
                    raise self.GroupMembersChanged(now - expected, expected - now)
            # Ungroup the resources in this group. With `expected_members`, ONLY those: on Postgres a member committed
            # by another transaction after the check above would otherwise be swept up by these UPDATEs (READ
            # COMMITTED re-evaluates the WHERE), ungrouped without its check.
            for t, table in (("repo", "projects"), ("database", "databases"), ("filesystem", "file_systems")):
                if expected_members is None:
                    conn.execute(f"UPDATE {table} SET group_slug = '' WHERE group_slug = ?", (slug,))  # noqa: S608
                    continue
                for s_ in sorted(m for k, m in expected if k == t):
                    conn.execute(f"UPDATE {table} SET group_slug = '' WHERE group_slug = ? AND slug = ?",  # noqa: S608
                                 (slug, s_))
            cursor = conn.execute("DELETE FROM project_groups WHERE slug = ?", (slug,))
            return cursor.rowcount

    def record_group_change(self, entity_type: str, entity_slug: str, group_slug: str, author: str,
                            changed_at: str | None = None) -> str:
        """Append who changed a resource's group and when; returns the timestamp. The author is the
        signed-in person, resolved by the route from the session (never the request body)."""
        if not author:
            raise ValueError("a group change needs an author")
        now = changed_at or datetime.utcnow().isoformat(timespec="seconds")
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO group_changes (entity_type, entity_slug, group_slug, author, changed_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (entity_type, self._normalize_slug(entity_slug), group_slug or "", author, now))
        return now

    def list_group_changes(self, entity_type: str, entity_slug: str) -> list[dict]:
        """Every group change recorded for one resource, oldest first."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, entity_type, entity_slug, group_slug, author, changed_at FROM group_changes "
                "WHERE entity_type = ? AND entity_slug = ? ORDER BY id",
                (entity_type, self._normalize_slug(entity_slug))).fetchall()
        return [dict(r) for r in rows]

    # ── Resource scope events (append-only; the selection record, brief 2a) ──

    SCOPE_KINDS = ("folder", "file")        # file types are a measurement, not a choice
    SCOPE_CHOICES = ("include", "leave_out", "")
    #: Kinds that are NOT scope, sharing the same signed append-only record, each with its own choices.
    #: `measure`: Curate's publish table, Publish | Keep in RE per declared measure (publish_table.py).
    #: `current_resource_scope` reads SCOPE_KINDS only, so these never count as scope.
    #: `fs_folder_description` / `fs_data_class`: a person's verdict on a file system's proposals (fs_review.py).
    OTHER_CHOICE_KINDS: ClassVar[dict[str, tuple[str, ...]]] = {
        "measure": ("publish", "keep"),
        "fs_folder_description": ("confirm", "reject"),
        "fs_data_class": ("confirm", "reject"),
        # DVA: a person's verdict on a database column's data-class match (db_review.py). Sent to Egeria only on Send.
        "db_data_class": ("confirm", "reject"),
        # F1 step 2: the layout profiles a file system's owner chose (layout_profile_choice.py); one row per profile.
        "fs_layout_profile": ("chosen",),
        # RE layout L4: a person's publish or withdraw of a chosen profile to Egeria (layout_publish.py). RE's record of
        # the press; what exists is always read from Egeria.
        "fs_layout_publish": ("published", "withdrawn")}

    def append_resource_scope_event(self, resource_type: str, slug: str, *, locator: str, kind: str,
                                    choice: str = "", action: str = "set", source: str = "person",
                                    proposal_rule: str = "", reason: str = "", author: str,
                                    changed_at: str | None = None) -> None:
        """Append one choice (or its clearing) for one locator; see `append_resource_scope_events`."""
        self.append_resource_scope_events(resource_type, slug, author=author, events=[{
            "locator": locator, "kind": kind, "choice": choice, "action": action, "source": source,
            "proposal_rule": proposal_rule, "reason": reason, "changed_at": changed_at}])

    def append_resource_scope_events(self, resource_type: str, slug: str, *, author: str,
                                     events: list[dict]) -> int:
        """Append a batch of choices in ONE transaction: all of them or none. Never updates or removes a
        row; the newest row for a locator is the current choice. A clear is a row with action 'clear' and
        choice '', so who cleared it and when is kept. Every event is checked before the first insert, and
        a failure during the writes discards the connection's uncommitted work. Returns how many were
        written."""
        if not author:
            raise ValueError("a scope choice needs an author")
        slug = self._normalize_slug(slug)
        rows = []
        for e in events:
            kind, action, source = e.get("kind", ""), e.get("action") or "set", e.get("source") or "person"
            choice = e.get("choice") or ""
            if kind not in self.SCOPE_KINDS and kind not in self.OTHER_CHOICE_KINDS:
                raise ValueError(f"unknown kind {kind!r}")
            if action not in ("set", "clear"):
                raise ValueError(f"unknown action {action!r}")
            allowed = self.OTHER_CHOICE_KINDS.get(kind, ("include", "leave_out"))
            if action == "set" and choice not in allowed:
                raise ValueError(f"unknown choice {choice!r}")
            if source not in ("person", "proposal"):
                raise ValueError(f"unknown source {source!r}")
            rows.append((resource_type, slug, e.get("locator") or "", kind, "" if action == "clear" else choice,
                         action, source, e.get("proposal_rule") or "", e.get("reason") or "", author,
                         e.get("changed_at") or datetime.utcnow().isoformat(timespec="seconds")))
        with self._conn() as conn:
            for r in rows:
                conn.execute(
                    """INSERT INTO resource_scope_events
                       (resource_type, resource_slug, locator, kind, choice, action, source,
                        proposal_rule, reason, author, changed_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", r)
        return len(rows)

    def list_resource_scope_events(self, resource_type: str, slug: str) -> list[dict]:
        """Every scope event for one resource, oldest first."""
        slug = self._normalize_slug(slug)
        with self._conn() as conn:
            rows = conn.execute(
                """SELECT id, resource_type, resource_slug, locator, kind, choice, action, source,
                          proposal_rule, reason, author, changed_at
                   FROM resource_scope_events WHERE resource_type = ? AND resource_slug = ? ORDER BY id""",
                (resource_type, slug)).fetchall()
        return [dict(r) for r in rows]

    def newest_resource_scope_choices(self, resource_type: str, slug: str, *, kinds: tuple[str, ...],
                                      choices: tuple[str, ...]) -> list[dict]:
        """For each (kind, locator): its newest event AMONG the events whose kind is in `kinds` and whose choice is in
        `choices` (TR-107 S3 P2). A later event of another kind or choice on the same locator (a clear, a scope choice)
        never hides an earlier one that matches. Ordered by each key's FIRST matching event, the order a dict filled from
        `list_resource_scope_events` oldest first keeps. Same columns as `list_resource_scope_events`."""
        if not kinds or not choices:
            return []
        slug = self._normalize_slug(slug)
        k_marks, c_marks = ", ".join("?" for _ in kinds), ", ".join("?" for _ in choices)
        with self._conn() as conn:
            rows = conn.execute(
                f"""SELECT e.id, e.resource_type, e.resource_slug, e.locator, e.kind, e.choice, e.action, e.source,
                           e.proposal_rule, e.reason, e.author, e.changed_at
                    FROM resource_scope_events e
                    JOIN (SELECT kind, locator, MAX(id) AS last_id, MIN(id) AS first_id
                          FROM resource_scope_events
                          WHERE resource_type = ? AND resource_slug = ?
                            AND kind IN ({k_marks}) AND choice IN ({c_marks})
                          GROUP BY kind, locator) g
                      ON e.id = g.last_id
                    ORDER BY g.first_id""",  # noqa: S608 -- only "?" marks are interpolated
                (resource_type, slug, *kinds, *choices)).fetchall()
        return [dict(r) for r in rows]

    def current_resource_scope(self, resource_type: str, slug: str) -> dict[str, dict]:
        """locator -> its newest event. A cleared locator is present with choice '' (so the screen can say
        who cleared it); a locator never touched is absent."""
        out: dict[str, dict] = {}
        for ev in self.list_resource_scope_events(resource_type, slug):
            if ev["kind"] not in self.SCOPE_KINDS:
                continue     # legacy rows (e.g. file_type) are ignored: nothing writes them, none can be counted or published
            out[ev["locator"]] = ev
        return out

    def set_project_group(self, resource_slug: str, group_slug: str) -> None:
        """Assign a repository to a group."""
        resource_slug = self._normalize_slug(resource_slug)
        group_slug = self._normalize_slug(group_slug) if group_slug else ""
        with self._conn() as conn:
            conn.execute("UPDATE projects SET group_slug = ? WHERE slug = ?", (group_slug, resource_slug))

    def set_database_group(self, database_slug: str, group_slug: str) -> None:
        """Assign a database to a group."""
        database_slug = self._normalize_slug(database_slug)
        group_slug = self._normalize_slug(group_slug) if group_slug else ""
        with self._conn() as conn:
            conn.execute("UPDATE databases SET group_slug = ? WHERE slug = ?", (group_slug, database_slug))

    def set_filesystem_group(self, filesystem_slug: str, group_slug: str) -> None:
        """Assign a filesystem to a group."""
        filesystem_slug = self._normalize_slug(filesystem_slug)
        group_slug = self._normalize_slug(group_slug) if group_slug else ""
        with self._conn() as conn:
            conn.execute("UPDATE file_systems SET group_slug = ? WHERE slug = ?", (group_slug, filesystem_slug))

    def list_projects_in_group(self, group_slug: str) -> list[Project]:
        """List all repositories assigned to a group."""
        group_slug = self._normalize_slug(group_slug)
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM projects WHERE group_slug = ? ORDER BY display_name",
                (group_slug,),
            ).fetchall()
        return [self._row_to_project(r) for r in rows]

    def list_databases_in_group(self, group_slug: str) -> list[DatabaseEntity]:
        """List all databases assigned to a group."""
        group_slug = self._normalize_slug(group_slug)
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM databases WHERE group_slug = ? ORDER BY display_name",
                (group_slug,),
            ).fetchall()
        return [self._row_to_database(r) for r in rows]

    def list_filesystems_in_group(self, group_slug: str) -> list[FileSystemEntity]:
        """List all filesystems assigned to a group."""
        group_slug = self._normalize_slug(group_slug)
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM file_systems WHERE group_slug = ? ORDER BY display_name",
                (group_slug,),
            ).fetchall()
        return [self._row_to_filesystem(r) for r in rows]

    def get_group_aggregate_stats(self, group_slug: str) -> dict:
        """Sum the latest stats snapshot across every member of a group."""
        group_slug = self._normalize_slug(group_slug)
        repos = self.list_projects_in_group(group_slug)
        dbs = self.list_databases_in_group(group_slug)
        fss = self.list_filesystems_in_group(group_slug)

        totals = {
            "project_count": len(repos),
            "database_count": len(dbs),
            "filesystem_count": len(fss),
            "stars": 0, "forks": 0, "watchers": 0, "open_issues": 0,
            "commits_30d": 0, "commits_90d": 0,
            "contributors_count": 0,
            "languages": {},
            "db_schema_count": 0, "db_table_count": 0, "db_column_count": 0,
            "fs_file_count": 0, "fs_data_file_count": 0,
        }
        for r in repos:
            snap = self.get_latest_project_stats(r.slug)
            if snap:
                for key in ("stars", "forks", "watchers", "open_issues", "commits_30d", "commits_90d"):
                    totals[key] += snap.get(key) or 0
                totals["contributors_count"] = max(totals["contributors_count"], snap.get("contributors_count") or 0)
                lang = snap.get("primary_language")
                if lang:
                    totals["languages"][lang] = totals["languages"].get(lang, 0) + 1
        
        for db in dbs:
            totals["db_schema_count"] += getattr(db, "schema_count", 0) or 0
            totals["db_table_count"] += getattr(db, "table_count", 0) or 0
            totals["db_column_count"] += getattr(db, "column_count", 0) or 0

        for fs in fss:
            totals["fs_file_count"] += getattr(fs, "file_count", 0) or 0
            totals["fs_data_file_count"] += getattr(fs, "data_file_count", 0) or 0

        return totals


def _repo_analysis_step_map() -> dict:
    """REPO_ANALYSIS_STEP_MAP, fetched lazily.

    repo_survey_definition_adapter imports this module at import time, so a
    module-level import here would close the cycle.
    """
    try:
        from resource_explorer.surveyors.repo_survey_definition_adapter import (
            REPO_ANALYSIS_STEP_MAP,
        )
    except ImportError:  # pragma: no cover - defensive
        return {}
    return REPO_ANALYSIS_STEP_MAP


def _analysis_step_map(entity_type: str) -> dict[str, list[str]]:
    """analysis_id -> [re_analysis_step keys] for `entity_type`, fetched
    lazily (same import-cycle reason as `_repo_analysis_step_map` above).

    Added alongside the database/filesystem last-activity endpoints
    (docs/Backlog.md: "Database/filesystem Analyses cards never showed a
    last-run/published badge") to generalize `get_analysis_last_run` beyond
    repo. `entity_type` values outside this map (or an import failure)
    return `{}` — an entity_type with no step map simply attributes no
    survey rows, same as repo behaved before REPO_ANALYSIS_STEP_MAP existed.
    """
    if entity_type == "repo":
        return _repo_analysis_step_map()
    if entity_type == "database":
        try:
            from resource_explorer.surveyors.database.survey_definition_adapter import (
                DATABASE_ANALYSIS_RE_STEP_MAP,
            )
        except ImportError:  # pragma: no cover - defensive
            return {}
        return DATABASE_ANALYSIS_RE_STEP_MAP
    if entity_type == "filesystem":
        try:
            from resource_explorer.surveyors.filesystem.survey_definition_adapter import (
                FILESYSTEM_ANALYSIS_STEP_MAP,
            )
        except ImportError:  # pragma: no cover - defensive
            return {}
        return FILESYSTEM_ANALYSIS_STEP_MAP
    return {}


def _analysis_derived_sources(entity_type: str, analysis_id: str) -> dict[str, list[str]]:
    """{source_analysis_id: [step_keys]} that `analysis_id` derives from, for
    `entity_type` — repo's `architecture_diagram`-derives-from-
    `architecture_recovery` pattern (see repo_analysis_derived_sources).
    Database and filesystem have no AnalysisKind-style `derives_from`
    declaration today, so this is `{}` for every other entity_type — not a
    guess, a real absence: neither adapter declares one analysis as a view
    over another's steps the way repo's architecture_diagram does."""
    if entity_type != "repo":
        return {}
    from resource_explorer.surveyors.repo_survey_definition_adapter import (
        repo_analysis_derived_sources,
    )

    return repo_analysis_derived_sources(analysis_id)
