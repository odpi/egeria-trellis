"""Byte identity for a file system with NOTHING recorded (BRIEF-RE-REACH-PROVENANCE-2026-11-30; the Architect's STOP-2
ruling): the summary JSON, the folder-survey card, the review and the reach answer, rendered in process through the app,
equal the bytes recorded on main 7f7b96c9 by this same test.

Record mode is the absence of the expected file: run on the base (where `fixtures/reach_bytes_base_7f7b96c9.json` does not
exist yet) the test writes the recording to the system temp folder (never into the working tree: the suite's guard forbids
it) and skips, naming the file; that file is then copied into the patch as the fixture. With the fixture present it compares. The declared differences are
exactly: six keys on each summary row (`reach_mode`, `reach_host`, `mount_kind`, `copied_at`, `copy_source`,
`lab_no_egeria`) and one key on the reach answer (`provenance`). Everything else must be equal, byte for byte, keys and
order included, with one declared change of value: a summary row never surveyed has `file_count` and
`data_file_count` null, where main had 0 ("not counted", not "none found"; review of #1204, `SUMMARY_NULL_UNTIL_SURVEYED`).

Deterministic: fixed registration time, fixed file times, the walk's measured duration and ctimes pinned before it is
stored, and the tree's temporary path replaced by `<TREE>`.

Host-independent (#1142 CI): the keys in HOST_KEYS hold the host the test runs on. They are replaced by `<HOST>` in the
render and in the expected bytes (the committed fixture is recorded already sanitised, so it holds no host detail), and
each is asserted present and non-empty in the live render where it is expected. The test also runs as if on another host
(`socket.gethostname` replaced for the whole test, CI's situation) and must pass the same way, and as if on a later day (`other_day`: Resource Explorer's clock frozen at FROZEN_DAY
while the answers render).
"""
from __future__ import annotations

import json
import os
import re
import socket
import tempfile
from pathlib import Path

import pytest

pytestmark = pytest.mark.usefixtures("signed_in_caller")

EXPECTED = Path(__file__).parent / "fixtures" / "reach_bytes_base_7f7b96c9.json"
#: One declared change of words: the page's one Publish sends the confirmed data classes (Send is gone, 2026-12-22) and links them (2026-12-23).
STAYS_CHANGED = ("go to Egeria only when you press Send.", "go to Egeria with the page's next Publish, on Describe, and are linked to their column once Egeria lists it.")
SUMMARY_KEYS_ADDED = ("reach_mode", "reach_host", "mount_kind", "copied_at", "copy_source", "lab_no_egeria")
REACH_KEYS_ADDED = ("provenance",)
#: A never-surveyed row's counts: null now, 0 on main (review of #1204). Asserted null, then compared as main's 0.
SUMMARY_NULL_UNTIL_SURVEYED = ("file_count", "data_file_count")
#: The folder-survey card's read gained the stage surveys and Start's lines that need Analysis, and (T71-8d) whether
#: Discovery's "Kinds of content and layouts" can run, and (W2c D5) the README step's own last result; the rest is byte for byte.
CARD_KEYS_ADDED = ("stage_surveys", "start_lines", "discovery_contents", "narrative_heads")
#: S8g D6: the walk's listing time, said apart from hashing's, in the walk's limits (the card's and its extensions').
LIMIT_KEYS_ADDED = ("listing_seconds",)
FIXED = 1764496800                       # every file and folder in the tree
REGISTERED = "2026-11-30T09:00:00"
SURVEYED = "2026-11-30T10:05:00+00:00"

#: Every host-dependent key the rendered answers carry, each with why. Nothing else is normalised.
HOST_KEYS = {
    "machine": "the walk records socket.gethostname() (walk_limits.machine), shown in the card's limits",
}
#: Where each host key appears in the live render, and how many times (asserted present and non-empty there).
HOST_KEY_COUNTS = {"walked.folder-survey": {"machine": 1}}
_HOST_RX = {k: re.compile(r'"' + re.escape(k) + r'":"([^"\\]*)"') for k in HOST_KEYS}
OTHER_HOST = "ci-runner-not-this-mac"


