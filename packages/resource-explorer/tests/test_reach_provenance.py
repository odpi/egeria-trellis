"""Reach provenance and description editing (BRIEF-RE-REACH-PROVENANCE-2026-11-30 (a), (d); the Architect's R4, R5,
POINT 1 and POINT 2).

The migration (fresh, existing, twice; the Postgres statements), the record's round trip, the host-name rule, the edit
routes and their activity rows, the survey headline per mode and the fidelity table. Offline: no Egeria, no Postgres.
"""
from __future__ import annotations

import sqlite3

import pytest

from resource_explorer import reach_provenance as rp
from resource_explorer.registry import (
    FILE_SYSTEMS_REACH_PROVENANCE_COLUMNS, FileSystemEntity, PostgresCursorWrapper, ProjectRegistry,
)

NEW_COLUMNS = ("reach_mode", "reach_host", "mount_kind", "copied_at", "copy_source", "lab_no_egeria")


def _columns(path) -> set[str]:
    with sqlite3.connect(path) as conn:
        return {r[1] for r in conn.execute("PRAGMA table_info(file_systems)")}


# ── the migration ─────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_columns_are_the_six_named_additive_with_defaults():
    assert tuple(c for c, _ in FILE_SYSTEMS_REACH_PROVENANCE_COLUMNS) == NEW_COLUMNS
    assert all(" DEFAULT " in ddl for _, ddl in FILE_SYSTEMS_REACH_PROVENANCE_COLUMNS)


def test_migration_on_a_fresh_registry(tmp_path):
    path = tmp_path / "fresh.db"
    ProjectRegistry(db_path=str(path))
    assert set(NEW_COLUMNS) <= _columns(path)


def test_migration_on_an_existing_registry_keeps_its_rows_and_reads_not_recorded(tmp_path):
    """An existing registry (made, then stripped back to the shape before this change, with a row in it) gains the six
    columns on the next start; its row reads every field unset and lab off. No backfill."""
    path = tmp_path / "existing.db"
    reg = ProjectRegistry(db_path=str(path))
    reg.register_filesystem(FileSystemEntity(slug="old", display_name="Old", local_mount_point="/mnt/old",
                                             description="kept as it was"))
    with sqlite3.connect(path) as conn:
        for col in NEW_COLUMNS:
            conn.execute(f"ALTER TABLE file_systems DROP COLUMN {col}")
    assert not (set(NEW_COLUMNS) & _columns(path))
    again = ProjectRegistry(db_path=str(path))
    assert set(NEW_COLUMNS) <= _columns(path)
    fs = again.get_filesystem("old")
    assert fs.description == "kept as it was"
    assert (fs.reach_mode, fs.reach_host, fs.mount_kind, fs.copied_at, fs.copy_source) == ("", "", "", "", "")
    assert fs.lab_no_egeria is False


def test_migration_twice_is_a_no_op(tmp_path):
    """A second start, and a direct second apply on a live connection, change nothing and raise nothing (an ADD COLUMN
    of a column already there would raise "duplicate column name")."""
    path = tmp_path / "twice.db"
    ProjectRegistry(db_path=str(path))
    before = _columns(path)
    reg = ProjectRegistry(db_path=str(path))
    with reg._conn() as conn:
        reg._apply_filesystem_reach_provenance_columns(conn)
    assert _columns(path) == before


def test_the_postgres_statements_the_translator_emits():
    """The translator rewrites only ?, :name, AUTOINCREMENT and GROUP_CONCAT: each ADD COLUMN goes to Postgres verbatim."""
    t = PostgresCursorWrapper(None)._translate_sql
    emitted = [t(f"ALTER TABLE file_systems ADD COLUMN {c} {d}") for c, d in FILE_SYSTEMS_REACH_PROVENANCE_COLUMNS]
    assert emitted == [
        "ALTER TABLE file_systems ADD COLUMN reach_mode TEXT DEFAULT ''",
        "ALTER TABLE file_systems ADD COLUMN reach_host TEXT DEFAULT ''",
        "ALTER TABLE file_systems ADD COLUMN mount_kind TEXT DEFAULT ''",
        "ALTER TABLE file_systems ADD COLUMN copied_at TEXT DEFAULT ''",
        "ALTER TABLE file_systems ADD COLUMN copy_source TEXT DEFAULT ''",
        "ALTER TABLE file_systems ADD COLUMN lab_no_egeria INTEGER DEFAULT 0",
    ]


