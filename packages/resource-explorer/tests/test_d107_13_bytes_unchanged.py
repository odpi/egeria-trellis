"""D-107-13 byte identity: with NO tie in `surveyed_at`, GET /review and GET /folder-survey render the bytes main
7f7b96c9 rendered (the new tie order only decides among rows at the same time).

Record mode is the absence of `fixtures/d107_13_bytes_base_7f7b96c9.json`: run on the base, the test writes the recording
to the system temp folder (never into the working tree) and skips, naming it; that file is then copied in as the fixture.
With it present, the test compares byte for byte.

The fixture: one file system, three RE walk rows and one publish-proof row, every row at its own `surveyed_at`. Walk
values that vary by run (the measured seconds, ctimes) are pinned; the tree's temporary path is replaced by `<TREE>`.

Host-independent (the #1142 CI lesson): the keys in HOST_KEYS hold the host the test runs on. They are replaced by `<HOST>`
in the render and in the expected bytes (the committed fixture is recorded already sanitised), and each is asserted present
and non-empty in the live render where it is expected. The test also runs as if on another host (`socket.gethostname`
replaced for the whole test) and must pass the same way, and as if on a later day (`other_day`: Resource
Explorer's clock frozen at FROZEN_DAY while the answers render).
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

EXPECTED = Path(__file__).parent / "fixtures" / "d107_13_bytes_base_7f7b96c9.json"
#: One declared change of words: the page's one Publish sends the confirmed data classes (Send is gone, 2026-12-22) and links them (2026-12-23).
STAYS_CHANGED = ("go to Egeria only when you press Send.", "go to Egeria with the page's next Publish, on Describe, and are linked to their column once Egeria lists it.")
FIXED = 1764496800
TIMES = ("2026-11-01T10:00:00+00:00", "2026-11-02T10:00:00+00:00", "2026-11-03T10:00:00+00:00")
PROOF_AT = "2026-11-02T12:00:00+00:00"

#: Every host-dependent key the rendered answers carry, each with why. Nothing else is normalised.
HOST_KEYS = {
    "machine": "the walk records socket.gethostname() (walk_limits.machine), shown in the card's limits and its extensions' copy",
}
#: Where each host key appears in the live render, and how many times (asserted present and non-empty there).
HOST_KEY_COUNTS = {"folder-survey": {"machine": 2}}
_HOST_RX = {k: re.compile(r'"' + re.escape(k) + r'":"([^"\\]*)"') for k in HOST_KEYS}
OTHER_HOST = "ci-runner-not-this-mac"


CARD_KEYS_ADDED = ("stage_surveys", "start_lines", "discovery_contents",       # T71-8d: whether its press can run
                   "narrative_heads")                                       # W2c D5: the README step's own last result
#: D2/D7: the walk records the mount it read (walk_limits.mount), shown under the card's limits and its extensions'
#: copy. Its VALUES are the host's (apfs here, ext4 or overlay on a runner), so its keys are asserted and it is removed
#: before the bytes are compared; nothing else in the limits changed.
MOUNT_KEYS = {"fstype", "family", "kind"}
MOUNT_AT = (("limits",), ("extensions", "limits"))
#: D2/D7 bumped three steps; their version is named in the card's "step not installed here" sentence. The fixture keeps
#: the versions it was recorded with: each new version is mapped back to its old one before the bytes are compared.
STEP_VERSIONS_BUMPED = {"trellis-step-fs-activity 0.3.0": "trellis-step-fs-activity 0.2.1",
                        "trellis-step-fs-duplicates 0.3.0": "trellis-step-fs-duplicates 0.1.1",
                        "trellis-step-fs-permissions 0.2.0": "trellis-step-fs-permissions 0.1.1",
                        # A layout that does not start at the folder is not scored: the step's version, and its description.
                        "trellis-step-fs-layout-conformance 0.4.2": "trellis-step-fs-layout-conformance 0.3.0",
                        "Opens no file, and running it publishes nothing. With no profile": "Opens no file and publishes no name. With no profile",
                        "never scored, and a layout that does not start at this folder is not checked here.": "never scored."}
#: S8g D6: the walk's listing time, said apart from hashing's, in the walk's limits (the card's and its extensions').
LIMIT_KEYS_ADDED = ("listing_seconds",)
#: Keys the card's walk extensions gained since the base (S8g A follow-up: the folders as one pair of counts; D2/D7: what
#: the mount lets the owner and mode counts say).
EXTENSION_KEYS_ADDED = ("folder_pair", "ownership")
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
    if isinstance(obj, dict):
        return {k: (0.0 if k in ("walk_seconds", "listing_seconds") else "2026-11-30T00:00:00" if ("ctime" in k or "creat" in k) else _pin(v))
                for k, v in obj.items()}
    if isinstance(obj, list):
        return [_pin(v) for v in obj]
    return obj


@pytest.fixture(params=["this_host", "other_host", "other_day"])
def rendered(request, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from resource_explorer.auth import create_access_token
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
    registry.register_filesystem(FileSystemEntity(slug="notie", display_name="No tie", local_mount_point=str(root),
                                                  canonical_mount_point="/x/tree", registered_at="2026-11-01T09:00:00"))
    registry.record_reachability_check("notie", probed_at="2026-11-01T09:30:00+00:00", outcome="re_only",
                                       error_detail=json.dumps({"path": "/x/tree"}))
    base_sd = _pin(LocalFileSystemSurveyor(registry.get_filesystem("notie"), registry).run(profile_contents=False))
    for i, at in enumerate(TIMES):
        sd = {**base_sd, "surveyed_at": at, "surveyed_by": {"surveyor": "Resource Explorer", "reach": {"state": "re_only"}},
              "folder_narratives": [{"folder": f"f{i}", "file": f"f{i}/README.md", "title": f"walk {i}",
                                     "description": "d", "status": "proposal"}],
              "walk_extensions": {"run_id": at}}
        registry.add_filesystem_survey("notie", at, sd, source="survey-definition")
        if i == 1:      # a proof of the middle walk, at its own (later) time: no tie anywhere
            registry.add_filesystem_survey("notie", PROOF_AT, {**sd, "published_to_egeria": {
                "at": PROOF_AT, "report_read_back": True, "annotations_in_egeria": 2, "annotation_count": 2}},
                egeria_report_guid="rep-1", source="egeria-published")
    headers = {"Authorization": "Bearer " + create_access_token(user_id="bytes-tester", egeria_token="tok")}
    client = TestClient(app)
    if request.param == "other_day":
        _freeze_re_clock(monkeypatch, FROZEN_DAY)        # the render as on a later day
    out = {}
    for name in ("folder-survey", "review"):
        r = client.get(f"/api/filesystems/notie/{name}", headers=headers)
        assert r.status_code == 200, (name, r.text)
        out[name] = r.content.decode().replace(str(root), "<TREE>")
    return out


def test_no_tie_renders_the_bytes_main_rendered(rendered):
    rendered = {k: _host_free(k, v, live=True) for k, v in rendered.items()}     # the host keys asserted, then <HOST>
    if not EXPECTED.exists():
        recorded = Path(tempfile.gettempdir()) / EXPECTED.name
        recorded.write_text(json.dumps(rendered, indent=1, sort_keys=True) + "\n")       # recorded host-free
        pytest.skip(f"recorded {recorded} ({len(rendered)} answers): this is the base run")
    expected = {k: _host_free(k, v, live=False) for k, v in json.loads(EXPECTED.read_text().replace(*STAYS_CHANGED)).items()}
    assert sorted(rendered) == sorted(expected)
    for key, base in expected.items():
        if key == "folder-survey":
            # the declared difference: the card's read gained the stage surveys and Start's lines that need Analysis;
            # everything else is main's bytes, keys and order included
            text = rendered[key]
            for now, was in STEP_VERSIONS_BUMPED.items():
                assert now in text, now                 # each bump is in the card, then read as the fixture's version
                text = text.replace(now, was)
            card = json.loads(text)
            added = {k: card.pop(k) for k in CARD_KEYS_ADDED}
            for path in MOUNT_AT:
                holder = card
                for step in path:
                    holder = holder[step]
                mount = holder.pop("mount")
                assert set(mount) == MOUNT_KEYS and mount["fstype"] and mount["kind"], (path, mount)
            for limits in (card.get("limits"), (card.get("extensions") or {}).get("limits")):
                assert isinstance(limits, dict) and all(isinstance(limits.pop(k), float) for k in LIMIT_KEYS_ADDED), key
            ext = card.get("extensions")
            ext_added = {k: ext.pop(k) for k in EXTENSION_KEYS_ADDED} if isinstance(ext, dict) else {}
            assert json.dumps(card) == json.dumps(json.loads(base)), key
            if ext_added:
                fp = ext_added["folder_pair"]
                assert ext_added["ownership"] is None       # this walk kept no owner or mode, so there is nothing to say
                assert fp is None or set(fp) == {"total", "with_files", "no_file", "words", "note"}
            assert [p["stage"] for p in added["stage_surveys"]["stages"]] == ["scouting", "discovery", "assessment", "analysis"]
            continue
        assert rendered[key] == base, key
