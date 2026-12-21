"""Check for changes (change_check.py, web/routes/change_checks.py, `resource-explorer check-changes`).

Per kind, each of the three answers; an unreachable source is could_not_tell; the CLI's exit codes; the API, the CLI
and the function give the same answer; signed out is 401; one check at a time; a batch over a work list; a "changed"
answer writes a decision row and every check an Activity row; a check never queues a survey; bounds are refused,
never clamped."""
from __future__ import annotations

import contextlib
import json
import os
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from resource_explorer import change_check as cc
from resource_explorer.a2a_auth import CallerIdentity, current_caller
from resource_explorer.open_data.store import OpenDataStore
from resource_explorer.registry import DatabaseEntity, FileSystemEntity, Project, ProjectRegistry

WALK_AT = "2026-12-01T10:00:00"


@pytest.fixture
def registry(tmp_path, monkeypatch):
    reg = ProjectRegistry(db_path=str(tmp_path / "cc.db"))
    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **kw: setattr(self, "__dict__", reg.__dict__) or None)
    cc._running.clear()
    cc._github_spent.clear()
    return reg


@pytest.fixture
def signed_in():
    token = current_caller.set(CallerIdentity(user_id="alice", egeria_token=None, auth_source="app-jwt"))
    yield "alice"
    current_caller.reset(token)


# ── file systems ────────────────────────────────────────────────────────────────────────────────────────────────────

def _mtime(p) -> str:
    return datetime.fromtimestamp(os.stat(p).st_mtime, UTC).replace(tzinfo=None).isoformat()


def _fs(registry, tmp_path, *, walk=True, capped=False):
    root = tmp_path / "share"
    (root / "a").mkdir(parents=True)
    (root / "a" / "deep").mkdir()
    (root / "top.csv").write_text("x,y\n1,2\n")
    (root / "a" / "one.txt").write_text("hello")
    (root / "a" / "deep" / "far.txt").write_text("deep")
    registry.register_filesystem(FileSystemEntity(slug="share", display_name="Share", local_mount_point=str(root)))
    if walk:
        rows = []
        for rel in ("top.csv", "a/one.txt", "a/deep/far.txt"):
            p = root / rel
            rows.append({"file_path": rel, "folder_path": rel.rpartition("/")[0], "folder_depth": rel.count("/"),
                         "size_bytes": p.stat().st_size, "modified_at": _mtime(p), "hash_state": "not_hashed"})
        registry.add_filesystem_survey("share", WALK_AT, {"walk_limits": {"capped": capped}})
        registry.add_filesystem_walk_files("share", WALK_AT, rows)
    return root


def test_filesystem_unchanged_at_level_names_the_level(registry, tmp_path):
    _fs(registry, tmp_path)
    a = cc.run_check(registry, "filesystem", "share", actor="alice")
    assert a["result"] == cc.UNCHANGED, a
    assert "top two folder levels" in a["level"] and "deeper down are not seen" in a["level"]
    assert a["method"] == "top-levels" and a["options"]["depth"] == 2 and "20,000" in a["compared"]
    assert a["basis"].startswith("the file detail of")


def test_filesystem_change_below_the_level_is_not_seen_and_the_level_says_so(registry, tmp_path):
    root = _fs(registry, tmp_path)
    (root / "a" / "deep" / "far.txt").write_text("now longer than before")
    assert cc.run_check(registry, "filesystem", "share")["result"] == cc.UNCHANGED


def test_filesystem_changed_size_added_and_gone(registry, tmp_path):
    root = _fs(registry, tmp_path)
    (root / "a" / "one.txt").write_text("hello, longer")
    (root / "new.txt").write_text("n")
    (root / "top.csv").unlink()
    a = cc.run_check(registry, "filesystem", "share")
    assert a["result"] == cc.CHANGED
    words = " ".join(a["details"])
    assert "1 file(s) gone: top.csv" in words and "a/one.txt" in words and "1 file(s) added: new.txt" in words


def test_filesystem_depth_one_reads_only_the_top_folder(registry, tmp_path):
    root = _fs(registry, tmp_path)
    (root / "a" / "one.txt").write_text("changed at level two")
    a = cc.run_check(registry, "filesystem", "share", {"depth": 1})
    assert a["result"] == cc.UNCHANGED and a["level"].startswith("the top folder")


