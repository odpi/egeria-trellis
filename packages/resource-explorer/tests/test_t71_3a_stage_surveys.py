"""T71-3a: the walk opens no file by default; the file system's steps are re-staged and carry a cost class; the stage
reference page is generated from the catalog; the fingerprint press reads the newest walk that kept hashes.

Synthetic trees only. Opens are counted with an audit hook (the interpreter's own `open` event), not read from a flag.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from resource_explorer import stage_reference
from resource_explorer.surveyors import analysis_catalog_reader as acr
from resource_explorer.surveyors import survey_step_host
from resource_explorer.surveyors.filesystem import narrative_docs
from resource_explorer.surveyors.filesystem import walk_extensions as we
from resource_explorer.surveyors.filesystem import walk_fingerprints as wf
from resource_explorer.surveyors.filesystem.local_filesystem_surveyor import LocalFileSystemSurveyor
from tests.library_step_install import EXAMPLE_STEPS, install_steps, pythonpath  # noqa: F401 - the fixture
from tests.test_files_walk_extensions import _register, _tree, registry  # noqa: F401 - fixtures reused

# ── counting opens ─────────────────────────────────────────────────────────────────────────────────────────────────────────
_WATCH: dict = {"root": None, "opened": []}


def _audit(event, args):
    if event == "open" and _WATCH["root"] and isinstance(args[0], (str, bytes, os.PathLike)):
        path = os.fsdecode(args[0])
        if path.startswith(_WATCH["root"]):
            _WATCH["opened"].append(path)


sys.addaudithook(_audit)


def _walk_counting(registry, root, content_work=None, **kw):
    fs = registry.get_filesystem("walkme") or _register(registry, root)
    _WATCH["root"], _WATCH["opened"] = str(root.resolve()), []
    try:
        sd = LocalFileSystemSurveyor(fs, registry).run(profile_contents=False, walk_extensions=True, content_work=content_work)
        we.attach_extensions(fs, registry, sd, led_by="re", **kw)
        registry.add_filesystem_survey(fs_slug="walkme", surveyed_at=sd["surveyed_at"], survey_data=sd, egeria_report_guid="")
    finally:
        opened, _WATCH["root"] = list(_WATCH["opened"]), None
    return fs, sd, [Path(p).relative_to(root.resolve()).as_posix() for p in opened]


@pytest.fixture(autouse=True)
def _no_operator_overrides(monkeypatch):
    monkeypatch.delenv(we.HASH_ENV, raising=False)
    monkeypatch.delenv(we.HEADS_ENV, raising=False)


# ── the default walk opens no file ───────────────────────────────────────────────────────────────────────────────────────────
def test_the_default_walk_opens_no_file(registry, tmp_path):
    fs, sd, opened = _walk_counting(registry, _tree(tmp_path))
    assert opened == []
    block = sd["walk_extensions"]
    assert block["content_work"]["hashing"] == "metadata only" and block["content_work"]["narrative_heads"] is False
    assert "no file opened" in block["content_work"]["words"] and "narrative heads not read" in block["content_work"]["words"]
    rows = registry.list_filesystem_walk_files("walkme", block["run_id"])
    assert rows and {r["hash_state"] for r in rows} <= {we.HASHING_OFF, we.LINK}
    assert block["hashing"]["off"] is True and block["hashing"]["hashed_files"] == 0


def test_a_walk_asked_for_hashes_opens_files_and_says_so(registry, tmp_path):
    _, sd, opened = _walk_counting(registry, _tree(tmp_path), we.ContentWork(hash=True))
    assert opened and ".env" not in opened                      # a secret-looking name is never opened
    cw = sd["walk_extensions"]["content_work"]
    assert cw["hashing"] == "with hashes" and cw["narrative_heads"] is False and "with hashes" in cw["words"]


def test_a_walk_asked_for_heads_opens_only_the_narrative_candidates(registry, tmp_path):
    _, sd, opened = _walk_counting(registry, _tree(tmp_path), we.ContentWork(heads=True))
    assert set(opened) == {"README.md", "LICENSE", "data/payroll.txt"}
    assert sd["walk_extensions"]["content_work"]["hashing"] == "metadata only"
    assert sd["walk_extensions"]["narratives"]["heads_read"] is True


def test_the_operator_environment_sets_the_default_and_a_caller_overrides_it(monkeypatch, registry, tmp_path):
    monkeypatch.setenv(we.HASH_ENV, "1048576")
    monkeypatch.setenv(we.HEADS_ENV, "1")
    assert we.default_content_work() == we.ContentWork(hash=True, heads=True)
    _, sd, opened = _walk_counting(registry, _tree(tmp_path))
    assert opened and sd["walk_extensions"]["content_work"]["hashing"] == "with hashes"
    monkeypatch.setenv(we.HASH_ENV, "0")
    assert we.default_content_work().hash is False             # zero is off, as it always was
    assert we.hash_limit_bytes(we.ContentWork(hash=True)) == 0


def test_a_walk_that_read_no_head_stores_no_folder_narratives_and_says_it_did_not_look(registry, tmp_path):
    root = _tree(tmp_path)
    _, sd, _ = _walk_counting(registry, root)
    assert "folder_narratives" not in sd
    assert sd["walk_extensions"]["narratives"]["heads_read"] is False
    assert narrative_docs.newest_narratives(registry, "walkme") is None          # it did not look: not "found none"
    import time
    time.sleep(1.1)
    _, sd2, _ = _walk_counting(registry, root, we.ContentWork(heads=True))
    assert isinstance(sd2["folder_narratives"], list) and sd2["folder_narratives"]


def test_the_readme_steps_result_outlives_a_walk_that_read_none(registry, tmp_path):
    """W2c D5: the step's row reads the newest walk that LOOKED; a lighter walk after it does not blank the answer."""
    import time

    from resource_explorer.folder_survey_view import folder_survey_view

    root = _tree(tmp_path)
    _walk_counting(registry, root)
    assert folder_survey_view(registry, "walkme")["narrative_heads"] is None
    time.sleep(1.1)
    _, looked, _ = _walk_counting(registry, root, we.ContentWork(heads=True))
    time.sleep(1.1)
    _walk_counting(registry, root)
    heads = folder_survey_view(registry, "walkme")["narrative_heads"]
    assert heads["at"] == looked["walk_extensions"]["run_id"]
    assert heads["files_read"] == 3 and heads["folders"] == 2


