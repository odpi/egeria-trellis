"""F1 step 2, stage A: the `fs_layout_conformance` step (names and sizes of the walk's rows, run through the layout
profiles the owner chose) and what Resource Explorer's host adds to its stored result.

Synthetic trees only. The step reads its three typed reads through a fake `inputs`; nothing here contacts Egeria and no
file of any tree is opened.
"""
from __future__ import annotations

import json
import os
import stat
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

# The step is a workspace package that RE does not depend on (a host loads steps), and the test job installs no step, so
# its source root is put on sys.path here: importable, not installed, and not discoverable as an entry point.
_STEP_SRC = (Path(__file__).resolve().parents[2] / "trellis-analytics" / "examples" / "steps" / "fs_layout_conformance" / "src")
if str(_STEP_SRC) not in sys.path:
    sys.path.insert(0, str(_STEP_SRC))

from fs_layout_conformance import step as S  # noqa: E402
from resource_explorer import layout_conformance_host as host

SLUG = "lab"


class FakeOds:
    def __init__(self, rows=None, chosen=(), walk=True, capped=0, files=None):
        self.rows = [] if rows is None else rows
        self.events = [{"id": i, "locator": p, "kind": S.CHOICE_KIND, "choice": "chosen", "action": "set"}
                       for i, p in enumerate(chosen, 1)]
        self.walk = walk
        self.capped = capped
        self.files = len(self.rows) if files is None else files
        self.read_rows = 0

    def resource_scope_events(self, resource_type, slug):
        assert (resource_type, slug) == ("filesystem", SLUG)
        return list(self.events)

    def filesystem_walk_runs(self, slug, limit=2):
        return [{"run_id": "2026-12-01T10:00:00", "files": self.files, "capped": self.capped}] if self.walk else []

    def filesystem_walk_files(self, slug, run_id):
        self.read_rows += 1
        return list(self.rows)


def _inputs(ods):
    return SimpleNamespace(slug=SLUG, ods=ods)


def _row(path, size=10):
    return {"file_path": path, "size_bytes": size}


def _bids(extra=()):
    rows = [_row("dataset_description.json"), _row("README"), _row("participants.tsv")]
    for s in (1, 2, 3):
        rows.append(_row(f"sub-0{s}/anat/sub-0{s}_T1w.nii.gz", 100))
    rows += [_row(p) for p in extra]
    return rows


def _profiles(result):
    return json.loads(result["value"]["Profiles"])


@pytest.fixture(autouse=True)
def work_dir(tmp_path, monkeypatch):
    d = tmp_path / "work"
    d.mkdir()
    monkeypatch.setenv(S.WORK_DIR_ENV, str(d))
    return d


# ── the words of absence ───────────────────────────────────────────────────────────────────────────────────────

def test_no_profile_chosen_says_so_and_measures_nothing():
    ods = FakeOds(rows=_bids(), chosen=())
    (r,) = S.run(_inputs(ods))
    assert r["state"] == "not_established" and r["summary"] == "not measured · no profile chosen"
    assert "value" not in r, "nothing was measured, so no number is stored"
    assert ods.read_rows == 0, "the rows are not even read"


def test_a_chosen_profile_with_no_walk_says_walk_first():
    (r,) = S.run(_inputs(FakeOds(chosen=("bids-dataset",), walk=False)))
    assert r["state"] == "not_established" and r["summary"].startswith("not measured · walk first")


def test_a_walk_with_no_files_is_nothing_found_not_a_pass():
    (r,) = S.run(_inputs(FakeOds(rows=[], chosen=("bids-dataset",), files=0)))
    assert r["state"] == "nothing_found" and r["value"]["Files Walked"] == 0 and "Profiles" not in r["value"]


def test_a_walk_past_the_row_limit_is_not_measured_with_its_count_and_is_not_read(monkeypatch):
    monkeypatch.setattr(S, "MAX_ROWS", 5)
    ods = FakeOds(rows=_bids(), chosen=("bids-dataset",), files=6)
    (r,) = S.run(_inputs(ods))
    assert r["state"] == "not_established" and "too many files to check here (6)" in r["summary"]
    assert ods.read_rows == 0


# ── a profile that declares conformance ─────────────────────────────────────────────────────────────────────────