def test_filesystem_without_a_walk_could_not_tell(registry, tmp_path):
    _fs(registry, tmp_path, walk=False)
    a = cc.run_check(registry, "filesystem", "share")
    assert a["result"] == cc.COULD_NOT_TELL and a["details"] == ["RE keeps no file detail of this file system to compare with"]


def test_filesystem_egeria_led_without_a_walk_says_egeria_leads(registry, tmp_path, monkeypatch):
    _fs(registry, tmp_path, walk=False)
    monkeypatch.setattr(cc, "_egeria_leads", lambda reg, fs: True)
    a = cc.run_check(registry, "filesystem", "share")
    assert a["details"] == ["Egeria leads this survey and RE keeps no file detail"]


def test_filesystem_unreachable_path_could_not_tell(registry, tmp_path):
    root = _fs(registry, tmp_path)
    root.rename(tmp_path / "moved")
    a = cc.run_check(registry, "filesystem", "share")
    assert a["result"] == cc.COULD_NOT_TELL and a["details"][0].startswith("source unreachable")


def test_filesystem_new_file_against_a_capped_walk_could_not_tell(registry, tmp_path):
    root = _fs(registry, tmp_path, capped=True)
    (root / "new.txt").write_text("n")
    a = cc.run_check(registry, "filesystem", "share")
    assert a["result"] == cc.COULD_NOT_TELL and "stopped at a limit" in a["details"][0]


def test_filesystem_listing_bound_is_said(registry, tmp_path, monkeypatch):
    _fs(registry, tmp_path)
    monkeypatch.setenv(cc.FS_MAX_ENTRIES_ENV, "2")
    a = cc.run_check(registry, "filesystem", "share")
    assert a["result"] == cc.COULD_NOT_TELL and "past the listing bound" in a["details"][0]


def test_a_bound_is_refused_never_clamped(registry, tmp_path):
    _fs(registry, tmp_path)
    with pytest.raises(cc.CheckRefused) as e:
        cc.run_check(registry, "filesystem", "share", {"depth": 3})
    assert e.value.status == 422 and "past the bound" in e.value.words
    with pytest.raises(cc.CheckRefused):
        cc.run_check(registry, "filesystem", "share", {"branch": "main"})


# ── repositories ────────────────────────────────────────────────────────────────────────────────────────────────────

class FakeGitHub:
    def __init__(self, head="", exc=None):
        self.head, self.exc, self.calls = head, exc, []

    def rest_get(self, path, params=None):
        self.calls.append(path)
        if self.exc:
            raise self.exc
        return {}, {"name": "main", "commit": {"sha": self.head}}


class GHError(Exception):
    def __init__(self, status, headers):
        super().__init__(f"{status}")
        self.status, self.headers = status, headers


def _repo(registry, url="https://github.com/o/r", commit="a" * 40):
    registry.add(Project(slug="r", display_name="R", github_url=url))
    if commit:
        registry.record_repo_branch_runs("r", "run1", [{"ref_name": "main", "ref_kind": "branch", "surveyed_commit": commit,
                                                        "tier": "surveyed", "is_default": 1,
                                                        "recorded_at": "2026-12-01T10:00:00+00:00"}])


def test_repo_unchanged_changed_and_one_counted_call(registry):
    _repo(registry)
    gh = FakeGitHub(head="a" * 40)
    a = cc.run_check(registry, "repo", "r", github=gh)
    assert a["result"] == cc.UNCHANGED and gh.calls == ["/repos/o/r/branches/main"]
    gh = FakeGitHub(head="c" * 40)
    a = cc.run_check(registry, "repo", "r", github=gh)
    assert a["result"] == cc.CHANGED and a["details"] == ["head moved from aaaaaaa to ccccccc"] and len(gh.calls) == 1


def test_repo_rate_limit_could_not_tell_with_the_reset_time_and_no_second_call(registry):
    _repo(registry)
    reset = int(datetime.now(UTC).timestamp()) + 600
    gh = FakeGitHub(exc=GHError(403, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(reset)}))
    a = cc.run_check(registry, "repo", "r", github=gh)
    assert a["result"] == cc.COULD_NOT_TELL and "rate limit is spent; it resets at" in a["details"][0]
    b = cc.run_check(registry, "repo", "r", github=gh)
    assert b["result"] == cc.COULD_NOT_TELL and len(gh.calls) == 1


