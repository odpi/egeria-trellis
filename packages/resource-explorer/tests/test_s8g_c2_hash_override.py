"""S8g C2: "Go beyond the limits…", one hash pass past the walk's caps, for one run only (SYNTHETIC data only).

Pinned here, on a real temporary tree whose first hash pass the budget stopped:
  * the offer says what will be read (files and bytes the pass did not hash), the time (measured here, or "not measured
    here yet; could take hours"), that it reads from the source and writes nothing, and the administrator's ceiling;
  * who: the owner of an investigation holding the file system, or an RE admin or curator; anyone else, or anyone
    signed out, is refused with words and nothing is queued;
  * above the ceiling it is refused, and nothing is queued;
  * the run is one queued run, its own activity row recording who chose it, the cost shown and the ceiling;
  * it continues: files the newest pass hashed are not opened again, and the rest are hashed;
  * cancel keeps what was done: hashing stops, the walk stores its rows, and the hashes taken are kept;
  * a file with a secret-looking name is still not read;
  * the next ordinary walk is capped again (never a standing setting).
"""
from __future__ import annotations

import json

import pytest
from resource_explorer import hash_override as ho
from resource_explorer.surveyors.filesystem import walk_extensions as we

pytestmark = pytest.mark.usefixtures("signed_in_caller")

KIND = "filesystem_press_run"
OWNER, OTHER, CURATOR = "olive", "oscar", "cora"
FILES = 6
SIZE = 100          # bytes each; the walk's budget below takes 2 of them