def test_the_full_read_finds_its_files_by_name_when_no_walk_read_heads(registry, tmp_path):
    fs, sd, opened = _walk_counting(registry, _tree(tmp_path))
    assert opened == []
    run, entries = narrative_docs.files_to_read(registry, "walkme")
    assert run == sd["walk_extensions"]["run_id"]
    assert sorted(e["file"] for e in entries) == ["LICENSE", "README.md", "data/payroll.txt"]
    price = narrative_docs.price(registry, "walkme")
    assert price["priced"] and price["files"] == 3


def test_an_older_walk_that_read_heads_still_stands_beside_a_newer_one_that_did_not(registry, tmp_path):
    root = _tree(tmp_path)
    _walk_counting(registry, root, we.ContentWork(heads=True))
    older = narrative_docs.newest_narratives(registry, "walkme")
    assert older is not None
    import time
    time.sleep(1.1)                       # the next walk gets a later time stamp
    _walk_counting(registry, root)
    assert narrative_docs.newest_narratives(registry, "walkme") == older


def test_hashes_beside_an_egeria_led_survey_run_and_leave_the_earlier_descriptions_standing(registry, tmp_path, install_steps):
    """TR-153: asked for hashes only, this walk reads no head, so it has no `folder_narratives` to store."""
    import time

    from resource_explorer.workflows.analysis import run_filesystem_analysis

    root = _tree(tmp_path)
    (root / "copy.txt").write_text("top")                     # the same content as top.txt
    fs = _register(registry, root)
    we.run_alongside_egeria(fs, registry, egeria_report_guid="report-1", content_work=we.ContentWork(heads=True))
    described = narrative_docs.newest_narratives(registry, "walkme")
    assert described and described[1]
    time.sleep(1.1)
    out = we.run_alongside_egeria(fs, registry, egeria_report_guid="report-1", content_work=we.ContentWork(hash=True))
    assert "folder_narratives" not in out
    assert out["walk_extensions"]["narratives"]["heads_read"] is False
    assert narrative_docs.newest_narratives(registry, "walkme") == described
    install_steps("fs_duplicates")
    duplicates = run_filesystem_analysis("walkme", "fs_duplicates", registry=registry)
    assert duplicates.status == "ok", duplicates
    from resource_explorer.surveyors.filesystem import walk_derived

    steps = {s["step"]: s for s in walk_derived.derived_view(registry, "walkme")["steps"]}
    found = next(r for r in steps["fs_duplicates"]["results"] if r["measure"] == "fs_duplicates")
    assert found["state"] == "measured" and found["values"]["Redundant Files"] == "1"