def test_repo_unreachable_unsurveyed_branch_and_other_forge(registry):
    _repo(registry)
    a = cc.run_check(registry, "repo", "r", github=FakeGitHub(exc=ConnectionError("no route")))
    assert a["result"] == cc.COULD_NOT_TELL and "GitHub could not be read" in a["details"][0]
    b = cc.run_check(registry, "repo", "r", {"branch": "dev"}, github=FakeGitHub(head="a" * 40))
    assert b["result"] == cc.COULD_NOT_TELL and "never surveyed" in b["details"][0]


def test_repo_on_another_forge_is_not_read(registry):
    _repo(registry, url="https://gitlab.com/o/r", commit="")
    gh = FakeGitHub(head="x")
    a = cc.run_check(registry, "repo", "r", github=gh)
    assert a["details"] == ["this forge is not read (GitHub only)"] and gh.calls == []


# ── open data (CKAN) ────────────────────────────────────────────────────────────────────────────────────────────────

RECORD = {"name": "ds", "metadata_modified": "2026-11-01T00:00:00",
          "resources": [{"id": "r1", "name": "data.csv", "url": "https://x.example/data.csv", "last_modified": "2026-10-01",
                         "size": 10}]}


class FakePortal:
    def __init__(self, record=None, exc=None, heads=None):
        self.record, self.exc, self.heads, self.calls = record, exc, heads or {}, []

    def get_json(self, url, params=None, headers=None):
        self.calls.append(url)
        if self.exc:
            raise self.exc
        return {"success": True, "result": self.record}

    def head(self, url, timeout=10):
        self.calls.append(("HEAD", url))
        got = self.heads.get(url)
        if isinstance(got, Exception):
            raise got
        return got


def _open_data(registry, api_kind="CKAN"):
    from resource_explorer.open_data.absence import NOT_REPORTED

    store = OpenDataStore(registry)
    store.add_portal(slug="p", display_name="Portal", api_kind=api_kind, base_url="https://portal.example")
    row = {"identifier": "ds", "identifier_kind": "ckan_id", "title": "DS", "publisher": NOT_REPORTED,
           "licence_id": NOT_REPORTED, "licence": {k: NOT_REPORTED for k in ("attribution", "share_alike", "commercial")},
           "modified": NOT_REPORTED, "formats": NOT_REPORTED, "size": NOT_REPORTED, "record": RECORD}
    store.add_dataset(slug="ds", row=row, portals=["p"], retrieved_at="2026-11-02T10:00:00+00:00", imported_by="t",
                      work_list_slug="", datacite=None)


def test_open_data_portal_date_unchanged_is_one_call(registry):
    _open_data(registry)
    portal = FakePortal(record=json.loads(json.dumps(RECORD)))
    a = cc.run_check(registry, "open_data", "ds", transport=portal)
    assert a["result"] == cc.UNCHANGED and len(portal.calls) == 1 and a["method"] == "portal-date"


def test_open_data_portal_date_changed_names_what(registry):
    _open_data(registry)
    rec = json.loads(json.dumps(RECORD))
    rec["metadata_modified"] = "2026-12-10T00:00:00"
    rec["resources"][0]["last_modified"] = "2026-12-09"
    a = cc.run_check(registry, "open_data", "ds", transport=FakePortal(record=rec))
    assert a["result"] == cc.CHANGED
    assert any("modified date moved" in d for d in a["details"]) and any("last_modified" in d for d in a["details"])


def test_open_data_unreachable_and_other_portal_could_not_tell(registry):
    _open_data(registry)
    a = cc.run_check(registry, "open_data", "ds", transport=FakePortal(exc=OSError("down")))
    assert a["result"] == cc.COULD_NOT_TELL and a["details"][0].startswith("source unreachable")


def test_open_data_other_portal_kind_is_not_available(registry):
    _open_data(registry, api_kind="DCAT-AP")
    a = cc.run_check(registry, "open_data", "ds", transport=FakePortal(record=RECORD))
    assert a["details"] == ["method not available for this portal (CKAN only)"]