@pytest.fixture(autouse=True)
def _no_operator_overrides(monkeypatch):
    for name in (we.HASH_ENV, we.HEADS_ENV, we.HASH_BUDGET_SECONDS_ENV, ho.MAX_GB_ENV, ho.MAX_HOURS_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(we.HASH_BUDGET_BYTES_ENV, str(2 * SIZE + 10))


@pytest.fixture
def world(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from resource_explorer.a2a_auth import CallerIdentity, current_caller
    from resource_explorer.auth import create_access_token
    from resource_explorer.registry import FileSystemEntity, ProjectRegistry
    from resource_explorer.web.app import app

    from tests.zone_fakes import open_access

    registry = ProjectRegistry(db_path=str(tmp_path / "c2.db"))
    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **k: setattr(self, "__dict__", registry.__dict__) or None)
    open_access(monkeypatch)
    root = tmp_path / "tree"
    root.mkdir()
    for i in range(FILES):
        (root / f"f{i}.txt").write_bytes(bytes([65 + i]) * SIZE)
    (root / "secrets.env").write_bytes(b"x" * SIZE)              # a secret-looking name: never read
    registry.register_filesystem(FileSystemEntity(slug="share", display_name="Share", local_mount_point=str(root),
                                                  canonical_mount_point="/x/tree", registered_at="2026-12-01T09:00:00"))
    registry.record_reachability_check("share", probed_at="2026-12-01T09:30:00+00:00", outcome="re_only",
                                       error_detail=json.dumps({"path": "/x/tree"}))
    token = current_caller.set(CallerIdentity(user_id=OWNER, egeria_token="t", auth_source="app-jwt"))
    try:
        registry.create_investigation("Olive's study", project_classification="StudyProject")
    finally:
        current_caller.reset(token)
    registry.add_working_set_member(registry.get_or_create_working_set("olive-s-study")["slug"], "filesystem", "share")
    monkeypatch.setattr("resource_explorer.run_queue.consumes_kind_here", lambda kind: True)
    client = TestClient(app)

    def headers(who, role="user"):
        return {"Authorization": "Bearer " + create_access_token(user_id=who, egeria_token="tok", role=role,
                                                                   role_claims={"role_source": "egeria"})}

    return registry, client, headers, root


def _execute_one(registry):
    from resource_explorer import run_queue

    return run_queue.claim_and_execute_once(registry)


def _capped_walk(registry, client, headers):
    """The ordinary hash pass, capped by the environment's budget."""
    out = client.post("/api/filesystems/share/folder-survey", headers=headers(CURATOR, "curator"),
                      json={"queued": True, "content": "hashes"}).json()
    assert out["status"] == "started", out
    _execute_one(registry)
    return _states(registry)


def _states(registry) -> dict:
    run = registry.list_filesystem_walk_runs("share")[0]
    return {r["file_path"]: r["hash_state"] for r in registry.list_filesystem_walk_files("share", run["run_id"])}


# ── the offer ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_nothing_is_offered_before_a_capped_pass(world):
    _registry, client, headers, _root = world
    o = client.get("/api/filesystems/share/hash-beyond-limits", headers=headers(CURATOR, "curator")).json()
    assert o["offered"] is False and o["why_not"] == "no file detail yet"


def test_the_offer_says_what_it_reads_how_long_where_from_and_the_ceiling(world):
    registry, client, headers, _root = world
    states = _capped_walk(registry, client, headers)
    capped = [p for p, s in states.items() if s == we.OVER_BUDGET]
    assert len(capped) == FILES - 2 and states["secrets.env"] == we.SECRET_NAME
    o = client.get("/api/filesystems/share/hash-beyond-limits", headers=headers(CURATOR, "curator")).json()
    assert o["offered"] is True and o["can_press"] is True and o["files"] == len(capped) and o["bytes"] == SIZE * len(capped)
    assert o["what"] == f"hashes {len(capped)} files ({SIZE * len(capped)} B) the last pass did not"
    assert o["source"] == "reads from the source; writes nothing"
    assert o["ceiling"] == "at most 100.0 GB or about 8 hours of hashing"
    assert o["ceiling_set_in"].startswith("the default; an administrator sets it with RE_OVERRIDE_MAX_GB")
    assert o["confirm"].startswith("One run only: ") and "secret-looking names are still skipped" in o["confirm"]


def test_the_time_comes_from_the_hashing_rate_measured_here(world, monkeypatch):
    registry, client, headers, _root = world
    _capped_walk(registry, client, headers)
    newest = registry.list_filesystem_surveys("share")[0]
    h = newest["survey_data"]["walk_extensions"]["hashing"]
    assert h["bytes_read_for_hashes"] == 2 * SIZE and h["seconds_hashing"] >= 0, "D6 records the hashing time alone"
    sd = newest["survey_data"]
    sd["walk_extensions"]["hashing"].update(seconds_hashing=2.0, bytes_read_for_hashes=200)    # 100 B/s, as measured
    registry.set_filesystem_survey_data(newest["id"], sd)
    o = ho.offer(registry, "share", None)
    assert o["estimate"] == "under 2 minutes at this file system's measured rate"       # 400 B at 100 B/s
    monkeypatch.setenv(ho.MAX_HOURS_ENV, "0.0001")                                     # 0.36 s: the pass is longer
    o = ho.offer(registry, "share", None)
    assert o["estimate"].endswith("; it stops at the ceiling's under 2 minutes of hashing, and can be continued"), o["estimate"]


def test_with_no_measured_rate_the_time_is_said_as_not_measured(world, monkeypatch):
    registry, client, headers, _root = world
    _capped_walk(registry, client, headers)
    monkeypatch.setattr(ho, "_measured_rate", lambda reg, slug: None)
    o = ho.offer(registry, "share", None)
    assert o["estimate"] == "not measured here yet; could take hours"


# ── who ───────────────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("who, role, allowed", [(CURATOR, "curator", True), ("ada", "admin", True),
                                                 (OWNER, "user", True), (OTHER, "user", False)])
def test_who_may_press_it(world, who, role, allowed):
    registry, client, headers, _root = world
    _capped_walk(registry, client, headers)
    o = client.get("/api/filesystems/share/hash-beyond-limits", headers=headers(who, role)).json()
    assert o["can_press"] is allowed
    r = client.post("/api/filesystems/share/hash-beyond-limits", headers=headers(who, role))
    if allowed:
        assert r.status_code == 200 and r.json()["status"] == "started"
    else:
        assert r.status_code == 403 and "ResourceExplorerCurators or ResourceExplorerAdmins" in r.json()["detail"]
        assert o["refusal_kind"] == "rights"
        assert [t for t in registry.list_runs(kind=KIND) if json.loads(t["target"]).get("override")] == []