# ── the steps' words ──────────────────────────────────────────────────────────────────────────────────────────────────────────
def _row(path, size=10, modified="2026-11-01T00:00:00", state="hashing_off", digest=""):
    return {"file_path": path, "size_bytes": size, "modified_at": modified, "hash_state": state, "content_hash": digest}


def _inputs(runs, files):
    ods = SimpleNamespace(filesystem_walk_runs=lambda slug, limit=None: runs[:limit] if limit else runs,
                          filesystem_walk_files=lambda slug, run_id: files[run_id])
    return SimpleNamespace(slug="demo", ods=ods)


def _change_step(install_steps):
    install_steps("fs_change_rates")
    from fs_change_rates import step
    return step


def test_change_between_two_walks_with_no_hashes_says_it_compared_size_and_time(install_steps):  # noqa: F811
    step = _change_step(install_steps)
    runs = [{"run_id": "2026-11-03T00:00:00", "capped": 0, "bytes": 30}, {"run_id": "2026-11-01T00:00:00", "capped": 0, "bytes": 20}]
    files = {"2026-11-01T00:00:00": [_row("a"), _row("b")],
             "2026-11-03T00:00:00": [_row("a"), _row("b", modified="2026-11-02T00:00:00"), _row("c")]}
    out = step.run(_inputs(runs, files))[0]
    assert out["value"]["Compared By"] == step.BY_METADATA == "compared by size and modified time; content not compared"
    assert out["summary"].endswith(step.BY_METADATA)


def test_change_says_content_was_compared_only_where_both_walks_hashed(install_steps):  # noqa: F811
    step = _change_step(install_steps)
    runs = [{"run_id": "2026-11-03T00:00:00", "capped": 0, "bytes": 30}, {"run_id": "2026-11-01T00:00:00", "capped": 0, "bytes": 20}]
    h = lambda p, d: _row(p, state="hashed", digest=d)           # noqa: E731
    files = {"2026-11-01T00:00:00": [h("a", "1" * 64)], "2026-11-03T00:00:00": [h("a", "2" * 64)]}
    out = step.run(_inputs(runs, files))[0]
    assert out["value"]["Compared By"] == step.BY_CONTENT and out["value"]["Files Modified"] == 1


def test_duplicates_with_no_hashes_say_not_compared_and_never_zero(install_steps):  # noqa: F811
    install_steps("fs_duplicates")
    from fs_duplicates import step
    runs = [{"run_id": "2026-11-03T00:00:00"}]
    out = step.run(_inputs(runs, {"2026-11-03T00:00:00": [_row("a"), _row("b")]}))
    assert [o["summary"] for o in out] == ["not compared: no content hashes yet (Assessment)"] * 2
    assert all(o["state"] == "not_established" for o in out)


def test_duplicates_with_hashes_off_for_another_reason_keep_their_own_words(install_steps):  # noqa: F811
    install_steps("fs_duplicates")
    from fs_duplicates import step
    runs = [{"run_id": "2026-11-03T00:00:00"}]
    out = step.run(_inputs(runs, {"2026-11-03T00:00:00": [_row("a", state="over_limit")]}))
    # W2b G-4: it says how much it compared first, then its own reason, never only "no hashes".
    assert out[0]["summary"] == "not compared: compared 0 of 1 files (0% of bytes) · 1 over the hash limit"


# ── the fingerprint press reads the newest walk that kept hashes ───────────────────────────────────────────────────────────────
class _FakeWalks:
    def __init__(self, runs, files):
        self._runs, self._files = runs, files

    def list_filesystem_walk_runs(self, slug):
        return self._runs

    def list_filesystem_walk_files(self, slug, run_id, **_):
        return self._files[run_id]

    def list_filesystem_surveys(self, slug):
        return []


H = "a" * 64


def _hrow(path, size=5, modified="2026-11-01T00:00:00"):
    return {"file_path": path, "size_bytes": size, "modified_at": modified, "hash_state": "hashed", "content_hash": H}