# ── the record ────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def registry(tmp_path):
    return ProjectRegistry(db_path=str(tmp_path / "reach.db"))


def test_the_entity_round_trips_every_field_and_the_bool(registry):
    registry.register_filesystem(FileSystemEntity(
        slug="c", display_name="C", local_mount_point="/mnt/c", reach_mode="copy", reach_host="datahost-1",
        copied_at="2026-11-30T09:00:00Z", copy_source="datahost-1:/srv/data", lab_no_egeria=True))
    fs = registry.get_filesystem("c")
    assert (fs.reach_mode, fs.reach_host, fs.copied_at, fs.copy_source) == (
        "copy", "datahost-1", "2026-11-30T09:00:00Z", "datahost-1:/srv/data")
    assert fs.lab_no_egeria is True
    registry.update_filesystem_details("c", lab_no_egeria=False)
    assert registry.get_filesystem("c").lab_no_egeria is False


# R4: documentation-range addresses only (RFC 5737/3849)
ADDRESSES = ["192.0.2.10", "198.51.100.7", "203.0.113.1", "198.51.100.0/24", "2001:db8::1", "[2001:db8::1]",
             "fe80::1%en0", "[fe80::1%en0]", "2001:db8::/32"]


@pytest.mark.parametrize("host", ADDRESSES)
def test_r4_an_address_is_refused_as_reach_host(host):
    assert rp.is_ip_literal(host)
    with pytest.raises(rp.ReachProvenanceError, match="host name, not an IP address"):
        rp.validate({"reach_host": host})


@pytest.mark.parametrize("source", ["192.0.2.10:/srv/data", "[2001:db8::1]:/srv/data", "2001:db8::1:/srv/data",
                                    "fe80::1%en0:/srv/data", "198.51.100.0/24:/srv"])
def test_r4_an_address_is_refused_as_the_copy_source_host(source):
    with pytest.raises(rp.ReachProvenanceError, match="source host must be a host name"):
        rp.validate({"copy_source": source})


@pytest.mark.parametrize("host", ["node-10", "datahost-1", "cray", "pop-os", "datahost-1.tailnet.example"])
def test_r4_names_are_allowed(host):
    assert not rp.is_ip_literal(host)
    assert rp.validate({"reach_host": host, "copy_source": f"{host}:/srv/data"}) == {
        "reach_host": host, "copy_source": f"{host}:/srv/data"}


def test_an_unknown_mode_or_mount_kind_is_refused():
    with pytest.raises(rp.ReachProvenanceError, match="reach mode"):
        rp.validate({"reach_mode": "teleport"})
    with pytest.raises(rp.ReachProvenanceError, match="mount kind"):
        rp.validate({"mount_kind": "afp"})


# ── what the record says ──────────────────────────────────────────────────────────────────────────────────────────

def _e(**kw):
    return FileSystemEntity(slug="x", display_name="X", local_mount_point="/mnt/x", **kw)


@pytest.mark.parametrize("fs,line,headline", [
    (_e(), "", ""),
    (_e(reach_mode="local"), "local disk", "local disk"),
    (_e(reach_mode="copy", copy_source="datahost-1:/srv/data", copied_at="2026-11-30T09:00:00Z"),
     "copy of datahost-1:/srv/data, taken 2026-11-30T09:00:00Z",
     "surveyed a copy of datahost-1:/srv/data, taken 2026-11-30T09:00:00Z · not the original"),
    (_e(reach_mode="mount", mount_kind="sshfs", reach_host="datahost-1"), "mounted over sshfs from datahost-1",
     "surveyed through a mount: mounted over sshfs from datahost-1"),
    (_e(reach_mode="object", bucket="lake"), "object store lake", "object store lake"),
    (_e(reach_mode="remote_worker", reach_host="datahost-1"), "read by a worker on datahost-1",
     "read by a worker on datahost-1"),
    # POINT 1: S3 with nothing recorded is "object" in the survey headline only, never in the header line
    (_e(protocol="s3", bucket="lake"), "", "object store lake"),
])
def test_the_header_line_and_the_survey_headline_per_mode(fs, line, headline):
    assert rp.reach_line(fs) == line
    assert rp.headline(fs) == headline
    assert rp.with_headline("surveyed by Resource Explorer", fs) == (
        f"surveyed by Resource Explorer · {headline}" if headline else "surveyed by Resource Explorer")


def test_not_recorded_is_said_in_the_reach_json_only():
    d = rp.as_dict(_e())
    assert d["mode_words"] == "not recorded" and d["reach_line"] == "" and d["headline"] == "" and d["fidelity"] == {}


