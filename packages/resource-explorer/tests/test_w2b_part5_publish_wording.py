"""W2b part 5: Curate's Publish table and wording (F-4, F-5, F-8, F-10, G-6, K-2, K-3).

The server's half, on a real-shaped file system (walked, with the catalogue's own declared steps):

* F-10 a row with no value has one short line (`absence_short`) and its whole reason once (`absence_words`); the reason a
  row cannot publish does not repeat it (`why_not_short`), and a row that cannot publish writes as "kept in Resource
  Explorer only"; a generic row says Egeria's general measure in words, while the published annotation keeps its words;
  a list (Survey price) stays in Resource Explorer and says so.
* G-6 a profile's derived line does not repeat the conformance mark the chooser draws.
* K-2 a chain that adds the walk names it "Detail every file", the workbench's own press.
"""
from __future__ import annotations

import pytest

from resource_explorer import layout_profile_choice as lpc
from resource_explorer import publish_table as pt
from resource_explorer.registry import ProjectRegistry

UNMEASURED = {"fs_access_activity", "fs_change_rates", "fs_duplicates", "fs_duplicates_elsewhere", "fs_layout_signals",
              "fs_permissions", "world_readable_sensitive"}


@pytest.fixture
def walked(tmp_path, monkeypatch):
    """A walked tree with the file-system library steps installed; fs_activity run, the others not."""
    from resource_explorer.surveyors import survey_step_host
    from resource_explorer.workflows.analysis import run_filesystem_analysis
    from tests.library_step_install import _entries
    from tests.test_files_derived_steps_host import _register, _tree, _walk

    for entry in reversed(_entries(tmp_path, ("fs_activity", "fs_change_rates", "fs_duplicates", "fs_permissions"))):
        monkeypatch.syspath_prepend(entry)
    survey_step_host.refresh("filesystem")
    reg = ProjectRegistry(db_path=str(tmp_path / "fs.db"))
    _walk(reg, _register(reg, _tree(tmp_path)))
    assert run_filesystem_analysis("tree", "fs_activity", registry=reg).status == "ok"
    rows = {r["measure"]: r for r in pt.build_rows(reg, "filesystem", "tree")["rows"]}
    monkeypatch.undo()
    survey_step_host.refresh("filesystem")
    return rows


def test_an_unmeasured_row_has_one_line_and_says_its_reason_once(walked):
    seen = UNMEASURED & set(walked)
    assert seen, "the declared file-system steps are in the catalogue"
    for name in seen:
        r = walked[name]
        if r["value"] is not None:
            continue
        assert r["absence_short"] and len(r["absence_short"]) <= pt.SHORT_ABSENCE_CHARS, (name, r["absence_short"])
        assert not r["publishable"]
        assert r["absence_words"] not in r["why_not_short"], f"{name}: the reason is said once, in the value cell"
        assert r["writes_as"]["shown"] == pt.KEPT_IN_RE_SHOWN
    perms = walked["fs_permissions"]
    assert perms["absence_short"] == perms["absence_words"] == "Not run: File Permissions has not run on this file system yet."
    assert perms["why_not_short"] == "nothing to publish"


def test_a_short_absence_is_its_own_line_and_a_long_one_is_said_by_its_first_words():
    assert pt.short_absence("nothing to read") == "nothing to read"
    assert pt.short_absence("Not probed: " + "x" * 120) == "not probed"
    assert pt.short_absence("y" * 120) == "not measured"
    assert pt.short_absence("a" * 50 + ": " + "b" * 60) == "not measured", "a long first part is not a line"


def test_generic_rows_say_egerias_general_measure_and_the_annotation_keeps_its_words(walked):
    heads = walked["narrative_heads"]
    assert heads["writes_as"]["route"] == "generic" and heads["publishable"]
    assert heads["writes_as"]["shown"] == pt.GENERIC_SHOWN and "no native type declared" not in pt.GENERIC_SHOWN
    assert heads["writes_as"]["words"] == pt.GENERIC_WORDS, "what is already in Egeria keeps its declaredRouteWords"
    ann = pt.annotation_for(heads)
    assert ann.additional_properties["declaredRouteWords"] == pt.GENERIC_WORDS


def test_survey_price_is_a_list_kept_in_resource_explorer_with_no_publish(walked):
    price = walked["survey_price"]
    assert not price["publishable"] and price["writes_as"]["shown"] == pt.KEPT_IN_RE_SHOWN
    assert price["why_not_short"].startswith("a list stays in Resource Explorer")


def test_a_published_or_publishable_row_keeps_its_declared_type_words(walked):
    files = walked["files"]
    assert files["publishable"] and files["writes_as"].get("shown", "") != pt.KEPT_IN_RE_SHOWN
    assert files["writes_as"]["words"] == "ResourceMeasureAnnotation"