def test_candidates_read_the_hash_walk_not_the_newest_walk_and_say_which():
    reg = _FakeWalks(
        [{"run_id": "2026-11-05T00:00:00", "hashed": 0}, {"run_id": "2026-11-02T00:00:00", "hashed": 2}],
        {"2026-11-02T00:00:00": [_hrow("a.csv"), _hrow("b.csv")],
         "2026-11-05T00:00:00": [_row("a.csv", size=5), _row("b.csv", size=5)]})
    got = wf.candidates(reg, "demo")
    assert got["run_id"] == "2026-11-02T00:00:00" and got["newest_run_id"] == "2026-11-05T00:00:00"
    assert got["older_than_newest"] is True and [f["path"] for f in got["files"]] == ["a.csv", "b.csv"]
    said = wf.words({"state": got["state"], "run_id": got["run_id"], "newest_run_id": got["newest_run_id"],
                     "older_than_newest": True, "added": 2})
    assert said.startswith("hashes from the file detail of 2026-11-02; the newest file detail (2026-11-05) kept none")


def test_a_file_changed_or_gone_since_the_hash_walk_is_refused_as_stale():
    reg = _FakeWalks(
        [{"run_id": "2026-11-05T00:00:00", "hashed": 0}, {"run_id": "2026-11-02T00:00:00", "hashed": 4}],
        {"2026-11-02T00:00:00": [_hrow("same.csv"), _hrow("grew.csv"), _hrow("touched.csv"), _hrow("gone.csv")],
         "2026-11-05T00:00:00": [_row("same.csv", size=5), _row("grew.csv", size=9),
                                 _row("touched.csv", size=5, modified="2026-11-04T00:00:00")]})
    got = wf.candidates(reg, "demo")
    assert [f["path"] for f in got["files"]] == ["same.csv"]
    assert got["refused"] == {wf.STALE_SINCE: 3}
    assert sorted(got["refused_paths"][wf.STALE_SINCE]) == ["gone.csv", "grew.csv", "touched.csv"]


def test_when_the_newest_walk_kept_hashes_nothing_changes_for_the_press():
    reg = _FakeWalks([{"run_id": "2026-11-02T00:00:00", "hashed": 1}], {"2026-11-02T00:00:00": [_hrow("a.csv")]})
    got = wf.candidates(reg, "demo")
    assert got["older_than_newest"] is False and got["refused"] == {} and [f["path"] for f in got["files"]] == ["a.csv"]
    assert "hashes from the walk" not in wf.words({"state": "read", "added": 1, "older_than_newest": False})


def test_walks_that_kept_no_hash_at_all_say_so_and_offer_no_file():
    reg = _FakeWalks([{"run_id": "2026-11-02T00:00:00", "hashed": 0}], {"2026-11-02T00:00:00": [_row("a.csv")]})
    got = wf.candidates(reg, "demo")
    assert got["state"] == "no_hashes" and got["files"] == []
    assert wf.words({"state": "no_hashes"}) == wf.NO_HASH_WALK and "Assessment" in wf.NO_HASH_WALK
    assert wf.candidates(_FakeWalks([], {}), "demo")["state"] == "no_walk"


# ── the catalog: stages, cost classes, the new entry ─────────────────────────────────────────────────────────────────────────
FS_STAGES = {
    "filesystem_inventory": "scouting", "resource_reachability": "scouting", "narrative_heads": "discovery",
    "survey_price": "discovery", "fs_layout_conformance": "assessment", "fs_layout_suggest": "assessment", "fs_permissions": "assessment",
    "fs_duplicates": "assessment", "fs_activity": "assessment", "file_profiles": "analysis",
    "file_data_class_match": "analysis", "narrative_docs": "analysis", "fs_layout_signals": "analysis",
    "fs_change_rates": "analysis", "semantic_suggestions": "analysis",
}


def _catalog():
    acr.clear_cache()
    return acr._load()


def test_the_file_system_entries_are_staged_as_the_funnel_places_them():
    got = {e.id: e.intent for e in _catalog()["filesystem"]}
    assert got == FS_STAGES


def test_every_entry_in_every_section_has_a_stage():
    for key, entries in _catalog().items():
        assert entries, key
        assert not [e.id for e in entries if not e.intent], f"{key}: entries with no stage"


def test_every_file_system_entry_has_a_valid_cost_class():
    entries = _catalog()["filesystem"]
    assert not [e.id for e in entries if not e.cost_class], "file system entries with no cost class"
    assert not [e.id for e in entries if not stage_reference.valid_cost_class(e.cost_class)]