def test_open_data_headers_first_look_then_unchanged_then_changed(registry):
    _open_data(registry)
    url = RECORD["resources"][0]["url"]
    same = {url: (200, {"ETag": '"v1"', "Last-Modified": "Wed, 01 Oct 2026 00:00:00 GMT", "Content-Length": "10"})}
    opts = {"method": "resource-headers"}
    first = cc.run_check(registry, "open_data", "ds", opts, transport=FakePortal(heads=same))
    assert first["result"] == cc.COULD_NOT_TELL and first["details"][0].startswith("no earlier headers to compare")
    assert first["headers"] and first["compared"].endswith("none compared")
    again = cc.run_check(registry, "open_data", "ds", opts, transport=FakePortal(heads=same))
    assert again["result"] == cc.UNCHANGED
    moved = {url: (200, {"ETag": '"v2"', "Content-Length": "10"})}
    third = cc.run_check(registry, "open_data", "ds", opts, transport=FakePortal(heads=moved))
    assert third["result"] == cc.CHANGED and "etag" in third["details"][0]


def test_open_data_headers_with_no_baseline_never_say_unchanged(registry):
    """Reviewer finding on #1269: resources read with no earlier headers (an earlier look that could not read them)
    were skipped, and the answer was unchanged with nothing compared."""
    _open_data(registry)
    url = RECORD["resources"][0]["url"]
    opts = {"method": "resource-headers"}
    failed = cc.run_check(registry, "open_data", "ds", opts, transport=FakePortal(heads={url: OSError("timed out")}))
    assert failed["result"] == cc.COULD_NOT_TELL and "headers" not in failed
    ok = {url: (200, {"ETag": '"v1"'})}
    a = cc.run_check(registry, "open_data", "ds", opts, transport=FakePortal(heads=ok))
    assert a["result"] == cc.COULD_NOT_TELL and a["details"][0].startswith("no earlier headers to compare")
    b = cc.run_check(registry, "open_data", "ds", opts, transport=FakePortal(heads=ok))
    assert b["result"] == cc.UNCHANGED and b["compared"].endswith("1 of 1 compared")


def test_open_data_headers_some_with_a_baseline_say_k_of_n(registry, monkeypatch):
    rec = json.loads(json.dumps(RECORD))
    rec["resources"].append({"id": "r2", "name": "more.csv", "url": "https://x.example/more.csv"})
    monkeypatch.setitem(globals(), "RECORD", rec)
    _open_data(registry)
    u1, u2 = rec["resources"][0]["url"], rec["resources"][1]["url"]
    heads = {u1: (200, {"ETag": '"a"'}), u2: (200, {"ETag": '"b"'})}
    cc.run_check(registry, "open_data", "ds", {"method": "resource-headers", "max_headers": 1},
                 transport=FakePortal(heads=heads))                     # a baseline for the first resource only
    a = cc.run_check(registry, "open_data", "ds", {"method": "resource-headers", "max_headers": 2},
                     transport=FakePortal(heads=heads))
    assert a["result"] == cc.UNCHANGED and a["compared"].endswith("1 of 2 compared")
    assert a["level"] == "the headers of 1 of 2 compared; 1 had no earlier headers"
    unread = cc.run_check(registry, "open_data", "ds", {"method": "resource-headers", "max_headers": 2},
                          transport=FakePortal(heads={u1: (200, {"ETag": '"a"'}), u2: OSError("timed out")}))
    assert unread["result"] == cc.UNCHANGED and unread["level"] == "the headers of 1 of 2 compared; 1 not read"
    assert unread["details"][0].startswith("r2: unreachable")
    b = cc.run_check(registry, "open_data", "ds", {"method": "resource-headers", "max_headers": 2},
                     transport=FakePortal(heads={u1: (200, {"ETag": '"a"'}), u2: (200, {"ETag": '"b2"'})}))
    assert b["result"] == cc.CHANGED and b["compared"].endswith("2 of 2 compared") and "r2" in b["details"][0]


def test_open_data_headers_earlier_baseline_but_none_for_what_was_read(registry, monkeypatch):
    rec = json.loads(json.dumps(RECORD))
    rec["resources"].append({"id": "r2", "name": "more.csv", "url": "https://x.example/more.csv"})
    monkeypatch.setitem(globals(), "RECORD", rec)
    _open_data(registry)
    u1, u2 = rec["resources"][0]["url"], rec["resources"][1]["url"]
    cc.run_check(registry, "open_data", "ds", {"method": "resource-headers", "max_headers": 2},
                 transport=FakePortal(heads={u1: OSError("timed out"), u2: (200, {"ETag": '"b"'})}))  # r2's only
    a = cc.run_check(registry, "open_data", "ds", {"method": "resource-headers", "max_headers": 1},
                     transport=FakePortal(heads={u1: (200, {"ETag": '"a"'})}))   # reads r1: no baseline for it
    assert a["result"] == cc.COULD_NOT_TELL and a["compared"].endswith("none compared")
    assert a["details"] == ["no earlier headers to compare: these are kept for the next check"]
    assert a["headers"] == {"r1": {"etag": '"a"', "last_modified": "", "content_length": ""}}