def test_signed_out_it_is_refused(world):
    from resource_explorer.a2a_auth import current_caller

    registry, client, headers, _root = world
    _capped_walk(registry, client, headers)
    token = current_caller.set(None)
    try:
        o = ho.offer(registry, "share", None)
    finally:
        current_caller.reset(token)
    assert o["can_press"] is False and o["refusal"].startswith("Sign in to go beyond the hashing limits")


def test_a_signed_out_press_or_cancel_is_refused_before_anything_is_said(world):
    from fastapi import HTTPException

    registry, client, headers, _root = world
    _capped_walk(registry, client, headers)
    for call in (ho.start, ho.cancel):
        with pytest.raises(HTTPException) as e:
            call(registry, "share", None, "")
        assert e.value.status_code == 403 and e.value.detail.startswith("Sign in to ")
    assert [t for t in registry.list_runs(kind=KIND) if json.loads(t["target"]).get("override")] == []


def test_above_the_ceiling_it_is_refused_and_nothing_is_queued(world, monkeypatch):
    registry, client, headers, _root = world
    _capped_walk(registry, client, headers)
    monkeypatch.setenv(ho.MAX_GB_ENV, "0.0000001")                 # 100 B: below the 400 B to read
    o = client.get("/api/filesystems/share/hash-beyond-limits", headers=headers(CURATOR, "curator")).json()
    assert o["can_press"] is False and o["refusal_kind"] == "ceiling"
    assert o["refusal"] == "400 B to read is above the ceiling of 100 B (set by the administrator (RE_OVERRIDE_MAX_GB))"
    r = client.post("/api/filesystems/share/hash-beyond-limits", headers=headers(CURATOR, "curator"))
    assert r.status_code == 409 and r.json()["detail"] == o["refusal"]
    assert [t for t in registry.list_runs(kind=KIND) if json.loads(t["target"]).get("override")] == []


# ── the run ───────────────────────────────────────────────────────────────────────────────────────────────────────────

def _opened(monkeypatch) -> list[str]:
    opened: list[str] = []
    real = we.read_plain_file

    def spy(path, *a, **k):
        opened.append(path.name)
        return real(path, *a, **k)

    monkeypatch.setattr(we, "read_plain_file", spy)
    return opened


def test_it_continues_without_reopening_what_was_hashed_and_records_its_choice(world, monkeypatch):
    registry, client, headers, _root = world
    before = _capped_walk(registry, client, headers)
    hashed_before = sorted(p for p, s in before.items() if s == we.HASHED)
    out = client.post("/api/filesystems/share/hash-beyond-limits", headers=headers(CURATOR, "curator")).json()
    row = registry.get_activity(out["activity_id"])
    assert row["summary"].startswith(f"{ho.LABEL} · by ")
    d = json.loads(row["detail"])["override"]
    assert d["by"] == CURATOR and d["files"] == FILES - 2 and d["cost_shown"].startswith("One run only: ")
    assert d["ceiling"].startswith("at most 100.0 GB or about 8 hours")
    opened = _opened(monkeypatch)
    _execute_one(registry)
    after = _states(registry)
    assert all(after[f"f{i}.txt"] == we.HASHED for i in range(FILES)), after
    assert not set(hashed_before) & set(opened), "a file the last pass hashed is not opened again"
    assert sorted(opened) == sorted(p for p in before if before[p] == we.OVER_BUDGET)
    assert after["secrets.env"] == we.SECRET_NAME and "secrets.env" not in opened
    assert registry.get_activity(out["activity_id"])["status"] == "ok"