FROZEN_DAY = "2027-03-15T12:00:00+00:00"          # well after every fixture date


def _freeze_re_clock(monkeypatch, when: str) -> None:
    """Resource Explorer's own clock reads `when` while the answers render: every `datetime`, `date`, `time.time` (and
    the `datetime`/`time` modules) a `resource_explorer` module holds is replaced in that module only. Sign-in
    (trellis_auth) keeps the real clock, so the session token stays valid. Guards any render path that compares with
    "now" (an age, "N days ago", a dormancy hint) that a later change could add."""
    import datetime as _dt
    import sys
    import time as _time
    import types

    frozen = _dt.datetime.fromisoformat(when)

    class _FrozenDatetime(_dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return frozen.astimezone(tz) if tz is not None else frozen.astimezone(_dt.timezone.utc).replace(tzinfo=None)

        @classmethod
        def utcnow(cls):
            return frozen.astimezone(_dt.timezone.utc).replace(tzinfo=None)

        @classmethod
        def today(cls):
            return cls.utcnow()

    class _FrozenDate(_dt.date):
        @classmethod
        def today(cls):
            return frozen.date()

    ts = frozen.timestamp()
    dt_module = types.SimpleNamespace(**{**vars(_dt), "datetime": _FrozenDatetime, "date": _FrozenDate})
    time_module = types.SimpleNamespace(**{**vars(_time), "time": lambda: ts})
    for name, mod in list(sys.modules.items()):
        if not name.startswith("resource_explorer") or mod is None:
            continue
        for attr, val in list(vars(mod).items()):
            if val is _dt.datetime:
                monkeypatch.setattr(mod, attr, _FrozenDatetime)
            elif val is _dt.date:
                monkeypatch.setattr(mod, attr, _FrozenDate)
            elif val is _dt:
                monkeypatch.setattr(mod, attr, dt_module)
            elif val is _time:
                monkeypatch.setattr(mod, attr, time_module)
            elif val is _time.time:
                monkeypatch.setattr(mod, attr, lambda: ts)


def _host_free(answer: str, text: str, *, live: bool) -> str:
    """`text` with each HOST_KEYS value replaced by `<HOST>`. On a live render, each key must appear exactly where
    HOST_KEY_COUNTS says, non-empty, and nowhere else."""
    for key, rx in _HOST_RX.items():
        values = rx.findall(text)
        if live:
            assert len(values) == HOST_KEY_COUNTS.get(answer, {}).get(key, 0), (answer, key, len(values))
            assert all(v for v in values), (answer, key, "empty")
        text = rx.sub(f'"{key}":"<HOST>"', text)
    return text


def _pin(obj):
    """The walk's run-varying values, pinned: its measured seconds, and every ctime (a utime cannot set one)."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in ("walk_seconds", "listing_seconds"):
                out[k] = 0.0
            elif "ctime" in k or "creat" in k:         # last_creation_time and the like: a ctime underneath
                out[k] = "2026-11-30T00:00:00"
            else:
                out[k] = _pin(v)
        return out
    if isinstance(obj, list):
        return [_pin(v) for v in obj]
    return obj


@pytest.fixture(params=["this_host", "other_host", "other_day"])
def rendered(request, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from resource_explorer import mount_source
    from resource_explorer.auth import create_access_token

    # NOTHING recorded includes the mount source: with no mount table to read, the walk records none (mount_source.check
    # returns None), so this pins the same bytes. A recorded source is pinned in tests/test_mount_source.py.
    monkeypatch.setattr(mount_source, "read_mounts", lambda: None)
    from resource_explorer.registry import FileSystemEntity, ProjectRegistry
    from resource_explorer.surveyors.filesystem.local_filesystem_surveyor import LocalFileSystemSurveyor
    from resource_explorer.web.app import app
    from tests.zone_fakes import open_access

    if request.param == "other_host":
        monkeypatch.setattr(socket, "gethostname", lambda: OTHER_HOST)     # CI's situation: another host, start to end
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
    if request.param == "other_day":
        _freeze_re_clock(monkeypatch, FROZEN_DAY)        # the render as on a later day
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


#: D2/D7 bumped three steps; their version is named in the card's "step not installed here" sentence. The fixture keeps
#: the versions it was recorded with: each new version is mapped back to its old one before the bytes are compared.
STEP_VERSIONS_BUMPED = {"trellis-step-fs-activity 0.3.0": "trellis-step-fs-activity 0.2.1",
                        "trellis-step-fs-duplicates 0.3.0": "trellis-step-fs-duplicates 0.1.1",
                        "trellis-step-fs-permissions 0.2.0": "trellis-step-fs-permissions 0.1.1",
                        # A layout that does not start at the folder is not scored: the step's version, and its description.
                        "trellis-step-fs-layout-conformance 0.4.2": "trellis-step-fs-layout-conformance 0.3.0",
                        "Opens no file, and running it publishes nothing. With no profile": "Opens no file and publishes no name. With no profile",
                        "never scored, and a layout that does not start at this folder is not checked here.": "never scored."}


def test_nothing_recorded_renders_the_bytes_main_rendered(rendered):
    rendered = {k: _host_free(k, v, live=True) for k, v in rendered.items()}     # the host keys asserted, then <HOST>
    if not EXPECTED.exists():
        recorded = Path(tempfile.gettempdir()) / EXPECTED.name
        recorded.write_text(json.dumps(rendered, indent=1, sort_keys=True) + "\n")       # recorded host-free
        pytest.skip(f"recorded {recorded} ({len(rendered)} answers): this is the base run")
    expected = {k: _host_free(k, v, live=False) for k, v in json.loads(EXPECTED.read_text().replace(*STAYS_CHANGED)).items()}
    assert sorted(rendered) == sorted(expected)
    for key, base in expected.items():
        now = rendered[key]
        for bumped, was in STEP_VERSIONS_BUMPED.items():
            now = now.replace(bumped, was)              # D2/D7's step bumps, read as the fixture's versions
        if key == "summary":
            # the declared difference: six keys at the end of each row; the rest is equal, keys and order included
            rows_now = json.loads(now)
            for row in rows_now:
                if not row.get("last_surveyed_at"):
                    for k in SUMMARY_NULL_UNTIL_SURVEYED:
                        assert row[k] is None, (key, row["slug"], k)
                        row[k] = 0                      # main's bytes for the comparison below
            now_as_main = json.dumps(rows_now)
            assert json.dumps(_without(now_as_main, SUMMARY_KEYS_ADDED)) == json.dumps(json.loads(base)), key
            for row in json.loads(now):
                assert {k: row[k] for k in SUMMARY_KEYS_ADDED} == {
                    "reach_mode": "", "reach_host": "", "mount_kind": "", "copied_at": "", "copy_source": "",
                    "lab_no_egeria": False}
                assert list(row)[-6:] == list(SUMMARY_KEYS_ADDED)
        elif key.endswith(".reach"):
            assert json.dumps(_without(now, REACH_KEYS_ADDED)) == json.dumps(json.loads(base)), key
            assert json.loads(now)["provenance"]["mode_words"] == "not recorded"
        elif key.endswith(".folder-survey"):
            # the declared difference: two keys; everything else is main's bytes, keys and order included
            card_now = _without(now, CARD_KEYS_ADDED)
            for limits in (card_now.get("limits"), (card_now.get("extensions") or {}).get("limits")):
                if isinstance(limits, dict):
                    assert all(isinstance(limits.pop(k), float) for k in LIMIT_KEYS_ADDED), key
            assert json.dumps(card_now) == json.dumps(json.loads(base)), key
            card = json.loads(now)
            assert [p["stage"] for p in card["stage_surveys"]["stages"]] == ["scouting", "discovery", "assessment", "analysis"]
            assert card["start_lines"]["files_with_data_read"]["words"] == "not looked at yet"
        else:
            assert now == base, key           # the review: byte for byte