def test_a_conformance_profile_is_scored_with_the_rules_that_fired():
    ods = FakeOds(rows=_bids(extra=["stray.txt"]), chosen=("bids-dataset",))
    (r,) = S.run(_inputs(ods))
    assert r["state"] == "measured"
    (b,) = _profiles(r)
    assert b["profile_id"] == "bids-dataset" and b["declares_conformance"] is True and b["state"] == "checked"
    assert 0 <= b["score"] < 1 and b["findings_total"] >= 1 and b["checked"] >= b["conformant"]
    assert b["content_fields"] == "not checked: no file content is read"
    assert r["value"]["Findings"] == b["findings_total"]
    assert r["value"]["Model Note"] == S.MODEL_WORDS and "older layout model" in S.MODEL_WORDS
    assert "% conformant" in b["headline"] and b["rules"], "the rules that fired are named"
    assert any("stray.txt" in e for rule in b["rules"] for e in rule["examples"])


def test_examples_are_capped_and_the_rest_counted():
    extra = [f"stray{i:03d}.txt" for i in range(S.FILE_CAP + 15)]
    (r,) = S.run(_inputs(FakeOds(rows=_bids(extra=extra), chosen=("bids-dataset",))))
    (b,) = _profiles(r)
    big = [rule for rule in b["rules"] if rule["count"] > S.FILE_CAP]
    assert big, "a rule with more findings than the cap fired"
    for rule in b["rules"]:
        assert len(rule["examples"]) <= S.FILE_CAP
        assert rule["count"] == len(rule["examples"]) + rule["more"], "every finding is shown or counted"


def test_the_rules_shown_are_bounded_too(monkeypatch):
    monkeypatch.setattr(S, "RULE_CAP", 1)
    (r,) = S.run(_inputs(FakeOds(rows=_bids(extra=["stray.txt"]), chosen=("bids-dataset",))))
    (b,) = _profiles(r)
    assert len(b["rules"]) == 1 and b["rules_more"] >= 0


def test_a_capped_walk_says_it_checked_the_walked_part_only():
    (r,) = S.run(_inputs(FakeOds(rows=_bids(), chosen=("bids-dataset",), capped=1)))
    assert r["value"]["Walk Capped"] == "yes" and "walked part only" in r["summary"]


# ── a profile that only recognises: never conformant, never a score ────────────────────────────────────────────

def test_only_recognition_profiles_chosen_is_not_measured_and_says_recognised_only():
    rows = [_row("pyproject.toml"), _row("src/a.py"), _row("README.md")]
    (r,) = S.run(_inputs(FakeOds(rows=rows, chosen=("code-repo",))))
    assert r["state"] == "not_established"
    assert r["summary"].startswith("not measured · recognised only")
    low = r["summary"].lower()
    assert "conformant" not in low.replace("declares no conformance checks", "") and "%" not in low
    (b,) = _profiles(r)
    assert b["declares_conformance"] is False and b["state"] == "recognised_only"
    assert "score" not in b and "findings_total" not in b and "headline" not in b
    assert set(b["recognition"]) == {"files", "classified_share", "hidden_share", "unclassified_share"}
    assert r["value"]["Profiles Checked"] == 0


def test_a_mix_scores_the_one_and_recognises_the_other():
    ods = FakeOds(rows=_bids(), chosen=("bids-dataset", "code-repo"))
    (r,) = S.run(_inputs(ods))
    assert r["state"] == "measured"
    by = {b["profile_id"]: b for b in _profiles(r)}
    assert by["bids-dataset"]["state"] == "checked" and by["code-repo"]["state"] == "recognised_only"
    assert r["value"]["Profiles Chosen"] == 2 and r["value"]["Profiles Checked"] == 1
    assert "code-repo" in r["summary"] and "recognised only" in r["summary"]


# ── unreadable ─────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_chosen_profile_that_no_longer_exists_is_unreadable_and_named():
    (r,) = S.run(_inputs(FakeOds(rows=_bids(), chosen=("no-such-profile",))))
    assert r["state"] == "not_established" and "unreadable" in r["summary"] and "no-such-profile" in r["summary"]


def test_one_unreadable_profile_does_not_hide_the_others():
    (r,) = S.run(_inputs(FakeOds(rows=_bids(), chosen=("bids-dataset", "no-such-profile"))))
    assert r["state"] == "measured"
    by = {b["profile_id"]: b for b in _profiles(r)}
    assert by["no-such-profile"]["state"] == "unreadable" and by["bids-dataset"]["state"] == "checked"


def test_a_duplicate_path_is_unreadable_rows_not_a_crash():
    (r,) = S.run(_inputs(FakeOds(rows=[_row("a.txt"), _row("a.txt")], chosen=("bids-dataset",))))
    assert r["state"] == "not_established" and "unreadable rows" in r["summary"]


