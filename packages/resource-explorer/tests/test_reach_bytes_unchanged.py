"""Byte identity for a file system with NOTHING recorded (BRIEF-RE-REACH-PROVENANCE-2026-11-30; the Architect's STOP-2
ruling): the summary JSON, the folder-survey card, the review and the reach answer, rendered in process through the app,
equal the bytes recorded on main 7f7b96c9 by this same test.

Record mode is the absence of the expected file: run on the base (where `fixtures/reach_bytes_base_7f7b96c9.json` does not
exist yet) the test writes the recording to the system temp folder (never into the working tree: the suite's guard forbids
it) and skips, naming the file; that file is then copied into the patch as the fixture. With the fixture present it compares. The declared differences are
exactly: six keys on each summary row (`reach_mode`, `reach_host`, `mount_kind`, `copied_at`, `copy_source`,
`lab_no_egeria`) and one key on the reach answer (`provenance`). Everything else must be equal, byte for byte, keys and
order included.

Deterministic: fixed registration time, fixed file times, the walk's measured duration and ctimes pinned before it is
stored, and the tree's temporary path replaced by `<TREE>`.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

import pytest

pytestmark = pytest.mark.usefixtures("signed_in_caller")

EXPECTED = Path(__file__).parent / "fixtures" / "reach_bytes_base_7f7b96c9.json"
SUMMARY_KEYS_ADDED = ("reach_mode", "reach_host", "mount_kind", "copied_at", "copy_source", "lab_no_egeria")
REACH_KEYS_ADDED = ("provenance",)
FIXED = 1764496800                       # every file and folder in the tree
REGISTERED = "2026-11-30T09:00:00"
SURVEYED = "2026-11-30T10:05:00+00:00"


def _pin(obj):
    """The walk's run-varying values, pinned: its measured seconds, and every ctime (a utime cannot set one)."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k == "walk_seconds":
                out[k] = 0.0
            elif "ctime" in k or "creat" in k:         # last_creation_time and the like: a ctime underneath
                out[k] = "2026-11-30T00:00:00"
            else:
                out[k] = _pin(v)
        return out
    if isinstance(obj, list):
        return [_pin(v) for v in obj]
    return obj


@pytest.fixture
def rendered(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from resource_explorer.auth import create_access_token
    from resource_explorer.registry import FileSystemEntity, ProjectRegistry
    from resource_explorer.surveyors.filesystem.local_filesystem_surveyor import LocalFileSystemSurveyor
    from resource_explorer.web.app import app
    from tests.zone_fakes import open_access

    registry = ProjectRegistry(db_path=str(tmp_path / "bytes.db"))
    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **k: setattr(self, "__dict__", registry.__dict__) or None)
    open_access(monkeypatch, caller_if_none="bytes-tester")
    root = tmp_path / "tree"
    (root / "docs").mkdir(parents=True)
    (root / "a.csv").write_text("a,b\n1,2\n")
    (root / "docs" / "README.md").write_text("# Tree\nA small tree.\n")
    for p in (root / "a.csv", root / "docs" / "README.md", root / "docs", root):
        os.utime(p, (FIXED, FIXED))
    registry.register_filesystem(FileSystemEntity(slug="walked", display_name="Walked", local_mount_point=str(root),
                                                  canonical_mount_point="/x/tree", description="a description",
                                                  registered_at=REGISTERED))
    registry.register_filesystem(FileSystemEntity(slug="bare", display_name="Bare", local_mount_point=str(root),
                                                  registered_at=REGISTERED))
    registry.record_reachability_check("walked", probed_at="2026-11-30T10:00:00+00:00", outcome="re_only",
                                       error_detail=json.dumps({"path": "/x/tree"}))
    sd = LocalFileSystemSurveyor(registry.get_filesystem("walked"), registry).run(profile_contents=False)
    sd = _pin(sd)
    sd["surveyed_at"] = SURVEYED
    sd["surveyed_by"] = {"surveyor": "Resource Explorer", "reach": {"state": "re_only"}}
    registry.add_filesystem_survey("walked", SURVEYED, sd, source="survey-definition")

    headers = {"Authorization": "Bearer " + create_access_token(user_id="bytes-tester", egeria_token="tok")}
    client = TestClient(app)
    out = {}
    paths = {"summary": "/api/filesystems/"}
    for slug in ("walked", "bare"):
        for name in ("folder-survey", "review", "reach"):
            paths[f"{slug}.{name}"] = f"/api/filesystems/{slug}/{name}"
    for key, path in paths.items():
        r = client.get(path, headers=headers)
        assert r.status_code == 200, (path, r.text)
        out[key] = r.content.decode().replace(str(root), "<TREE>")
    return out


def _without(text: str, keys) -> object:
    """The JSON with the declared keys removed (from each row of a list, or from the object)."""
    data = json.loads(text)
    rows = data if isinstance(data, list) else [data]
    for row in rows:
        for k in keys:
            row.pop(k, None)
    return data


def test_nothing_recorded_renders_the_bytes_main_rendered(rendered):
    if not EXPECTED.exists():
        recorded = Path(tempfile.gettempdir()) / EXPECTED.name
        recorded.write_text(json.dumps(rendered, indent=1, sort_keys=True) + "\n")
        pytest.skip(f"recorded {recorded} ({len(rendered)} answers): this is the base run")
    expected = json.loads(EXPECTED.read_text())
    assert sorted(rendered) == sorted(expected)
    for key, base in expected.items():
        now = rendered[key]
        if key == "summary":
            # the declared difference: six keys at the end of each row; the rest is equal, keys and order included
            assert json.dumps(_without(now, SUMMARY_KEYS_ADDED)) == json.dumps(json.loads(base)), key
            for row in json.loads(now):
                assert {k: row[k] for k in SUMMARY_KEYS_ADDED} == {
                    "reach_mode": "", "reach_host": "", "mount_kind": "", "copied_at": "", "copy_source": "",
                    "lab_no_egeria": False}
                assert list(row)[-6:] == list(SUMMARY_KEYS_ADDED)
        elif key.endswith(".reach"):
            assert json.dumps(_without(now, REACH_KEYS_ADDED)) == json.dumps(json.loads(base)), key
            assert json.loads(now)["provenance"]["mode_words"] == "not recorded"
        else:
            assert now == base, key           # the folder-survey card and the review: byte for byte