def test_cancel_keeps_what_was_done(world, monkeypatch):
    registry, client, headers, _root = world
    _capped_walk(registry, client, headers)
    out = client.post("/api/filesystems/share/hash-beyond-limits", headers=headers(CURATOR, "curator")).json()
    assert ho.running(registry, "share")["activity_id"] == out["activity_id"]
    c = client.post("/api/filesystems/share/hash-beyond-limits/cancel", headers=headers(CURATOR, "curator")).json()
    assert c["status"] == "cancelling" and c["activity_id"] == out["activity_id"]
    monkeypatch.setattr(ho, "CHECK_EVERY_SECONDS", 0.0)
    _execute_one(registry)
    after = _states(registry)
    assert sum(1 for s in after.values() if s == we.HASHED) == 2, "the hashes taken before are kept"
    assert sum(1 for s in after.values() if s == we.OVER_BUDGET) == FILES - 2
    newest = registry.list_filesystem_surveys("share")[0]["survey_data"]["walk_extensions"]["hashing"]
    assert newest["budget_stopped_by"] == "cancelled"
    assert newest["budget_words"] == (f"hashing stopped: cancelled by {CURATOR}; hashed 0 files and kept 2 from the "
                                      f"last pass, {FILES - 2} not hashed")
    r = client.post("/api/filesystems/share/hash-beyond-limits/cancel", headers=headers(CURATOR, "curator"))
    assert r.status_code == 409, "nothing is running now"
    assert registry.get_setting(ho.CANCEL_KEY + out["activity_id"]) is None, "a finished run's cancel is not kept"


def test_the_offer_loads_no_per_file_row(world, monkeypatch):
    registry, client, headers, _root = world
    _capped_walk(registry, client, headers)

    def no_rows(*_a, **_k):
        raise AssertionError("the page's offer read the per-file rows")

    monkeypatch.setattr(registry, "list_filesystem_walk_files", no_rows, raising=False)
    monkeypatch.setattr(type(registry), "list_filesystem_walk_files", no_rows)
    o = client.get("/api/filesystems/share/hash-beyond-limits", headers=headers(CURATOR, "curator")).json()
    assert o["offered"] is True and o["files"] == FILES - 2 and o["bytes"] == SIZE * (FILES - 2)


def test_a_kept_hash_is_not_used_for_a_file_over_a_lowered_limit(tmp_path):
    p = tmp_path / "f.txt"
    p.write_bytes(b"x" * SIZE)
    row = {"is_symlink": False, "modified_at": "t", "prior": {"f.txt": (SIZE, "t", "kept")}}
    kept = we.build_row("f.txt", p, p.stat(), limit=SIZE, **row)
    assert (kept["content_hash"], kept["hash_state"]) == ("kept", we.HASHED)
    over = we.build_row("f.txt", p, p.stat(), limit=SIZE - 1, **row)
    assert (over["content_hash"], over["hash_state"]) == ("", we.OVER_LIMIT)


def test_cancel_follows_the_same_rule(world):
    registry, client, headers, _root = world
    _capped_walk(registry, client, headers)
    client.post("/api/filesystems/share/hash-beyond-limits", headers=headers(CURATOR, "curator"))
    r = client.post("/api/filesystems/share/hash-beyond-limits/cancel", headers=headers(OTHER))
    assert r.status_code == 403


def test_the_next_ordinary_walk_is_capped_again(world):
    registry, client, headers, _root = world
    _capped_walk(registry, client, headers)
    client.post("/api/filesystems/share/hash-beyond-limits", headers=headers(CURATOR, "curator"))
    _execute_one(registry)
    again = _capped_walk(registry, client, headers)
    assert sum(1 for s in again.values() if s == we.OVER_BUDGET) == FILES - 2, "one run only, never a standing setting"


def test_the_override_never_reads_a_changed_file_from_the_old_hash(world, monkeypatch):
    registry, client, headers, root = world
    before = _capped_walk(registry, client, headers)
    first = min(p for p, s in before.items() if s == we.HASHED)
    (root / first).write_bytes(b"Z" * (SIZE + 1))                  # changed since: size differs
    client.post("/api/filesystems/share/hash-beyond-limits", headers=headers(CURATOR, "curator"))
    opened = _opened(monkeypatch)
    _execute_one(registry)
    assert first in opened, "a changed file is read again, never given its old hash"


# ── a lighter walk after the hash pass ────────────────────────────────────────────────────────────────────────────────

