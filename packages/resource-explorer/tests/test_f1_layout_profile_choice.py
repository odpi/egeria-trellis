"""F1 step 2, stage A: the owner's choice of layout profiles (the list, the two routes, the signed record), the catalog
hold that keeps the step off every page until stage B, and the step run end to end through Resource Explorer's own host.

Nothing contacts Egeria (a tripwire on every Egeria client factory), and the registry is a temp SQLite file throughout.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from resource_explorer import layout_profile_choice as lpc
from resource_explorer.registry import FileSystemEntity, ProjectRegistry

SLUG = "lab"
STEP = "fs_layout_conformance"
#: The profiles known when this was written. The list is trellis-layout's, so a profile it adds later is offered with no
#: change here: these tests compare with what is shipped, and only pin that these are among them.
KNOWN = {"bids-dataset", "cae-sweep", "code-repo", "code-repo-conventions", "docs-site", "egeria-workspace",
         "fea-sweep", "generic-relevance", "lakehouse-partitions", "workspace-repo", "workspace-runtime-data",
         "worktree-copies"}


def _shipped() -> set:
    from trellis_layout.recognizer.layout_profile import SHIPPED_DIR

    return {p.stem for p in Path(SHIPPED_DIR).glob("*.yaml")}


ALL_ELEVEN = _shipped()
#: trellis's own profiles (trellis-layout's TRELLIS_PROFILES_DIR), listed after pyegeria's shipped ones.
TRELLIS = {"trellis-workspace", "trellis-worktree-copies"}
LISTED = ALL_ELEVEN | TRELLIS
#: Known to declare conformance rules / known to only recognise (a later profile may be either).
CONFORMANCE = {"bids-dataset", "cae-sweep", "fea-sweep", "lakehouse-partitions"}
RECOGNISE_ONLY = KNOWN - CONFORMANCE


@pytest.fixture
def registry(tmp_path):
    r = ProjectRegistry(db_path=str(tmp_path / "f1.db"))
    r.register_filesystem(FileSystemEntity(slug=SLUG, display_name="Lab", local_mount_point=str(tmp_path / "mnt")))
    return r


@pytest.fixture
def api(registry, monkeypatch):
    from fastapi.testclient import TestClient

    from resource_explorer.auth import create_access_token
    from resource_explorer.web.app import app
    from tests.zone_fakes import open_access

    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **k: setattr(self, "__dict__", registry.__dict__) or None)
    open_access(monkeypatch, caller_if_none="f1-tester")
    headers = {"Authorization": "Bearer " + create_access_token(user_id="f1-tester", egeria_token="tok")}
    return TestClient(app), headers


def _no_egeria(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("an Egeria client was built")

    import pyegeria

    monkeypatch.setattr("resource_explorer.egeria_clients.egeria_client", boom)
    monkeypatch.setattr(pyegeria, "MetadataExpert", boom, raising=False)


def _events(registry):
    return [e for e in registry.list_resource_scope_events("filesystem", SLUG) if e["kind"] == lpc.KIND]


# ── the list comes from trellis-layout ────────────────────────────────────────────────────────────────────────

def test_the_list_is_every_shipped_profile_with_its_facts():
    ids = {p["id"] for p in lpc.available_profiles()}
    from trellis_layout.recognizer.layout_profile import SHIPPED_DIR

    assert ids - TRELLIS == {p.stem for p in Path(SHIPPED_DIR).glob("*.yaml")} == ALL_ELEVEN and KNOWN <= ids and TRELLIS <= ids
    by = {p["id"]: p for p in lpc.available_profiles()}
    declared = {i for i, p in by.items() if p["declares_conformance"]}
    assert CONFORMANCE <= declared and not (RECOGNISE_ONLY & declared)
    for p in by.values():
        assert set(p) == {"id", "source", "path", "ok", "reason", "version", "status", "applies_to", "declares_conformance", "words",
                          "shadowed_by", "note"}
        assert p["shadowed_by"] == [] and p["note"] == "", "nothing reuses a shipped id here"
        assert p["version"] and p["words"].strip(), "never blank"
        assert p["source"] == ("trellis" if p["id"] in TRELLIS else "shipped") and p["ok"] is True and p["reason"] == "" and p["path"] == ""


def test_a_profile_with_no_line_gets_a_derived_line_never_blank(monkeypatch):
    monkeypatch.setattr(lpc, "_words_table", lambda: {})
    by = {p["id"]: p for p in lpc.available_profiles()}
    # W2b part 5 (G-6): the line does not repeat the mark the chooser draws from declares_conformance.
    # With no line in the words file, a profile's own description is its line, else one derived from what it applies to.
    from pyegeria.layout import load_profile

    for pid, applies in (("bids-dataset", "any"), ("code-repo", "code-repo")):
        own = load_profile(pid).description
        assert by[pid]["words"] == (own or f"applies to {applies}")
    assert by["bids-dataset"]["declares_conformance"] is True and by["code-repo"]["declares_conformance"] is False


def test_every_known_profile_has_its_own_line_in_the_words_file():
    words = lpc._words_table()
    assert KNOWN <= set(words) and set(words) <= LISTED, "every known profile has a line; no line is for a profile that is gone"


# ── the routes ────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.usefixtures("signed_in_caller")
def test_get_and_put_round_trip_and_make_no_egeria_call(api, registry, monkeypatch):
    client, headers = api
    _no_egeria(monkeypatch)
    r = client.get(f"/api/filesystems/{SLUG}/layout-profiles")
    assert r.status_code == 200 and r.json()["chosen"] == [] and len(r.json()["available"]) == len(LISTED)
    r = client.put(f"/api/filesystems/{SLUG}/layout-profiles", headers=headers,
                   json={"profile_ids": ["code-repo", "bids-dataset"]})
    assert r.status_code == 200 and r.json()["chosen"] == ["bids-dataset", "code-repo"]
    assert client.get(f"/api/filesystems/{SLUG}/layout-profiles").json()["chosen"] == ["bids-dataset", "code-repo"]
    assert all(e["author"] == "f1-tester" for e in _events(registry))


@pytest.mark.usefixtures("signed_in_caller")
def test_an_unchanged_save_appends_nothing_and_a_change_appends_only_the_difference(api, registry):
    client, headers = api
    put = lambda ids: client.put(f"/api/filesystems/{SLUG}/layout-profiles", headers=headers, json={"profile_ids": ids})  # noqa: E731
    put(["bids-dataset", "code-repo"])
    n = len(_events(registry))
    assert put(["code-repo", "bids-dataset"]).json()["added"] == [] and len(_events(registry)) == n
    out = put(["code-repo", "fea-sweep"]).json()
    assert out["added"] == ["fea-sweep"] and out["removed"] == ["bids-dataset"] and len(_events(registry)) == n + 2
    assert client.get(f"/api/filesystems/{SLUG}/layout-profiles").json()["chosen"] == ["code-repo", "fea-sweep"]
    assert put([]).json()["chosen"] == [] and client.get(f"/api/filesystems/{SLUG}/layout-profiles").json()["chosen"] == []


@pytest.mark.usefixtures("signed_in_caller")
def test_duplicates_are_folded(api):
    client, headers = api
    r = client.put(f"/api/filesystems/{SLUG}/layout-profiles", headers=headers,
                   json={"profile_ids": ["code-repo", "code-repo"]})
    assert r.json()["chosen"] == ["code-repo"]


@pytest.mark.usefixtures("signed_in_caller")
@pytest.mark.parametrize("bad", [["nope"], ["code-repo", "nope", "worse"], ["code-repo,docs-site"], [""]])
def test_an_unknown_or_composed_id_is_a_400_that_lists_every_id_and_stores_nothing(api, registry, bad):
    client, headers = api
    client.put(f"/api/filesystems/{SLUG}/layout-profiles", headers=headers, json={"profile_ids": ["bids-dataset"]})
    before = _events(registry)
    r = client.put(f"/api/filesystems/{SLUG}/layout-profiles", headers=headers, json={"profile_ids": bad})
    d = r.json()["detail"]
    assert r.status_code == 400 and d["error"] == "unknown_profile_ids"
    assert set(d["unknown"]) == {i.strip() for i in bad} - {"code-repo"} and set(d["available"]) == LISTED
    assert _events(registry) == before, "a refused save changes nothing, not even the valid ids in it"


@pytest.mark.usefixtures("signed_in_caller")
def test_more_than_five_profiles_and_a_non_list_are_422(api, registry):
    client, headers = api
    six = sorted(ALL_ELEVEN)[:6]
    assert client.put(f"/api/filesystems/{SLUG}/layout-profiles", headers=headers, json={"profile_ids": six}).status_code == 422
    assert client.put(f"/api/filesystems/{SLUG}/layout-profiles", headers=headers, json={"profile_ids": "code-repo"}).status_code == 422
    assert client.put(f"/api/filesystems/{SLUG}/layout-profiles", headers=headers, json={"profile_ids": [1, 2]}).status_code == 422
    assert _events(registry) == []


@pytest.mark.usefixtures("signed_in_caller")
def test_an_unknown_file_system_is_404(api):
    client, headers = api
    assert client.get("/api/filesystems/nope/layout-profiles").status_code == 404
    assert client.put("/api/filesystems/nope/layout-profiles", headers=headers, json={"profile_ids": []}).status_code == 404


def test_signed_out_is_401_before_anything_else_even_with_bad_ids(api, registry, monkeypatch):
    client, _ = api
    _no_egeria(monkeypatch)
    for ids in (["code-repo"], ["nope"]):
        r = client.put(f"/api/filesystems/{SLUG}/layout-profiles", json={"profile_ids": ids})
        assert r.status_code == 401 and "Sign in to" in r.json()["detail"], "401, not the 400 the bad id would earn"
    assert _events(registry) == []


@pytest.mark.usefixtures("signed_in_caller")
def test_without_the_write_permission_is_403_before_the_ids_are_looked_at(api, registry, monkeypatch):
    from resource_explorer.workflows.curate import AccessDecision

    client, headers = api
    asked = []

    def deny(registry_, entity_type, slug, write, **k):
        asked.append((entity_type, slug, write))
        return AccessDecision(False, f"not authorized to {write} on this file system", "f1-tester")

    monkeypatch.setattr("resource_explorer.workflows.curate.resource_access", deny)
    for ids in (["code-repo"], ["nope"]):
        r = client.put(f"/api/filesystems/{SLUG}/layout-profiles", headers=headers, json={"profile_ids": ids})
        assert r.status_code == 403 and "not authorized" in r.json()["detail"], "403, not the 400 the bad id would earn"
    assert asked == [("filesystem", SLUG, "decision")] * 2 and _events(registry) == []


def test_the_ids_are_validated_against_the_list_at_save_time(registry, monkeypatch):
    lpc.save(registry, SLUG, ["code-repo"], author="d")
    monkeypatch.setattr(lpc, "available_profiles", lambda: [{"id": "bids-dataset", "ok": True}])     # code-repo is no longer shipped
    with pytest.raises(lpc.ChoiceRefused) as e:
        lpc.save(registry, SLUG, ["code-repo"], author="d")
    assert e.value.kind == "unknown_profile_ids" and e.value.unknown == ["code-repo"]


def test_the_choice_is_never_scope(registry):
    lpc.save(registry, SLUG, ["code-repo"], author="d")
    assert registry.current_resource_scope("filesystem", SLUG) == {}, "a layout choice never counts as scope"


# ── the guards of the brief ───────────────────────────────────────────────────────────────────────────────────

def test_a_lab_file_system_is_unaffected_nothing_here_publishes(registry, monkeypatch):
    registry.update_filesystem_details(SLUG, by="d", lab_no_egeria=True)
    assert registry.get_filesystem(SLUG).lab_no_egeria is True
    _no_egeria(monkeypatch)
    out = lpc.save(registry, SLUG, ["bids-dataset"], author="d")
    assert out["chosen"] == ["bids-dataset"] and lpc.chosen(registry, SLUG) == ["bids-dataset"]


def test_the_step_read_allow_list_is_exactly_what_it_was():
    """Stage A added no read to what a step may ask for (the library declares that list; RE serves exactly it). RE layout L1
    adds exactly one: `layout_profile_dirs`, answered from config.py, not the registry. D2/D7 adds `filesystem_mount`: what
    kind of mount a walk read, names only (library 0.8.0). Open data Part 3 adds `open_data_facts`: one dataset's stored
    record, newest profile (scope facts, never rows) and open data results, with no portal call (library 0.9.0)."""
    from resource_explorer.surveyors.survey_step_host import STEP_ODS_METHODS

    assert STEP_ODS_METHODS == ("row_count_snapshots", "commit_proofs", "catalogue_scope_events", "resource_scope_events",
                                "outbox_status_counts", "table_activity_snapshots", "table_keys", "filesystem_walk_runs", "filesystem_walk_files",
                                "filesystem_hash_matches", "filesystem_own_reads", "filesystem_walk_not_walked",
                                "filesystem_delta_logs", "schema_inventory", "layout_profile_dirs", "filesystem_mount",
                                "open_data_facts")


# ── stage B: listed on its page, kept out of every publishing surface ─────────────────────────────────────────

def test_the_step_is_listed_on_its_page_and_left_out_of_the_publishing_surfaces():
    """Stage B un-holds the listings; `publishable` (keyed on NEVER_PUBLISHED) keeps the declared context and the walk's
    derived results from sending a result that names files. The publish table has a row for it since 2026-12-23, for the
    curator's choice of the separate record `layout_result_record` builds: the step's own annotation is still never sent."""
    from resource_explorer import declared_context, publish_table
    from resource_explorer.surveyors import analysis_catalog_reader as acr
    from resource_explorer.surveyors.filesystem import walk_derived

    assert not acr.is_held(STEP) and STEP not in acr.HELD_UNTIL_STAGE_B
    assert any(e.id == STEP for e in acr._load()["filesystem"]), "the entry stays: attach and the run route need it"
    assert STEP in {a["id"] for a in acr.get_analyses("filesystem", include_egeria_live=False)}
    assert STEP in {e.id for e in walk_derived._catalogued_steps()}
    assert STEP in walk_derived.NEVER_PUBLISHED
    assert [e.id for e in publish_table._entries("filesystem")].count(STEP) == 1
    assert STEP not in {e.id for e in publish_table._entries("database")}
    assert STEP not in declared_context.library_steps("filesystem")
    # a step that is not in NEVER_PUBLISHED stays on every surface
    assert "fs_activity" not in walk_derived.NEVER_PUBLISHED
    assert "fs_activity" in {e.id for e in publish_table._entries("filesystem")}
    assert "fs_activity" in declared_context.library_steps("filesystem")


def test_publishable_filters_entries_and_their_dicts_by_the_never_published_table():
    from resource_explorer.surveyors import analysis_catalog_reader as acr

    entries = acr._load()["filesystem"]
    assert STEP in {e.id for e in entries}
    assert STEP not in {e.id for e in acr.publishable(entries)}
    dicts = [{"id": STEP, "provided_by": {"step": STEP}}, {"id": "fs_activity", "provided_by": {"step": "fs_activity"}},
             {"id": "renamed", "provided_by": {"step": STEP}}]
    assert [d["id"] for d in acr.publishable(dicts)] == ["fs_activity"]


def test_the_run_route_still_resolves_the_held_step():
    from resource_explorer.surveyors import survey_step_host
    from resource_explorer.workflows.analysis import filesystem_library_step_key

    survey_step_host.refresh("filesystem")
    assert filesystem_library_step_key(STEP) == STEP


def test_the_derived_view_of_a_file_system_lists_the_step(registry):
    from resource_explorer.surveyors.filesystem import walk_derived

    assert STEP in {s["step"] for s in walk_derived.derived_view(registry, SLUG)["steps"]}


# ── end to end through RE's own host: stored, stamped, never published ────────────────────────────────────────

def _walk(registry, paths, run="2026-12-01T10:00:00"):
    rows = [{"file_path": p, "folder_path": p.rpartition("/")[0], "folder_depth": p.count("/"), "size_bytes": 5,
             "modified_at": "2026-11-01T00:00:00", "accessed_at": "", "owner_name": "o", "group_name": "g",
             "mode_octal": "0644", "world_readable": 1, "content_hash": "", "hash_state": ""} for p in paths]
    registry.add_filesystem_walk_files(SLUG, run, rows)
    return run


def _bids_paths(extra=()):
    return (["dataset_description.json", "README", "participants.tsv"]
            + [f"sub-0{s}/anat/sub-0{s}_T1w.nii.gz" for s in (1, 2, 3)] + list(extra))


def _stored(registry):
    run, rows = registry.query_step_annotations("filesystem", SLUG, STEP)
    return run, rows


@pytest.fixture
def attached(tmp_path, monkeypatch):
    """The step installed the way pip would (dist-info + source on the path) and attached; put back afterwards."""
    from tests.library_step_install import _entries

    from resource_explorer.surveyors import survey_step_host

    for entry in reversed(_entries(tmp_path, (STEP,))):
        monkeypatch.syspath_prepend(entry)
    survey_step_host.refresh("filesystem")
    yield
    monkeypatch.undo()
    survey_step_host.refresh("filesystem")


def test_run_through_the_host_stores_the_result_with_the_reach_and_withholds_secret_names(registry, attached, monkeypatch, tmp_path):
    from resource_explorer.workflows.analysis import run_filesystem_analysis

    monkeypatch.setenv("RE_LAYOUT_WORK_DIR", str(tmp_path))
    registry.update_filesystem_details(SLUG, by="d", reach_mode="copy", copied_at="2026-11-20", reach_host="nas01",
                                       copy_source="rsync://backup-host/data")
    _walk(registry, _bids_paths(extra=[".env", "stray.txt"]))
    lpc.save(registry, SLUG, ["bids-dataset"], author="d")
    _no_egeria(monkeypatch)
    out = run_filesystem_analysis(SLUG, STEP, registry=registry)
    assert out.status == "ok", out
    _, rows = _stored(registry)
    (row,) = rows
    assert row["result_state"] == "measured"
    props = row["detail"]["resourceProperties"]
    assert props["Reach Mode"] == "copy" and "a copy, not the original" in props["Reach Words"]
    flat = json.dumps(row["detail"])
    assert "nas01" not in flat and "backup-host" not in flat, "no host or copy source is stored"
    examples = [e for b in json.loads(props["Profiles"]) for r in b["rules"] for e in r["examples"]]
    assert ".env" not in examples and any("secret-looking" in e for e in examples) and "stray.txt" in examples
    assert list(tmp_path.glob("re-layout-conformance-*")) == [], "the work folder is gone"


def test_run_through_the_host_with_no_profile_chosen_stores_not_measured(registry, attached, monkeypatch, tmp_path):
    from resource_explorer.workflows.analysis import run_filesystem_analysis

    monkeypatch.setenv("RE_LAYOUT_WORK_DIR", str(tmp_path))
    _walk(registry, _bids_paths())
    assert run_filesystem_analysis(SLUG, STEP, registry=registry).status == "ok"
    _, (row,) = _stored(registry)
    assert row["result_state"] == "not_established" and row["summary"] == "not measured · no profile chosen"


def test_the_stored_result_is_never_put_into_the_survey_report(registry, attached, monkeypatch, tmp_path):
    from resource_explorer.surveyors.filesystem import walk_derived
    from resource_explorer.workflows.analysis import run_filesystem_analysis

    monkeypatch.setenv("RE_LAYOUT_WORK_DIR", str(tmp_path))
    run = _walk(registry, _bids_paths(extra=["stray.txt"]))
    lpc.save(registry, SLUG, ["bids-dataset"], author="d")
    run_filesystem_analysis(SLUG, STEP, registry=registry)
    rep = walk_derived.report_annotations(registry, SLUG, run)
    assert all(s["step"] != STEP for s in rep["sent"]), "none of it is sent"
    (held,) = [n for n in rep["not_sent"] if n["step"] == STEP]
    assert "left out of the survey report" in held["why"]
    assert "stray.txt" not in json.dumps(rep["annotations"])


# ── nothing registers the step in Egeria (the generator's `candidate: true` is read by nothing) ───────────────

def test_the_engine_host_refuses_to_offer_the_step_to_egeria(attached):
    """The one registration path for a library step is the engine host's declaration (`engine_host.library_steps`). It
    admits only a step whose annotation types it can publish; this step's type is not one, so it is refused, like
    fs_layout_signals, and appears in no declaration document."""
    from resource_explorer.surveyors import survey_step_host

    assert STEP not in survey_step_host.library_steps("filesystem")
    assert STEP in survey_step_host.library_step_refusals("filesystem")
    docs = Path(__file__).resolve().parents[1] / "docs" / "dr-egeria" / "engine-host"
    for f in docs.rglob("*"):
        if f.is_file():
            assert STEP not in f.read_text(encoding="utf-8"), f"{f.name} declares the step to Egeria"


def test_the_never_published_list_names_the_step_so_a_changed_annotation_type_cannot_publish_it():
    from resource_explorer.surveyors.filesystem import walk_derived

    assert STEP in walk_derived.NEVER_PUBLISHED


def test_no_production_code_reads_the_catalogs_candidate_flag():
    """`egeria_registration.candidate` is written by the catalog generator for every step and read by nothing: the only
    reader of `egeria_registration` is the scheduler, and it reads `native_process_ref`."""
    import re

    root = Path(__file__).resolve().parents[1] / "resource_explorer"
    pat = re.compile(r"""(\[\s*['"]candidate['"]\s*\]|get\(\s*['"]candidate['"])""")
    readers = [str(p.relative_to(root)) for p in root.rglob("*.py")
               if "egeria_registration" in (t := p.read_text(encoding="utf-8")) and pat.search(t)]
    assert readers == [], readers


# ── RE layout L1: the install's own profiles, from ONE folder (layout.profiles_dir) ───────────────────────────────

MINE = """schema_version: 1
profile_id: my-bids
version: 0.1.0
status: proposed
applies_to: any
extends: [bids-dataset]
roles: [component]
relevance: {primary: [component], supporting: [], hidden: []}
rules: []
"""


@pytest.fixture
def own_dir(tmp_path, monkeypatch):
    """A folder of the owner's own profiles, set as layout.profiles_dir."""
    d = tmp_path / "my-profiles"
    d.mkdir()
    monkeypatch.setattr(lpc, "profiles_dir_setting", lambda: str(d))
    return d


def _own(d, name, text):
    (d / f"{name}.yaml").write_text(text, encoding="utf-8")


def test_the_setting_is_read_from_the_environment_with_the_home_folder_expanded(monkeypatch):
    from resource_explorer.config import LayoutSettings

    monkeypatch.setenv("LAYOUT_PROFILES_DIR", "~/layout-profiles")
    assert LayoutSettings().profiles_dir == str(Path.home() / "layout-profiles")
    monkeypatch.setenv("LAYOUT_PROFILES_DIR", "")
    assert LayoutSettings().profiles_dir == ""


def test_an_unset_folder_says_so_in_words_and_lists_the_shipped_profiles(monkeypatch):
    monkeypatch.setattr(lpc, "profiles_dir_setting", lambda: "")
    state = lpc.profiles_dir_state()
    assert state["state"] == "not_set" and "no user profiles directory set" in state["words"]
    assert {p["id"] for p in lpc.available_profiles()} == LISTED


def test_a_missing_folder_says_so_in_words_and_lists_the_shipped_profiles(tmp_path, monkeypatch):
    gone = tmp_path / "nowhere"
    monkeypatch.setattr(lpc, "profiles_dir_setting", lambda: str(gone))
    state = lpc.profiles_dir_state()
    assert state["state"] == "missing" and str(gone) in state["words"] and "does not exist" in state["words"]
    assert {p["id"] for p in lpc.available_profiles()} == LISTED
    (tmp_path / "a-file").write_text("x")
    assert lpc.profiles_dir_state(str(tmp_path / "a-file"))["state"] == "not_a_folder"


@pytest.fixture
def as_admin(monkeypatch):
    """The caller is an admin (`admin_auth.is_admin_request`, which the route asks)."""
    monkeypatch.setattr("resource_explorer.web.admin_auth.is_admin_request", lambda request, cfg: True)


@pytest.mark.usefixtures("as_admin")
def test_the_get_route_says_the_folder_state_with_its_path_to_an_admin(api, own_dir):
    client, _ = api
    body = client.get(f"/api/filesystems/{SLUG}/layout-profiles").json()
    assert body["profiles_dir"]["state"] == "ok" and str(own_dir) in body["profiles_dir"]["words"]
    assert body["profiles_dir"]["path"] == str(own_dir)


def test_the_get_route_never_names_the_host_path_to_anyone_else(api, own_dir):
    """W2b part 5 (G-6): a person who is not an admin reads the folder's state in words, never its host path."""
    _own(own_dir, "my-bids", MINE)
    _own(own_dir, "half", "profile_id: half\nversion: 0.1.0\n")
    client, _ = api
    raw = client.get(f"/api/filesystems/{SLUG}/layout-profiles").text
    body = json.loads(raw)
    assert body["profiles_dir"]["state"] == "ok" and body["profiles_dir"]["path"] == ""
    assert lpc.PROFILES_DIR_UNNAMED in body["profiles_dir"]["words"]
    mine = {p["id"]: p for p in body["available"] if p["source"] == "user"}
    assert set(mine) == {"my-bids", "half"} and all(p["path"] == "" for p in mine.values())
    assert str(own_dir) not in raw and str(own_dir.resolve()) not in raw


@pytest.mark.usefixtures("as_admin")
def test_a_profile_of_ones_own_is_listed_as_yours_and_can_be_chosen(api, registry, own_dir):
    _own(own_dir, "my-bids", MINE)
    client, headers = api
    body = client.get(f"/api/filesystems/{SLUG}/layout-profiles").json()
    (mine,) = [p for p in body["available"] if p["id"] == "my-bids"]
    assert mine["source"] == "user" and mine["ok"] and mine["path"] == str(own_dir / "my-bids.yaml") and mine["declares_conformance"]
    r = client.put(f"/api/filesystems/{SLUG}/layout-profiles", json={"profile_ids": ["my-bids"]}, headers=headers)
    assert r.status_code == 200, r.text
    assert lpc.chosen(registry, SLUG) == ["my-bids"]


def test_a_broken_profile_is_listed_with_its_reason_and_cannot_be_chosen(api, registry, own_dir):
    _own(own_dir, "half", "profile_id: half\nversion: 0.1.0\n")
    client, headers = api
    (half,) = [p for p in client.get(f"/api/filesystems/{SLUG}/layout-profiles").json()["available"] if p["id"] == "half"]
    assert half["source"] == "user" and half["ok"] is False and "missing" in half["reason"]
    r = client.put(f"/api/filesystems/{SLUG}/layout-profiles", json={"profile_ids": ["half"]}, headers=headers)
    assert r.status_code == 400
    detail = r.json()["detail"]
    assert detail["error"] == "unavailable_profile_ids" and detail["unknown"] == ["half"] and "missing" in detail["reasons"]["half"]
    assert "half" not in detail["available"] and any(u["id"] == "half" for u in detail["unavailable"])
    assert _events(registry) == [], "nothing is stored"
    assert str(own_dir) not in r.text and str(own_dir.resolve()) not in r.text and "half.yaml" in detail["reasons"]["half"]


def test_a_path_in_a_refusal_keeps_only_the_files_own_name(monkeypatch):
    folders = {"/Users/me/Library/Application Support/re/profiles": lpc.PROFILES_DIR_UNNAMED,
               "/Users/me/My Profiles": "trellis's profiles", "/opt/py/layout/profiles": "pyegeria's shipped profiles"}
    monkeypatch.setattr(lpc, "known_folders", lambda state=None: folders)
    assert lpc.without_folders("/Users/me/Library/Application Support/re/profiles/half.yaml: missing key") == \
        "half.yaml: missing key"
    assert lpc.without_folders("'a': /Users/me/My Profiles/a.yaml and /opt/py/layout/profiles/b.yaml") == \
        "'a': a.yaml and b.yaml"
    assert lpc.without_folders("no path here") == "no path here"


def test_a_viewer_never_reads_a_shipped_or_trellis_folder_either(monkeypatch):
    folders = {"/opt/py/layout/profiles": "pyegeria's shipped profiles", "/w/trellis layout/profiles": "trellis's profiles"}
    monkeypatch.setattr(lpc, "known_folders", lambda state=None: folders)
    rows = [{"id": "x", "path": "/opt/py/layout/profiles/x.yaml", "reason": "/w/trellis layout/profiles/x.yaml: bad",
             "note": "", "shadowed_by": []}]
    _, shown = lpc.for_viewer({"path": "", "words": ""}, rows, admin=False)
    assert shown[0]["path"] == "" and shown[0]["reason"] == "trellis's profiles/x.yaml: bad"


def test_the_known_folders_are_the_shipped_trellis_and_install_ones(tmp_path):
    from pyegeria.layout import SHIPPED_DIR

    got = lpc.known_folders({"path": str(tmp_path / "mine")})
    assert got[str(SHIPPED_DIR).rstrip("/")] == "pyegeria's shipped profiles"
    assert got[str(lpc.trellis_profiles_dir()).rstrip("/")] == "trellis's profiles"
    assert got[str(tmp_path / "mine")] == lpc.PROFILES_DIR_UNNAMED


def test_a_shipped_profile_that_fails_is_listed_with_its_reason_not_hidden(monkeypatch):
    from trellis_layout.recognizer import layout_profile as lp

    real = lp.load_profile

    def failing(name, *a, **k):
        if name == "docs-site":
            raise lp.ProfileError("docs-site: made to fail for this test")
        return real(name, *a, **k)

    monkeypatch.setattr(lp, "load_profile", failing)
    monkeypatch.setattr(lpc, "profiles_dir_setting", lambda: "")
    (docs,) = [p for p in lpc.available_profiles() if p["id"] == "docs-site"]
    assert docs["ok"] is False and docs["source"] == "shipped" and "made to fail" in docs["reason"]
    with pytest.raises(lpc.ChoiceRefused) as refused:
        lpc.check(["docs-site"])
    assert refused.value.kind == "unavailable_profile_ids"


def test_a_profile_of_ones_own_with_a_shipped_id_is_refused_naming_both_files(own_dir):
    from trellis_layout.recognizer.layout_profile import SHIPPED_DIR

    _own(own_dir, "worktree-copies", (Path(SHIPPED_DIR) / "worktree-copies.yaml").read_text(encoding="utf-8"))
    rows = [p for p in lpc.available_profiles() if p["id"] == "worktree-copies"]
    shipped = [p for p in rows if p["source"] == "shipped"]
    mine = [p for p in rows if p["source"] == "user"]
    assert len(shipped) == 1 and shipped[0]["ok"]
    assert len(mine) == 1 and not mine[0]["ok"]
    assert str(Path(SHIPPED_DIR) / "worktree-copies.yaml") in mine[0]["reason"] and str(own_dir / "worktree-copies.yaml") in mine[0]["reason"]


def test_a_profile_of_ones_own_runs_through_the_host_and_the_run_records_its_configuration(registry, attached, own_dir, monkeypatch, tmp_path):
    from resource_explorer.workflows.analysis import run_filesystem_analysis

    _own(own_dir, "my-bids", MINE)
    monkeypatch.setenv("RE_LAYOUT_WORK_DIR", str(tmp_path))
    _walk(registry, _bids_paths(extra=["stray.txt"]))
    lpc.save(registry, SLUG, ["my-bids", "bids-dataset"], author="d")
    _no_egeria(monkeypatch)
    out = run_filesystem_analysis(SLUG, STEP, registry=registry)
    assert out.status == "ok", out
    _, (row,) = _stored(registry)
    assert row["result_state"] == "measured"
    blocks = {b["profile_id"]: b for b in json.loads(row["detail"]["resourceProperties"]["Profiles"])}
    mine, shipped = blocks["my-bids"], blocks["bids-dataset"]
    assert mine["state"] == "checked" and mine["default_configuration"] is False and mine["overlays"] == ["my-bids"]
    assert shipped["default_configuration"] is True and shipped["overlays"] == []
    assert len(mine["config_sha256"]) == 64 and mine["config_sha256"] != shipped["config_sha256"]
    assert "non-default configuration: my-bids" in row["summary"]


# ── a layout with rules that can't be checked: listed with the reason and the fix, never chosen ────────────────────────

_CLAIM = {"basis": "convention", "confidence": "high", "evidence": "synthetic"}


def _site_layouts(own_dir, pattern_id: str) -> None:
    """A base that places `site_{n}`, and an extension with one rule about the pattern `pattern_id`, which it also defines."""
    import yaml

    head = {"schema_version": 1, "version": "0.1.0", "status": "proposed", "applies_to": "any", "roles": ["component"],
            "relevance": {"primary": ["component"], "supporting": [], "hidden": []}, "rules": []}
    site = {"id": "PG-site", "pattern": "site_{n}", "tokens": {"n": {"regex": "[0-9]+"}}, **_CLAIM}
    base = {**head, "profile_id": "my-base", "path_grammar": [site], "allowed_only": [
        {"id": "AO-top", "under": ".", "dirs": ["PG-site"], **_CLAIM}, {"id": "AO-site", "under": ["PG-site"], "files": ["*.csv"], **_CLAIM}]}
    ext = {**head, "profile_id": "my-ext", "extends": ["my-base"], "path_grammar": [{**site, "id": "PG-again"}],
           "required": [{"id": "RQ-notes", "of": pattern_id, "path": "notes.csv", **_CLAIM}]}
    for doc in (base, ext):
        _own(own_dir, doc["profile_id"], yaml.safe_dump(doc))


has_uncheckable_rules = pytest.mark.skipif(
    not hasattr(__import__("pyegeria.layout.grammar", fromlist=["x"]), "uncheckable_rules"), reason="this pyegeria does not list them")


@has_uncheckable_rules
@pytest.mark.usefixtures("signed_in_caller")
def test_a_layout_with_a_rule_that_cannot_be_checked_is_listed_with_the_fix_and_refused(api, registry, own_dir):
    client, headers = api
    _site_layouts(own_dir, "PG-again")
    by = {p["id"]: p for p in lpc.available_profiles()}
    assert by["my-base"]["ok"] and not by["my-ext"]["ok"]
    for part in ("RQ-notes needs the pattern PG-again (site_{n})", "use that layout's own pattern id", "in the `dirs` of the folder directly above"):
        assert part in by["my-ext"]["reason"]
    r = client.put(f"/api/filesystems/{SLUG}/layout-profiles", json={"profile_ids": ["my-ext"]}, headers=headers)
    assert r.status_code == 400 and r.json()["detail"]["reasons"]["my-ext"] == by["my-ext"]["reason"]
    assert _events(registry) == [], "nothing is stored"
    _site_layouts(own_dir, "PG-site")                       # the fix the reason names
    assert lpc.check(["my-ext"]) == ["my-ext"]


@has_uncheckable_rules
def test_a_layout_chosen_earlier_still_runs_and_its_result_names_the_rules_not_checked(registry, attached, own_dir, monkeypatch, tmp_path):
    from resource_explorer.workflows.analysis import run_filesystem_analysis

    _site_layouts(own_dir, "PG-site")
    monkeypatch.setenv("RE_LAYOUT_WORK_DIR", str(tmp_path))
    _walk(registry, ["site_1/a.csv"])
    lpc.save(registry, SLUG, ["my-ext"], author="d")
    _site_layouts(own_dir, "PG-again")                      # changed since
    _no_egeria(monkeypatch)
    assert run_filesystem_analysis(SLUG, STEP, registry=registry).status == "ok"
    _, (row,) = _stored(registry)
    (block,) = json.loads(row["detail"]["resourceProperties"]["Profiles"])
    assert block["uncheckable_rules"] == [{"rule_id": "RQ-notes", "kind": "required", "patterns": ["PG-again"], "names": ["site_{n}"]}]
    assert "1 rule can't be checked" in row["summary"]
    assert lpc.save(registry, SLUG, [], author="d")["removed"] == ["my-ext"], "it can be taken off"


def test_a_pyegeria_that_does_not_list_such_rules_offers_the_layout_as_before(own_dir, monkeypatch):
    from pyegeria.layout import grammar

    monkeypatch.delattr(grammar, "uncheckable_rules", raising=False)
    _site_layouts(own_dir, "PG-site")
    assert lpc.check(["my-ext"]) == ["my-ext"]


# ── trellis's own profiles (trellis-layout's TRELLIS_PROFILES_DIR): listed as "trellis", never as the owner's ─────────

def test_trellis_profiles_are_listed_as_trellis_and_can_be_chosen(api, registry):
    client, headers = api
    body = client.get(f"/api/filesystems/{SLUG}/layout-profiles").json()
    mine = {p["id"]: p for p in body["available"] if p["id"] in TRELLIS}
    assert set(mine) == TRELLIS and all(p["source"] == "trellis" and p["ok"] and p["path"] == "" for p in mine.values())
    r = client.put(f"/api/filesystems/{SLUG}/layout-profiles", json={"profile_ids": ["trellis-workspace"]}, headers=headers)
    assert r.status_code == 200, r.text


def test_a_profile_of_ones_own_with_a_trellis_id_refuses_both_naming_both_files(own_dir):
    """Two extra folders define the id: both are listed with an error naming both files (never a silent override), until
    the owner renames theirs."""
    import trellis_layout

    src = Path(trellis_layout.TRELLIS_PROFILES_DIR) / "trellis-worktree-copies.yaml"
    _own(own_dir, "trellis-worktree-copies", src.read_text(encoding="utf-8"))
    rows = [p for p in lpc.available_profiles() if p["id"] == "trellis-worktree-copies"]
    assert [p["source"] for p in rows] == ["trellis", "user"] and not rows[0]["ok"] and not rows[1]["ok"]
    for p in rows:
        assert str(src) in p["reason"] and str(own_dir / "trellis-worktree-copies.yaml") in p["reason"]


def test_the_step_is_handed_the_trellis_folder_then_the_owners(own_dir):
    import trellis_layout

    assert lpc.profile_dirs() == [str(trellis_layout.TRELLIS_PROFILES_DIR), str(own_dir)]


def test_a_trellis_profile_runs_through_the_host(registry, attached, monkeypatch, tmp_path):
    from resource_explorer.workflows.analysis import run_filesystem_analysis

    monkeypatch.setattr(lpc, "profiles_dir_setting", lambda: "")
    monkeypatch.setenv("RE_LAYOUT_WORK_DIR", str(tmp_path))
    _walk(registry, ["ews-x/.git", "ews-x/a.py", "repo/README.md", "repo/src/x.py"])
    lpc.save(registry, SLUG, ["trellis-workspace"], author="d")
    _no_egeria(monkeypatch)
    assert run_filesystem_analysis(SLUG, STEP, registry=registry).status == "ok"
    _, (row,) = _stored(registry)
    (block,) = json.loads(row["detail"]["resourceProperties"]["Profiles"])
    assert block["profile_id"] == "trellis-workspace" and block["state"] == "recognised_only"
    assert block["default_configuration"] is False and "trellis-workspace" in block["overlays"]


def test_a_shipped_row_says_when_a_profile_of_ones_own_reuses_its_id(own_dir):
    """Both rows of the clash say so: the user's is refused, and the shipped one notes it and stays the one used."""
    from trellis_layout.recognizer.layout_profile import SHIPPED_DIR

    _own(own_dir, "worktree-copies", (Path(SHIPPED_DIR) / "worktree-copies.yaml").read_text(encoding="utf-8"))
    rows = {p["source"]: p for p in lpc.available_profiles() if p["id"] == "worktree-copies"}
    shipped, mine = rows["shipped"], rows["user"]
    assert not mine["ok"] and mine["note"] == "" and mine["shadowed_by"] == []
    assert shipped["ok"] and shipped["shadowed_by"] == [str(own_dir / "worktree-copies.yaml")]
    assert str(own_dir / "worktree-copies.yaml") in shipped["note"] and "this shipped profile is the one used" in shipped["note"]
    assert lpc.check(["worktree-copies"]) == ["worktree-copies"], "the shipped profile can still be chosen"
    others = [p for p in lpc.available_profiles() if p["id"] != "worktree-copies"]
    assert all(p["note"] == "" and p["shadowed_by"] == [] for p in others)


def test_a_chosen_shipped_profile_runs_through_the_host_when_a_profile_of_ones_own_reuses_its_id(
        registry, attached, own_dir, monkeypatch, tmp_path):
    """What the shipped row's note says is what the run does: the shipped profile is the one used, not refused as unreadable
    because the owner's folder (handed to the step) defines the same id."""
    from resource_explorer.workflows.analysis import run_filesystem_analysis
    from trellis_layout.recognizer.layout_profile import SHIPPED_DIR

    shipped_text = (Path(SHIPPED_DIR) / "worktree-copies.yaml").read_text(encoding="utf-8")
    _own(own_dir, "worktree-copies", shipped_text)
    assert str(own_dir) in lpc.profile_dirs(), "the owner's folder is handed to the step"
    monkeypatch.setenv("RE_LAYOUT_WORK_DIR", str(tmp_path / "work"))
    _walk(registry, ["wt-x/.git", "wt-x/a.py", "repo/README.md", "repo/src/x.py"])
    lpc.save(registry, SLUG, ["worktree-copies"], author="d")
    _no_egeria(monkeypatch)
    assert run_filesystem_analysis(SLUG, STEP, registry=registry).status == "ok"
    _, (row,) = _stored(registry)
    (block,) = json.loads(row["detail"]["resourceProperties"]["Profiles"])
    assert block["profile_id"] == "worktree-copies" and block["state"] != "unreadable", block
    assert block["default_configuration"] is True and block["overlays"] == [], "the shipped file, not the owner's"
    assert block["chain"] and all(link["shipped"] is True for link in block["chain"]), block["chain"]


def test_a_profile_of_your_own_is_described_by_its_own_description_line():
    from types import SimpleNamespace as P

    mine = P(profile_id="delivery-folder", applies_to="any", description="Supplier deliveries: one folder per month.")
    assert lpc.words_for(mine) == "Supplier deliveries: one folder per month."
    assert lpc.words_for(P(profile_id="delivery-folder", applies_to="any", description="")) == "applies to any"


def test_browse_all_layouts_needs_a_portal_address_someone_set(api, monkeypatch):
    from types import SimpleNamespace

    from resource_explorer import config
    from resource_explorer.web.routes import filesystems as routes

    client, headers = api
    assert "browse_url" in client.get(f"/api/filesystems/{SLUG}/layout-profiles", headers=headers).json()

    def with_portal(url, fields_set):
        monkeypatch.setattr(config, "get_config",
                            lambda: SimpleNamespace(egeria=SimpleNamespace(portal_url=url, model_fields_set=fields_set)))

    with_portal("https://portal.example/", {"portal_url"})
    assert routes._all_layouts_url() == "https://portal.example/tech-catalog?view=layouts#data-assets"
    with_portal("http://localhost:8885", set())
    assert routes._all_layouts_url() == "", "the default address is this machine's own"
    with_portal("", {"portal_url"})
    assert routes._all_layouts_url() == ""