def test_a_path_with_a_tab_is_unreadable_rows_not_a_crash():
    (r,) = S.run(_inputs(FakeOds(rows=[_row("a\tb.txt")], chosen=("bids-dataset",))))
    assert r["state"] == "not_established" and "unreadable rows" in r["summary"]


# ── the choice read ────────────────────────────────────────────────────────────────────────────────────────────

def test_the_chosen_set_is_each_locators_latest_event_of_the_kind():
    ev = [{"id": 1, "locator": "a", "kind": S.CHOICE_KIND, "choice": "chosen", "action": "set"},
          {"id": 2, "locator": "b", "kind": S.CHOICE_KIND, "choice": "chosen", "action": "set"},
          {"id": 3, "locator": "a", "kind": S.CHOICE_KIND, "choice": "", "action": "clear"},
          {"id": 4, "locator": "c", "kind": "folder", "choice": "include", "action": "set"},      # another kind: ignored
          {"id": 5, "locator": "a", "kind": S.CHOICE_KIND, "choice": "chosen", "action": "set"},   # chosen again
          {"id": 6, "locator": "b", "kind": S.CHOICE_KIND, "choice": "", "action": "clear"}]
    assert S.chosen_profiles(ev) == ["a"]
    assert S.chosen_profiles([]) == []


def test_at_most_five_profiles_are_run(monkeypatch):
    ids = ("bids-dataset", "cae-sweep", "code-repo", "docs-site", "fea-sweep", "generic-relevance")
    (r,) = S.run(_inputs(FakeOds(rows=_bids(), chosen=ids)))
    assert len(_profiles(r)) == S.PROFILE_CAP == 5


# ── the private work folder ────────────────────────────────────────────────────────────────────────────────────

def test_the_work_folder_holds_names_and_sizes_only_is_private_and_is_removed(work_dir, monkeypatch):
    seen = {}
    real = S.check_profile

    def spy(pid, listing, work, dirs=(), keep=False):
        seen["mode"] = stat.S_IMODE(os.stat(work).st_mode)
        seen["name"] = work.name
        seen["lines"] = listing.read_text().splitlines()
        return real(pid, listing, work)

    monkeypatch.setattr(S, "check_profile", spy)
    S.run(_inputs(FakeOds(rows=_bids(), chosen=("bids-dataset",))))
    assert seen["mode"] == 0o700 and seen["name"].startswith(S.WORK_PREFIX)
    for line in seen["lines"]:
        path, size = line.split("\t")             # exactly a name and a size: nothing else
        assert size.isdigit() and not path.startswith("/")
    assert list(work_dir.iterdir()) == [], "removed when the run ends"