@pytest.mark.parametrize("fs,signal,words", [
    (_e(reach_mode="copy"), "ctime", "as seen through copy: the copy time"),
    (_e(reach_mode="copy"), "group", "as seen through copy: the copier's group"),
    (_e(reach_mode="copy"), "mtime", ""),
    (_e(reach_mode="mount", mount_kind="sshfs"), "owner", "as seen through sshfs: the mounting user"),
    (_e(reach_mode="mount", mount_kind="sshfs"), "ctime", "as seen through sshfs: synthesised from mtime"),
    (_e(reach_mode="mount", mount_kind="nfs4"), "mtime", "as seen through nfs4: not measured for nfs4"),
    (_e(reach_mode="mount", mount_kind="smb"), "owner", "as seen through smb: not measured for smb"),
    (_e(reach_mode="mount", mount_kind="local"), "owner", ""),
    (_e(reach_mode="object"), "owner", ""),
    (_e(reach_mode="remote_worker"), "atime", ""),
    (_e(), "owner", ""),
])
def test_the_fidelity_table(fs, signal, words):
    assert rp.fidelity(fs, signal) == words


def test_unmeasured_kinds_never_claim_fidelity():
    for kind in ("nfs4", "smb"):
        table = rp.fidelity_table(_e(reach_mode="mount", mount_kind=kind))
        assert table and all(w == f"as seen through {kind}: not measured for {kind}" for w in table.values())


def test_a_finding_carries_its_fidelity_only_when_labelled():
    from resource_explorer import fs_findings

    assert fs_findings.fidelity_for(_e(), "fs_permissions", "world_writable") == []
    assert fs_findings.fidelity_for(_e(reach_mode="copy"), "fs_permissions", "world_writable") == [
        "as seen through copy: the copier's group"]
    assert fs_findings.fidelity_for(_e(reach_mode="mount", mount_kind="nfs4"), "fs_activity", "fs_activity") == [
        "as seen through nfs4: not measured for nfs4"]


def test_the_published_ownership_annotation_says_what_a_copy_changes():
    from resource_explorer.surveyors.filesystem import walk_extensions as we

    ext = {"owners": {"distinct_owners": 2, "distinct_groups": 1, "world_readable_files": 0}}
    plain = next(s for s in we.extension_specs({"walk_extensions": ext}) if s["annotation_type_name"] == we.CAPTURE_FILE_OWNERSHIP)
    labelled = next(s for s in we.extension_specs({"walk_extensions": {**ext, "fidelity": rp.fidelity_table(_e(reach_mode="copy"))}})
                    if s["annotation_type_name"] == we.CAPTURE_FILE_OWNERSHIP)
    assert "seen through" not in plain["explanation"]
    assert labelled["explanation"] == plain["explanation"] + " Owners and groups as seen through copy: the copier's group."


# ── the routes ────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def api(registry, monkeypatch):
    from fastapi.testclient import TestClient

    from resource_explorer.auth import create_access_token
    from resource_explorer.web.app import app

    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **k: setattr(self, "__dict__", registry.__dict__) or None)
    from tests.zone_fakes import open_access

    open_access(monkeypatch, caller_if_none="reach-tester")
    headers = {"Authorization": "Bearer " + create_access_token(user_id="reach-tester", egeria_token="tok")}
    return TestClient(app), headers


pytestmark_routes = pytest.mark.usefixtures("signed_in_caller")