def _light_walk(registry, client, headers):
    out = client.post("/api/filesystems/share/folder-survey", headers=headers(CURATOR, "curator"), json={"queued": True}).json()
    assert out["status"] == "started", out
    _execute_one(registry)


def test_a_later_walk_that_did_not_hash_hides_neither_the_offer_nor_the_coverage(world):
    from resource_explorer.folder_survey_view import extensions_view

    registry, client, headers, _root = world
    _capped_walk(registry, client, headers)
    passed = registry.list_filesystem_walk_runs("share")[0]["run_id"]
    before = extensions_view(registry, "share")["hashing"]
    assert before["coverage"]["state"] == "capped" and "from_walk" not in before
    _light_walk(registry, client, headers)
    runs = registry.list_filesystem_walk_runs("share")
    assert len(runs) == 2 and not runs[0]["hashed"] and registry.newest_filesystem_hash_pass("share")["is_newest"] is False
    o = client.get("/api/filesystems/share/hash-beyond-limits", headers=headers(CURATOR, "curator")).json()
    assert o["offered"] and o["can_press"] and o["files"] == FILES - 2
    after = extensions_view(registry, "share")["hashing"]
    assert after["from_walk"] == passed and after["coverage"] == before["coverage"]


def test_going_beyond_the_limits_after_a_lighter_walk_hashes_what_was_left(world):
    registry, client, headers, _root = world
    first = _capped_walk(registry, client, headers)
    _light_walk(registry, client, headers)
    out = client.post("/api/filesystems/share/hash-beyond-limits", headers=headers(CURATOR, "curator"), json={}).json()
    assert out["status"] == "started", out
    _execute_one(registry)
    states = _states(registry)
    assert all(states[p] == we.HASHED for p in first if p != "secrets.env")
    newest = registry.newest_filesystem_hash_pass("share")
    assert newest["is_newest"] and int(newest["hashed"]) == FILES


def test_the_newest_hash_pass_is_kept_however_many_lighter_walks_follow(world):
    registry, client, headers, _root = world
    _capped_walk(registry, client, headers)
    kept = registry.list_filesystem_walk_runs("share")[0]["run_id"]
    row = registry.list_filesystem_walk_files("share", kept)[0]
    for i in range(we.WALK_RUNS_KEPT + 3):
        registry.add_filesystem_walk_files("share", f"2027-01-0{i + 1}T00:00:00", [{**row, "hash_state": "hashing_off", "content_hash": ""}])
    runs = [r["run_id"] for r in registry.list_filesystem_walk_runs("share")]
    assert len(runs) == we.WALK_RUNS_KEPT + 1 and runs[-1] == kept


@pytest.mark.parametrize("lighter_walk_after", [False, True])
def test_a_capped_pass_stored_before_coverage_was_still_says_why_and_is_offered(world, monkeypatch, lighter_walk_after):
    """A pass from before 2026-12-15 carries no coverage: the page said "0 files hashed", gave no reason and offered nothing."""
    from resource_explorer import folder_survey_view as fsv

    registry, client, headers, _root = world
    _capped_walk(registry, client, headers)
    whole = fsv.extensions_view(registry, "share")["hashing"]["coverage"]
    assert whole["state"] == "capped"
    listed = registry.list_filesystem_surveys

    def as_stored_then(slug):
        rows = listed(slug)
        for r in rows:
            ((r["survey_data"].get("walk_extensions") or {}).get("hashing") or {}).pop("coverage", None)
        return rows

    if lighter_walk_after:
        client.post("/api/filesystems/share/folder-survey", headers=headers(CURATOR, "curator"), json={"queued": True})
        _execute_one(registry)
    monkeypatch.setattr(registry, "list_filesystem_surveys", as_stored_then)
    got = fsv.extensions_view(registry, "share")["hashing"]
    assert got["coverage"] == whole and ("from_walk" in got) is lighter_walk_after
    assert client.get("/api/filesystems/share/hash-beyond-limits", headers=headers(CURATOR, "curator")).json()["offered"] is True
