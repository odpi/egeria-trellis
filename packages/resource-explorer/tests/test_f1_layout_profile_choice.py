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

    assert ids == {p.stem for p in Path(SHIPPED_DIR).glob("*.yaml")} == ALL_ELEVEN and KNOWN <= ids
    by = {p["id"]: p for p in lpc.available_profiles()}
    declared = {i for i, p in by.items() if p["declares_conformance"]}
    assert CONFORMANCE <= declared and not (RECOGNISE_ONLY & declared)
    for p in by.values():
        assert set(p) == {"id", "version", "status", "applies_to", "declares_conformance", "words"}
        assert p["version"] and p["words"].strip(), "never blank"


def test_a_profile_with_no_line_gets_a_derived_line_never_blank(monkeypatch):
    monkeypatch.setattr(lpc, "_words_table", lambda: {})
    by = {p["id"]: p for p in lpc.available_profiles()}
    assert by["bids-dataset"]["words"] == "applies to any · checks conformance"
    assert by["code-repo"]["words"] == "applies to code-repo · recognises only"


def test_every_known_profile_has_its_own_line_in_the_words_file():
    words = lpc._words_table()
    assert KNOWN <= set(words) and set(words) <= ALL_ELEVEN, "every known profile has a line; no line is for a profile that is gone"


# ── the routes ────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.usefixtures("signed_in_caller")
def test_get_and_put_round_trip_and_make_no_egeria_call(api, registry, monkeypatch):
    client, headers = api
    _no_egeria(monkeypatch)
    r = client.get(f"/api/filesystems/{SLUG}/layout-profiles")
    assert r.status_code == 200 and r.json()["chosen"] == [] and len(r.json()["available"]) == len(ALL_ELEVEN)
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
    assert set(d["unknown"]) == {i.strip() for i in bad} - {"code-repo"} and set(d["available"]) == ALL_ELEVEN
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
    monkeypatch.setattr(lpc, "available_profiles", lambda: [{"id": "bids-dataset"}])     # code-repo is no longer shipped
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
    """Stage A adds no read to what a step may ask for (the library declares that list; RE serves exactly it)."""
    from resource_explorer.surveyors.survey_step_host import STEP_ODS_METHODS

    assert STEP_ODS_METHODS == ("row_count_snapshots", "commit_proofs", "catalogue_scope_events", "resource_scope_events",
                                "outbox_status_counts", "table_activity_snapshots", "table_keys", "filesystem_walk_runs", "filesystem_walk_files",
                                "filesystem_hash_matches", "filesystem_own_reads", "filesystem_walk_not_walked",
                                "filesystem_delta_logs", "schema_inventory")


# ── stage B: listed on its page, kept out of every publishing surface ─────────────────────────────────────────

def test_the_step_is_listed_on_its_page_and_left_out_of_the_publishing_surfaces():
    """Stage B un-holds the listings; `publishable` (keyed on NEVER_PUBLISHED) keeps the publish table and the declared
    context from offering a result that names files. A step not in NEVER_PUBLISHED is unaffected by either."""
    from resource_explorer import declared_context, publish_table
    from resource_explorer.surveyors import analysis_catalog_reader as acr
    from resource_explorer.surveyors.filesystem import walk_derived

    assert not acr.is_held(STEP) and STEP not in acr.HELD_UNTIL_STAGE_B
    assert any(e.id == STEP for e in acr._load()["filesystem"]), "the entry stays: attach and the run route need it"
    assert STEP in {a["id"] for a in acr.get_analyses("filesystem", include_egeria_live=False)}
    assert STEP in {e.id for e in walk_derived._catalogued_steps()}
    assert STEP in walk_derived.NEVER_PUBLISHED
    assert STEP not in {e.id for e in publish_table._entries("filesystem")}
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
    assert "stay in Resource Explorer" in held["why"]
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