def test_open_data_head_405_or_no_headers_could_not_tell(registry):
    _open_data(registry)
    url = RECORD["resources"][0]["url"]
    a = cc.run_check(registry, "open_data", "ds", {"method": "resource-headers"},
                     transport=FakePortal(heads={url: (405, {})}))
    assert a["result"] == cc.COULD_NOT_TELL and "405" in a["details"][0]
    b = cc.run_check(registry, "open_data", "ds", {"method": "resource-headers"},
                     transport=FakePortal(heads={url: (200, {"Content-Type": "text/csv"})}))
    assert b["result"] == cc.COULD_NOT_TELL and "no ETag" in b["details"][0]


# ── databases ───────────────────────────────────────────────────────────────────────────────────────────────────────

class FakeConn:
    def __init__(self, rows):
        self.rows = rows

    def execute_query(self, sql, params=()):
        return self.rows


def _db(registry, monkeypatch, live=None, exc=None):
    registry.register_database(DatabaseEntity(slug="db", display_name="DB", db_type="postgresql", host="h", port=5432,
                                              database_name="d", db_user="u", db_password="not-a-real-one"))
    registry.write_detail_rows("database_tables", "db", WALK_AT, rows=[
        {"schema_name": "s", "table_name": "t", "row_count": 5}])
    registry.write_detail_rows("database_columns", "db", WALK_AT, rows=[
        {"schema_name": "s", "table_name": "t", "column_name": "id", "data_type": "integer"}])
    registry.write_detail_rows("database_table_activity", "db", WALK_AT, rows=[
        {"schema_name": "s", "table_name": "t", "rows_inserted": 5, "rows_updated": 0, "rows_deleted": 0}])

    @contextlib.contextmanager
    def connect(entity, creds, connect_timeout=None):
        if exc:
            raise exc
        yield FakeConn(live)

    monkeypatch.setattr("resource_explorer.surveyors.database.connection.database_connection", connect)


def test_database_structure_unchanged_and_changed(registry, monkeypatch):
    same = [{"table_schema": "s", "table_name": "t", "column_name": "id", "data_type": "integer"}]
    _db(registry, monkeypatch, live=same)
    a = cc.run_check(registry, "database", "db")
    assert a["result"] == cc.UNCHANGED and "changes to the data are not seen" in a["level"]
    monkeypatch.setattr("resource_explorer.surveyors.database.connection.database_connection",
                        lambda *a, **k: contextlib.nullcontext(FakeConn(same + [
                            {"table_schema": "s", "table_name": "t", "column_name": "name", "data_type": "text"}])))
    b = cc.run_check(registry, "database", "db")
    assert b["result"] == cc.CHANGED and b["details"] == ["1 column(s) added"]


def test_database_statistics_changed_and_reset(registry, monkeypatch):
    _db(registry, monkeypatch, live=[{"schemaname": "s", "relname": "t", "n_tup_ins": 9, "n_tup_upd": 0, "n_tup_del": 0}])
    a = cc.run_check(registry, "database", "db", {"method": "statistics"})
    assert a["result"] == cc.CHANGED and "s.t" in a["details"][0]
    monkeypatch.setattr("resource_explorer.surveyors.database.connection.database_connection",
                        lambda *a, **k: contextlib.nullcontext(FakeConn(
                            [{"schemaname": "s", "relname": "t", "n_tup_ins": 1, "n_tup_upd": 0, "n_tup_del": 0}])))
    b = cc.run_check(registry, "database", "db", {"method": "statistics"})
    assert b["result"] == cc.COULD_NOT_TELL and "reset" in b["details"][0]


def test_database_of_another_type_says_the_method_is_not_available(registry, monkeypatch):
    _db(registry, monkeypatch, live=[])
    with registry._conn() as conn:
        conn.execute("UPDATE databases SET db_type = 'mysql' WHERE slug = 'db'")
    for method in ("structure", "statistics"):
        a = cc.run_check(registry, "database", "db", {"method": method})
        assert a["details"] == ["method not available for this database type (mysql)"], a