def test_the_work_folder_is_removed_when_the_run_fails(work_dir, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("the checker failed")

    monkeypatch.setattr(S, "check_profile", boom)
    with pytest.raises(RuntimeError):
        S.run(_inputs(FakeOds(rows=_bids(), chosen=("bids-dataset",))))
    assert list(work_dir.iterdir()) == []


def test_a_stale_work_folder_is_swept_at_the_start_and_nothing_else_is(work_dir):
    old = work_dir / f"{S.WORK_PREFIX}old"
    fresh = work_dir / f"{S.WORK_PREFIX}fresh"
    other = work_dir / "somebody-elses"
    for d in (old, fresh, other):
        d.mkdir()
        (d / "paths.tsv").write_text("a\t1\n")
    long_ago = time.time() - S.STALE_AFTER_SECONDS - 60
    os.utime(old, (long_ago, long_ago))
    os.utime(other, (long_ago, long_ago))
    assert S.sweep_stale(work_dir) == 1
    assert not old.exists() and fresh.exists() and other.exists()


def test_a_run_sweeps_a_stale_folder_a_killed_worker_left(work_dir):
    old = work_dir / f"{S.WORK_PREFIX}killed"
    old.mkdir()
    (old / "paths.tsv").write_text("secret-looking-name.txt\t1\n")
    long_ago = time.time() - S.STALE_AFTER_SECONDS - 60
    os.utime(old, (long_ago, long_ago))
    S.run(_inputs(FakeOds(rows=_bids(), chosen=("bids-dataset",))))
    assert list(work_dir.iterdir()) == []


# ── what the host adds: the reach and the secret-name rule ─────────────────────────────────────────────────────

def _fs(**kw):
    return SimpleNamespace(**{"reach_mode": "", "reach_host": "", "mount_kind": "", "copied_at": "", "copy_source": "", **kw})


def test_the_hosts_unaffected_words_match_the_steps_rules_note_exactly():
    """host.UNAFFECTED and step.NAME_AND_DEPTH_WORDS are two independent constants that must say the same thing
    (the host's reach sentence and the step's own Rules Note), so they cannot drift apart again."""
    assert host.UNAFFECTED == S.NAME_AND_DEPTH_WORDS


def test_a_copy_says_it_is_a_copy_and_that_name_rules_are_unaffected():
    s = host.reach_stamp(_fs(reach_mode="copy", copied_at="2026-11-20", copy_source="rsync://backup-host/data"))
    assert s["Reach Mode"] == "copy" and s["Copied At"] == "2026-11-20"
    assert "a copy, not the original" in s["Reach Words"] and "unaffected by reach" in s["Reach Words"]


def test_a_mount_says_so_with_its_kind():
    s = host.reach_stamp(_fs(reach_mode="mount", mount_kind="nfs4", reach_host="nas01"))
    assert s["Mount Kind"] == "nfs4" and "mount over nfs4" in s["Reach Words"]


def test_the_stamp_never_carries_the_host_or_the_copy_source():
    s = host.reach_stamp(_fs(reach_mode="copy", reach_host="nas01", copy_source="rsync://backup-host/data", copied_at="d"))
    assert set(s) == {"Reach Mode", "Mount Kind", "Copied At", "Reach Words"}
    flat = json.dumps(s)
    assert "nas01" not in flat and "backup-host" not in flat


def test_an_unrecorded_reach_says_nothing_it_cannot_know():
    s = host.reach_stamp(_fs())
    assert s["Reach Mode"] == "not recorded" and s["Reach Words"] == ""
    assert host.reach_stamp(_fs(reach_mode="local"))["Reach Words"] == "local disk"


def test_the_host_stamps_the_stored_annotation_and_withholds_secret_named_examples():
    from trellis_analytics.envelope import Envelope, ResultState
    from trellis_analytics.step import StepAnnotation

    blocks = [{"profile_id": "p", "rules": [{"rule_id": "r", "count": 3, "more": 1,
                                             "examples": ["a/.env", "a/ok.txt", "keys/server.key"]}]}]
    ann = StepAnnotation(annotation_type="ResourceProfileAnnotation", analysis_step=host.STEP, scope=SLUG,
                         resource_properties={"Profiles": json.dumps(blocks)},
                         envelope=Envelope(result_state=ResultState.MEASURED, producing_run="r", measured_at="t",
                                           producer_version="0", scope=SLUG))
    host.apply([ann], _fs(reach_mode="copy", copied_at="d"))
    out = json.loads(ann.resource_properties["Profiles"])[0]["rules"][0]
    assert out["examples"] == [host.WITHHELD, "a/ok.txt", host.WITHHELD]
    assert out["count"] == 3 and out["more"] == 1, "the counts are untouched"
    assert ann.resource_properties["Reach Mode"] == "copy"


def test_a_sweep_by_another_run_never_takes_the_folder_of_a_run_in_progress(work_dir, monkeypatch):
    """The folder is touched before each profile, so even a run that began more than the stale age ago is fresh when a
    second run's sweep looks at it; and a folder only the sweep's own age test could take is the only kind it takes."""
    real_pathlist = S._pathlist
    seen = {}

    def aged(rows, target):
        n = real_pathlist(rows, target)
        long_ago = time.time() - S.STALE_AFTER_SECONDS - 600
        os.utime(target.parent, (long_ago, long_ago))               # this run began long ago
        return n

    real_check = S.check_profile

    def spy(pid, listing, work, dirs=(), keep=False):
        seen["swept"] = S.sweep_stale(work_dir)                    # another run starts now
        seen["still_there"] = work.exists()
        return real_check(pid, listing, work, dirs)

    monkeypatch.setattr(S, "_pathlist", aged)
    monkeypatch.setattr(S, "check_profile", spy)
    S.run(_inputs(FakeOds(rows=_bids(), chosen=("bids-dataset",))))
    assert seen == {"swept": 0, "still_there": True}


# ── RE layout L1: the host's own profile folders (the `layout_profile_dirs` read) ───────────────────────────────

class OdsWithOwnProfiles(FakeOds):
    def __init__(self, dirs, **kw):
        super().__init__(**kw)
        self.dirs = [str(d) for d in dirs]

    def layout_profile_dirs(self):
        return list(self.dirs)


def test_a_profile_of_the_owners_own_runs_and_its_block_records_the_configuration(tmp_path):
    mine = tmp_path / "mine"
    mine.mkdir()
    (mine / "my-bids.yaml").write_text("profile_id: my-bids\nversion: 0.1.0\nstatus: proposed\napplies_to: any\nextends: [bids-dataset]\n"
                                       "roles: [component]\nrelevance: {primary: [component], supporting: [], hidden: []}\nrules: []\n",
                                       encoding="utf-8")
    ods = OdsWithOwnProfiles([mine], rows=_bids(extra=["stray.txt"]), chosen=("my-bids",))
    (r,) = S.run(_inputs(ods))
    (b,) = _profiles(r)
    assert b["state"] == "checked" and b["default_configuration"] is False and b["overlays"] == ["my-bids"]
    assert [c["profile_id"] for c in b["chain"]][:2] == ["my-bids", "bids-dataset"] and len(b["config_sha256"]) == 64
    assert "non-default configuration: my-bids" in r["summary"]


def test_a_host_with_no_folders_read_runs_the_shipped_profiles_as_before():
    ods = FakeOds(rows=_bids(), chosen=("bids-dataset",))
    assert not hasattr(ods, "layout_profile_dirs")
    (r,) = S.run(_inputs(ods))
    (b,) = _profiles(r)
    assert b["state"] == "checked" and b["default_configuration"] is True and b["overlays"] == []
    assert "non-default" not in r["summary"]

def _nested_only(tmp_path):
    """An owner's own profile whose only check is of folders inside a study: nothing at the top level is its business."""
    mine = tmp_path / "mine"
    mine.mkdir()
    (mine / "study-parts.yaml").write_text(
        "profile_id: study-parts\nversion: 0.1.0\nstatus: proposed\napplies_to: any\n"
        "roles: [component]\nrelevance: {primary: [component], supporting: [], hidden: []}\nrules: []\n"
        "path_grammar:\n  - {id: PG-study, pattern: 'study-{n}', tokens: {n: {regex: '[0-9]+'}}, yields: study, basis: convention, "
        "confidence: high, evidence: made up, tuned_on: [made up]}\n"
        "allowed_only:\n  - {id: AO-study, under: [PG-study], files: [data.csv], basis: convention, confidence: high, evidence: made up}\n",
        encoding="utf-8")
    return mine


def test_a_layout_that_covers_nothing_here_is_not_measured_never_100_percent(tmp_path):
    """The recognizer scores nothing checked as 1.0."""
    ods = OdsWithOwnProfiles([_nested_only(tmp_path)], rows=[_row("notes/todo.txt"), _row("notes/plan.txt")], chosen=("study-parts",))
    (r,) = S.run(_inputs(ods))
    (b,) = _profiles(r)
    assert b["state"] == "checked" and b["checked"] == 0, b
    assert b["score"] is None and b["headline"] == S.NOTHING_CHECKED_WORDS
    assert r["state"] == "not_established" and "Findings" not in r["value"]
    assert "100%" not in r["summary"] and r["summary"].startswith("not measured · ")


def test_a_layout_that_covers_nothing_beside_one_that_checked_something_keeps_the_measured_result(tmp_path):
    ods = OdsWithOwnProfiles([_nested_only(tmp_path)], rows=_bids(), chosen=("bids-dataset", "study-parts"))
    (r,) = S.run(_inputs(ods))
    by = {b["profile_id"]: b for b in _profiles(r)}
    assert r["state"] == "measured" and by["bids-dataset"]["score"] is not None
    assert by["study-parts"]["score"] is None and S.NOTHING_CHECKED_WORDS in r["summary"]


def test_a_layout_that_covers_nothing_beside_a_recognise_only_one_is_not_measured(tmp_path):
    """Neither gave a verdict: "measured" with 0 findings would read as conformant."""
    ods = OdsWithOwnProfiles([_nested_only(tmp_path)], rows=[_row("notes/todo.txt"), _row("notes/plan.txt")],
                             chosen=("study-parts", "code-repo"))
    (r,) = S.run(_inputs(ods))
    by = {b["profile_id"]: b["state"] for b in _profiles(r)}
    assert by == {"study-parts": "checked", "code-repo": "recognised_only"}
    assert r["state"] == "not_established" and "Findings" not in r["value"]
    assert r["reason"] == S.NOTHING_CHECKED_WORDS and "recognised only" in r["summary"]