def test_the_narrative_split_keeps_the_old_id_on_the_full_read():
    by = {e.id: e for e in _catalog()["filesystem"]}
    assert by["narrative_docs"].intent == "analysis" and by["narrative_docs"].cost_class == "3"
    assert by["narrative_heads"].intent == "discovery" and by["narrative_heads"].action == "read"
    assert by["narrative_heads"].declaration is not None and not by["narrative_heads"].declaration_refused


def test_the_cost_class_table_names_only_steps_that_exist(install_steps):
    from trellis_analytics.discovery import discover
    install_steps(*EXAMPLE_STEPS)
    installed = set(discover())
    assert set(survey_step_host.STEP_COST_CLASS) <= installed, set(survey_step_host.STEP_COST_CLASS) - installed
    assert all(stage_reference.valid_cost_class(v) for v in survey_step_host.STEP_COST_CLASS.values())


def test_a_generated_entry_carries_its_cost_class_and_the_generator_agrees_with_the_committed_file(tmp_path):
    script = Path(__file__).resolve().parents[1] / "scripts" / "generate_external_step_entries.py"
    done = subprocess.run([sys.executable, str(script), "--check"], capture_output=True, text=True,
                          env={**os.environ, "PYTHONPATH": pythonpath(tmp_path)})
    assert done.returncode == 0, done.stdout + done.stderr


def test_cost_words_and_validity():
    assert stage_reference.cost_words("3+E") == "content + Egeria" and stage_reference.cost_words("1+2") == "stored + metadata"
    assert stage_reference.cost_words("") == "not declared"
    assert stage_reference.valid_cost_class("2+3") and stage_reference.valid_cost_class("E") and stage_reference.valid_cost_class("0")
    for bad in ("", "3+2", "2 + 3", "4", "E+3", "1+1", "x"):
        assert not stage_reference.valid_cost_class(bad), bad


# ── the stage reference page ────────────────────────────────────────────────────────────────────────────────────────────────
PAGE = Path(__file__).resolve().parents[3] / "docs" / "survey-stages.md"


def test_the_page_is_the_catalog_rendered_and_nothing_else():
    assert PAGE.read_text() == stage_reference.render(_catalog()).rstrip("\n") + "\n"


def test_the_page_opens_with_the_stage_rule_and_has_one_table_per_resource_type():
    text = PAGE.read_text()
    lines = text.splitlines()
    assert lines[2] == ("Each step carries a stage. Each stage has one survey, which runs that stage's steps in order. "
                        "The stage is a suggested order, not a gate: you can run any step, or any survey, at any stage.")
    for heading in ("## Repositories", "## Databases", "## File systems", "## Open data"):
        assert heading in lines
    assert text.count("| Stage | Step | What it reads | Cost | Run time |") == 4


def test_every_file_system_row_is_public_text():
    fs_rows = stage_reference.rows_for(_catalog()["filesystem"])
    assert len(fs_rows) == len(FS_STAGES)
    assert [r["id"] for r in fs_rows if r["reads"] == stage_reference.NOT_DESCRIBED] == []
    assert [r["id"] for r in fs_rows if r["cost"] == stage_reference.NOT_DECLARED] == []
    assert not stage_reference.INTERNAL.search(PAGE.read_text())


def test_a_sentence_with_an_internal_word_is_not_copied():
    assert stage_reference.reads_words("Reads the thing (TR-126) first.") == stage_reference.NOT_DESCRIBED
    assert stage_reference.reads_words("Per D-1 it runs.") == stage_reference.NOT_DESCRIBED
    assert stage_reference.reads_words("Walks the tree. Then more.") == "Walks the tree."
    assert stage_reference.reads_words("") == stage_reference.NOT_DESCRIBED


def test_the_rows_follow_the_funnel_order():
    stages = [r["stage"] for r in stage_reference.rows_for(_catalog()["filesystem"])]
    order = [stage_reference.STAGE_ORDER.index(s) for s in stages]
    assert order == sorted(order)


# ── two docstrings (Addendum 1) ──────────────────────────────────────────────────────────────────────────────────────────────
def test_the_two_docstrings_no_longer_overstate():
    from resource_explorer.surveyors.filesystem import file_class_match
    doc = file_class_match.__doc__
    assert "is never opened here" not in doc and "TR-126" in doc and "EGERIA_READ_FOR_MATCHING_WORDS" in doc
    assert "only when `content_work` asks for hashes" in LocalFileSystemSurveyor.run.__doc__
    assert "default walk" in we.__doc__ and "opens no file" in we.__doc__