def test_database_registered_as_postgres_is_checked(registry, monkeypatch):
    """Reviewer finding on #1269: RE also stores "postgres"; the check takes both spellings (native_survey_run's list)."""
    seen = {}
    _db(registry, monkeypatch, live=[{"table_schema": "s", "table_name": "t", "column_name": "id", "data_type": "integer"}])
    with registry._conn() as conn:
        conn.execute("UPDATE databases SET db_type = 'postgres' WHERE slug = 'db'")

    @contextlib.contextmanager
    def connect(entity, creds, connect_timeout=None):
        seen["db_type"] = entity.db_type
        yield FakeConn([{"table_schema": "s", "table_name": "t", "column_name": "id", "data_type": "integer"}])

    monkeypatch.setattr("resource_explorer.surveyors.database.connection.database_connection", connect)
    a = cc.run_check(registry, "database", "db")
    assert a["result"] == cc.UNCHANGED, a
    assert seen["db_type"] == "postgresql"


def test_filesystem_basis_says_a_new_empty_folder_is_not_seen(registry, tmp_path):
    root = _fs(registry, tmp_path)
    (root / "empty-new").mkdir()
    a = cc.run_check(registry, "filesystem", "share")
    assert a["result"] == cc.UNCHANGED and a["basis"].endswith("so a new empty folder is not seen")


def test_database_unreachable_could_not_tell_without_the_driver_text(registry, monkeypatch):
    _db(registry, monkeypatch, exc=RuntimeError("password=secret host=h"))
    a = cc.run_check(registry, "database", "db")
    assert a["result"] == cc.COULD_NOT_TELL and "secret" not in json.dumps(a)
    assert a["details"] == ["source unreachable: could not read the database (RuntimeError)"]


# ── what every check keeps ──────────────────────────────────────────────────────────────────────────────────────────

def _runs(registry) -> int:
    with registry._conn() as conn:
        return conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0]


def test_changed_writes_a_decision_and_every_check_an_activity_row_and_no_survey_is_queued(registry, tmp_path):
    from resource_explorer import decision_log as dl

    root = _fs(registry, tmp_path)
    before = _runs(registry)
    cc.run_check(registry, "filesystem", "share", actor="alice")
    assert dl.list_decisions(registry, entity_slug="share", limit=10) == []
    (root / "top.csv").write_text("changed")
    a = cc.run_check(registry, "filesystem", "share", actor="alice")
    rows = dl.list_decisions(registry, entity_slug="share", limit=10)
    assert [(r["kind"], r["action"]) for r in rows] == [("change_check", "flag")]
    assert rows[0]["choice"]["by"] == "alice" and rows[0]["offer"]["check_id"] == a["id"]
    with registry._conn() as conn:
        acts = conn.execute("SELECT summary FROM activity_log WHERE entity_slug = 'share'").fetchall()
    assert len([a for a in acts if "Check for changes" in a[0]]) == 2
    assert _runs(registry) == before
    assert cc.get_check(registry, a["id"])["result"] == cc.CHANGED
    assert cc.history(registry, "filesystem", "share")[0]["id"] == a["id"]


def test_a_check_does_not_stand_in_for_a_surveys_steps(registry, tmp_path):
    """A survey row counts as "its steps are on record" when any step run started in the two hours before it. A check
    is kept in step_runs but surveys nothing, so it must not hide a survey whose steps were never recorded."""
    _fs(registry, tmp_path)
    a = cc.run_check(registry, "filesystem", "share")
    times = registry._step_run_times("filesystem", "share")
    assert cc.STEP_KEY not in {k for k, _ in times}
    assert not registry._covered_by_step_runs(a["checked_at"], [t for t in times if t[1] == a["checked_at"]])


def test_one_check_at_a_time(registry, tmp_path):
    _fs(registry, tmp_path)
    assert cc._claim("filesystem", "share")
    try:
        with pytest.raises(cc.CheckRefused) as e:
            cc.run_check(registry, "filesystem", "share")
        assert e.value.status == 409 and e.value.words.startswith("already checking")
    finally:
        cc._release("filesystem", "share")
    registry.enqueue_run("change_check_run", {"kind": "filesystem", "slug": "share", "check_id": "x"}, run_id="x")
    with pytest.raises(cc.CheckRefused):
        cc.run_check(registry, "filesystem", "share")


# ── the API, the CLI and the batch ──────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def client(registry):
    from resource_explorer.web.app import app

    return TestClient(app)