def test_a_derived_profile_line_does_not_repeat_the_conformance_mark(monkeypatch):
    monkeypatch.setattr(lpc, "_words_table", lambda: {})
    for p in lpc.available_profiles():
        if p["ok"]:
            assert "checks conformance" not in p["words"] and "recognises only" not in p["words"], p


def test_the_viewer_filter_blanks_every_path_and_names_the_folder_in_words(tmp_path):
    d = tmp_path / "profiles"
    d.mkdir()
    state = lpc.profiles_dir_state(str(d))
    listed = [{"id": "mine", "source": "user", "path": str(d / "mine.yaml"), "reason": f"{d}/mine.yaml: missing fields"}]
    shown_state, shown = lpc.for_viewer(state, listed, admin=False)
    assert shown_state["path"] == "" and str(d) not in shown_state["words"]
    assert lpc.PROFILES_DIR_UNNAMED in shown_state["words"]
    assert shown[0]["path"] == "" and str(d) not in shown[0]["reason"]
    assert lpc.for_viewer(state, listed, admin=True) == (state, listed)
    # Every other field too: a profile that reuses a shipped id is named on the shipped row.
    rows = lpc._mark_shadowed_shipped([{"id": "x", "source": "shipped", "path": "", "reason": ""},
                                       {"id": "x", "source": "user", "path": str(d / "x.yaml"), "reason": ""}])
    assert str(d) in rows[0]["note"]
    _, seen = lpc.for_viewer(state, rows, admin=False)
    assert str(d) not in repr(seen) and lpc.PROFILES_DIR_UNNAMED in seen[0]["note"]


def test_a_chain_names_the_walk_as_the_workbench_does():
    from resource_explorer import step_prerequisites as sp
    from resource_explorer.filesystem_stage_surveys import DETAIL_PRESS
    from resource_explorer.step_prerequisites import step_by_id

    assert sp._step_dict(step_by_id("walk"))["label"] == DETAIL_PRESS == "Detail every file"
    assert sp._step_dict(step_by_id("measure"))["label"].startswith(DETAIL_PRESS)
    assert sp._step_dict(step_by_id("profile"))["label"] == "Profile data files", "a step with no short name keeps its own"


def test_item_9_no_screen_text_offers_the_old_press_names():
    """One name for the press, "Detail every file": none of the three old names is left in the page scripts or the server."""
    from pathlib import Path

    import resource_explorer

    root = Path(resource_explorer.__file__).parent
    files = [p for p in root.rglob("*.py")] + [p for p in (root / "web/static/next").rglob("*.js") if "dist" not in p.parts]
    old = ("walk the folders", "measure beside egeria's survey", "run the folder survey first")
    left = [f"{p.relative_to(root)}: {o}" for p in files for o in old if o in p.read_text(encoding="utf-8").lower()]
    assert not left, left


def test_item_9_where_egeria_leads_scouting_names_egerias_own_survey():
    """Scouting's press submits Egeria's survey where Egeria leads, so it does not carry the name of RE's own pass."""
    from resource_explorer.filesystem_stage_surveys import DETAIL_PRESS, steps_for

    def label(stage, lead, step):
        return next(s.label for s in steps_for(stage, lead) if s.id == step)

    assert label("scouting", "re", "walk").startswith(DETAIL_PRESS)
    assert label("scouting", "", "walk").startswith(DETAIL_PRESS)
    assert label("scouting", "egeria", "walk") == "Run Egeria's folder survey"
    assert label("discovery", "egeria", "measure").startswith(DETAIL_PRESS)


@pytest.mark.parametrize("leads", ["re", "egeria"])
def test_a_chain_step_is_logged_by_what_it_does_whoever_leads(monkeypatch, leads):
    """Scouting's first step submits Egeria's folder survey where Egeria leads: its activity entry is not "Detail every file"."""
    from types import SimpleNamespace

    from resource_explorer import filesystem_chain, filesystem_press
    from resource_explorer import filesystem_stage_surveys as ss

    step = next(s for s in ss._steps()["scouting"] if s.id == "walk")
    label = step.egeria_label if leads == "egeria" else step.label
    seen = []
    monkeypatch.setattr(filesystem_press, "_open_activity",
                        lambda registry, slug, press, by, target: seen.append(filesystem_press.label(target)) or "row")
    monkeypatch.setattr(filesystem_press, "run",
                        lambda target, row: seen.append(filesystem_press.label(target)) or SimpleNamespace(state="succeeded"))
    assert filesystem_chain._run_press(None, {"slug": "s"}, {"press": "survey", "label": label}, None, "me") == ""
    assert seen == [ss.EGERIA_SURVEY_PRESS if leads == "egeria" else ss.DETAIL_PRESS] * 2