@pytestmark_routes
@pytest.mark.parametrize("mode,extra", [
    ("local", {}), ("copy", {"copy_source": "datahost-1:/srv/data", "copied_at": "2026-11-30T09:00:00Z"}),
    ("mount", {"mount_kind": "sshfs", "reach_host": "datahost-1"}), ("object", {}),
    ("remote_worker", {"reach_host": "datahost-1"}),
])
def test_registration_with_each_mode(api, registry, tmp_path, mode, extra):
    client, headers = api
    r = client.post("/api/filesystems/", json={"slug": f"m_{mode}", "display_name": mode,
                                               "local_mount_point": str(tmp_path), "reach_mode": mode, **extra},
                    headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["reach_mode"] == mode
    fs = registry.get_filesystem(f"m_{mode}")
    assert fs.reach_mode == mode and all(getattr(fs, k) == v for k, v in extra.items())


@pytestmark_routes
def test_registration_refuses_an_address_with_words(api, registry, tmp_path):
    client, headers = api
    r = client.post("/api/filesystems/", json={"slug": "bad", "display_name": "B", "local_mount_point": str(tmp_path),
                                               "reach_host": "192.0.2.10"}, headers=headers)
    assert r.status_code == 400 and "host name, not an IP address" in r.json()["detail"]
    assert registry.get_filesystem("bad") is None


@pytestmark_routes
def test_a_registration_without_the_new_fields_is_stored_as_before(api, registry, tmp_path):
    client, headers = api
    r = client.post("/api/filesystems/", json={"slug": "plain", "display_name": "P", "local_mount_point": str(tmp_path)},
                    headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert {k: body[k] for k in NEW_COLUMNS} == {"reach_mode": "", "reach_host": "", "mount_kind": "", "copied_at": "",
                                                 "copy_source": "", "lab_no_egeria": False}


@pytestmark_routes
def test_patch_is_partial_and_writes_one_activity_row(api, registry, tmp_path):
    client, headers = api
    registry.register_filesystem(FileSystemEntity(slug="e", display_name="E", local_mount_point=str(tmp_path),
                                                  description="before", reach_host="datahost-1"))
    r = client.patch("/api/filesystems/e", json={"reach_mode": "mount", "mount_kind": "nfs4"}, headers=headers)
    assert r.status_code == 200, r.text
    assert sorted(r.json()["changed"]) == ["mount_kind", "reach_mode"]
    fs = registry.get_filesystem("e")
    assert (fs.reach_mode, fs.mount_kind, fs.reach_host, fs.description) == ("mount", "nfs4", "datahost-1", "before")
    rows = registry.list_activity(entity_type="filesystem", entity_slug="e", operation="edit")
    assert len(rows) == 1
    assert "reach_mode '' → 'mount'" in rows[0]["detail"] and "mount_kind '' → 'nfs4'" in rows[0]["detail"]
    # the reach JSON says "not recorded" for an unset mode, and the recorded one once set
    assert client.get("/api/filesystems/e/reach", headers=headers).json()["provenance"]["mode_words"] == "mount"


@pytestmark_routes
def test_patch_records_a_description_change_without_its_text(api, registry, tmp_path):
    client, headers = api
    registry.register_filesystem(FileSystemEntity(slug="d", display_name="D", local_mount_point=str(tmp_path)))
    client.patch("/api/filesystems/d", json={"description": "the private words"}, headers=headers)
    client.patch("/api/filesystems/d", json={"description": ""}, headers=headers)
    rows = registry.list_activity(entity_type="filesystem", entity_slug="d", operation="edit")
    assert sorted(r["detail"].splitlines()[0] for r in rows) == ["description cleared", "description set"]
    assert all("private words" not in (r["detail"] + r["summary"]) for r in rows)
    assert registry.get_filesystem("d").description == ""


@pytestmark_routes
def test_clearing_lab_says_so_in_the_activity_log(api, registry, tmp_path):
    client, headers = api
    registry.register_filesystem(FileSystemEntity(slug="l", display_name="L", local_mount_point=str(tmp_path),
                                                  lab_no_egeria=True))
    r = client.patch("/api/filesystems/l", json={"lab_no_egeria": False}, headers=headers)
    assert r.status_code == 200 and r.json()["lab_no_egeria"] is False
    rows = registry.list_activity(entity_type="filesystem", entity_slug="l", operation="edit")
    assert rows[0]["summary"] == "lab mode cleared (Egeria may lead again)"
    assert "lab_no_egeria on → off" in rows[0]["detail"]


@pytestmark_routes
def test_patch_refuses_an_address_and_changes_nothing(api, registry, tmp_path):
    client, headers = api
    registry.register_filesystem(FileSystemEntity(slug="a", display_name="A", local_mount_point=str(tmp_path)))
    r = client.patch("/api/filesystems/a", json={"copy_source": "[2001:db8::1]:/srv"}, headers=headers)
    assert r.status_code == 400
    assert registry.get_filesystem("a").copy_source == ""
    assert registry.list_activity(entity_type="filesystem", entity_slug="a", operation="edit") == []


def test_patch_needs_a_signed_in_person(registry, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from resource_explorer.web.app import app

    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **k: setattr(self, "__dict__", registry.__dict__) or None)
    registry.register_filesystem(FileSystemEntity(slug="n", display_name="N", local_mount_point=str(tmp_path)))
    r = TestClient(app).patch("/api/filesystems/n", json={"description": "x"})
    assert r.status_code in (401, 403)         # refused by the write check; which one depends on whether zones are on
    assert registry.get_filesystem("n").description == ""


@pytestmark_routes
def test_patch_refused_by_the_write_check_is_403(api, registry, tmp_path, monkeypatch):
    from fastapi import HTTPException

    client, headers = api
    registry.register_filesystem(FileSystemEntity(slug="f", display_name="F", local_mount_point=str(tmp_path)))

    def refuse(*a, **k):
        raise HTTPException(status_code=403, detail="not permitted")

    monkeypatch.setattr("resource_explorer.web.routes.curate.require_resource_write", refuse)
    r = client.patch("/api/filesystems/f", json={"description": "x"}, headers=headers)
    assert r.status_code == 403 and registry.get_filesystem("f").description == ""


@pytestmark_routes
def test_r5_description_limit_and_escaping_is_the_pages_job_the_store_keeps_text(api, registry, tmp_path):
    client, headers = api
    registry.register_filesystem(FileSystemEntity(slug="s", display_name="S", local_mount_point=str(tmp_path)))
    ok = client.patch("/api/filesystems/s", json={"description": "<script>alert(1)</script>"}, headers=headers)
    assert ok.status_code == 200 and registry.get_filesystem("s").description == "<script>alert(1)</script>"
    long = client.patch("/api/filesystems/s", json={"description": "x" * (rp.DESCRIPTION_MAX + 1)}, headers=headers)
    assert long.status_code == 400 and "at most 2000 characters" in long.json()["detail"]
    edge = client.patch("/api/filesystems/s", json={"description": "x" * rp.DESCRIPTION_MAX}, headers=headers)
    assert edge.status_code == 200


@pytestmark_routes
def test_database_description_edit(api, registry, tmp_path):
    from resource_explorer.registry import DatabaseEntity

    client, headers = api
    registry.register_database(DatabaseEntity(slug="db1", display_name="DB1", db_type="postgresql", host="datahost-1",
                                              port=5432, database_name="db1", db_user="reader"))
    r = client.patch("/api/databases/db1/description", json={"description": "orders, nightly"}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json() == {"slug": "db1", "description": "orders, nightly", "changed": ["description"]}
    rows = registry.list_activity(entity_type="database", entity_slug="db1", operation="edit")
    assert len(rows) == 1 and "orders" not in rows[0]["detail"] + rows[0]["summary"]
    cleared = client.patch("/api/databases/db1/description", json={"description": ""}, headers=headers)
    assert cleared.json()["description"] == ""
    too_long = client.patch("/api/databases/db1/description", json={"description": "y" * 2001}, headers=headers)
    assert too_long.status_code == 400


# ── byte-identity: nothing recorded adds nothing ──────────────────────────────────────────────────────────────────

@pytestmark_routes
def test_u1_unset_fields_leave_the_card_and_review_unchanged_after_an_edit_round_trip(api, registry, tmp_path):
    """GET folder-survey and GET review for a file system with nothing recorded are byte-equal before and after its reach
    fields are set and cleared again (main-vs-patch byte equality is shown separately at STOP-2)."""
    client, headers = api
    registry.register_filesystem(FileSystemEntity(slug="u", display_name="U", local_mount_point=str(tmp_path)))
    before = (client.get("/api/filesystems/u/folder-survey", headers=headers).content,
              client.get("/api/filesystems/u/review", headers=headers).content)
    client.patch("/api/filesystems/u", json={"reach_mode": "copy", "copy_source": "datahost-1:/x"}, headers=headers)
    client.patch("/api/filesystems/u", json={"reach_mode": "", "copy_source": ""}, headers=headers)
    after = (client.get("/api/filesystems/u/folder-survey", headers=headers).content,
             client.get("/api/filesystems/u/review", headers=headers).content)
    assert after == before


def test_the_card_carries_fidelity_and_lab_only_when_recorded(registry, tmp_path):
    from resource_explorer.folder_survey_view import folder_survey_view

    registry.register_filesystem(FileSystemEntity(slug="p", display_name="P", local_mount_point=str(tmp_path)))
    v = folder_survey_view(registry, "p")
    assert "fidelity" not in v and "lab_no_egeria" not in v
    registry.update_filesystem_details("p", reach_mode="mount", mount_kind="sshfs", lab_no_egeria=True)
    v = folder_survey_view(registry, "p")
    assert v["fidelity"]["owner"] == "as seen through sshfs: the mounting user" and v["lab_no_egeria"] is True