def test_signed_out_is_401(client, registry, tmp_path):
    from unittest import mock

    _fs(registry, tmp_path)
    with mock.patch("resource_explorer.auth.get_current_user", return_value=None):
        assert client.post("/api/v1/change-checks", json={"kind": "filesystem", "slug": "share"}).status_code == 401
        assert client.get("/api/v1/change-checks", params={"kind": "filesystem", "slug": "share"}).status_code == 401


def _cli(registry, *args):
    from resource_explorer.cli import main as cli_main

    class Who:
        user_id = "alice"

    from unittest import mock

    with mock.patch("resource_explorer.cli.session.require_and_activate", return_value=Who()):
        return CliRunner().invoke(cli_main.app, ["check-changes", *args])


def test_cli_exit_codes_one_per_answer(registry, tmp_path):
    root = _fs(registry, tmp_path)
    r = _cli(registry, "filesystem", "share")
    assert r.exit_code == 0, r.output
    assert "\nunchanged at the top two folder levels" in "\n" + r.output
    (root / "top.csv").write_text("changed")
    assert _cli(registry, "filesystem", "share").exit_code == 10
    root.rename(tmp_path / "gone")
    assert _cli(registry, "filesystem", "share").exit_code == 20
    assert _cli(registry, "filesystem", "nope").exit_code == 3
    assert _cli(registry, "filesystem", "share", "--depth", "3").exit_code == 3


def test_api_cli_and_function_give_the_same_answer(registry, tmp_path, signed_in):
    from resource_explorer.web.routes import change_checks as route

    root = _fs(registry, tmp_path)
    (root / "a" / "one.txt").write_text("changed")
    fn = cc.run_check(registry, "filesystem", "share", actor="alice")
    api = route.start_check(route.CheckRequest(kind="filesystem", slug="share"), request=None)
    cli = json.loads(_cli(registry, "filesystem", "share", "--json").output.strip().splitlines()[-1])
    keys = ("result", "compared", "level", "method", "details", "basis")
    assert {k: fn[k] for k in keys} == {k: api[k] for k in keys} == {k: cli[k] for k in keys}
    assert route.get_check(api["id"])["id"] == api["id"]
    assert len(route.list_checks("filesystem", "share", limit=50)["checks"]) == 3


def test_batch_over_a_work_list_queues_per_member_and_sums_up(registry, tmp_path, signed_in, monkeypatch):
    from resource_explorer import run_queue

    root = _fs(registry, tmp_path)
    (root / "top.csv").write_text("changed")
    registry.register_filesystem(FileSystemEntity(slug="bare", display_name="Bare", local_mount_point=str(tmp_path)))
    out = cc.enqueue_batch(registry, [("filesystem", "share"), ("filesystem", "bare"), ("server", "x")],
                           actor="alice", scope="work_list:wl")
    assert len(out["queued"]) == 2 and out["not_checked"][0]["kind"] == "server"
    waiting = cc.batch_summary(registry, out["batch_id"])
    assert waiting["counts"]["waiting"] == 2 and waiting["words"].endswith("2 still waiting")
    assert cc.queued_state(registry, out["queued"][0]["id"])["state"] == "queued"
    for q in out["queued"]:
        with registry._conn() as conn:
            row = conn.execute("SELECT target FROM runs WHERE id = ?", (q["id"],)).fetchone()
        assert run_queue.HANDLERS["change_check_run"](json.loads(row[0]), "").state == "succeeded"
        with registry._conn() as conn:
            conn.execute("UPDATE runs SET state = 'succeeded' WHERE id = ?", (q["id"],))
    done = cc.batch_summary(registry, out["batch_id"])
    assert done["words"] == "1 changed, 0 unchanged, 1 could not tell"


def test_batch_github_bound_answers_past_it_at_once(registry, monkeypatch):
    monkeypatch.setenv(cc.GITHUB_CALLS_ENV, "1")
    _repo(registry)
    registry.add(Project(slug="r2", display_name="R2", github_url="https://github.com/o/r2"))
    out = cc.enqueue_batch(registry, [("repo", "r"), ("repo", "r2")], actor="alice", scope="work_list:wl")
    assert len(out["queued"]) == 1 and out["not_checked"][0]["words"] == "GitHub call bound spent"
    kept = cc.get_check(registry, out["not_checked"][0]["id"])
    assert kept["result"] == cc.COULD_NOT_TELL and "GitHub call bound" in kept["details"][0]
