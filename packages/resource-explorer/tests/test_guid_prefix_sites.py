"""Every place Resource Explorer checks that a value is an Egeria GUID accepts a type-prefixed one ("FileFolder-<uuid>")
and passes it on exactly as Egeria gave it. One test per place; each fails when that place accepts only a bare UUID.

Fakes are the ones each module's own tests use (autospecs of the real pyegeria classes, or the modules' MagicMock
shape). Nothing here reaches Egeria.
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from tests.guid_vectors import U
from tests.qn_lookup_bridge import element_answer
from tests.test_dr_egeria_runner import reg, root  # noqa: F401 - fixtures
from tests.test_engine_host import enabled, reg as host_reg  # noqa: F401 - fixtures

PREFIXED = f"FileFolder-{U}"


# ── egeria_absence.guid_from_answer ───────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("answer", [PREFIXED, [PREFIXED], {"guid": PREFIXED}, {"elementHeader": {"guid": PREFIXED}}])
def test_guid_from_answer_returns_a_prefixed_guid(answer):
    from resource_explorer.egeria_absence import guid_from_answer

    assert guid_from_answer(answer, "x") == PREFIXED


# ── egeria_lookup ─────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.usefixtures("signed_in_caller")
def test_guid_by_qualified_name_returns_a_prefixed_guid():
    from resource_explorer.egeria_lookup import guid_by_qualified_name
    from tests.test_egeria_lookup import expert

    assert guid_by_qualified_name(expert(element_answer(PREFIXED, "FileFolder")), "FileFolder::x") == PREFIXED


@pytest.mark.usefixtures("signed_in_caller")
def test_guid_by_exact_value_returns_a_prefixed_guid():
    from resource_explorer.egeria_lookup import guid_by_exact_value
    from tests.test_egeria_lookup import found, searcher

    fake = searcher([found("Term One", guid=PREFIXED)])
    assert guid_by_exact_value(fake, "Term One", property_name="displayName", type_name="GlossaryTerm") == PREFIXED


# ── dr_egeria_runner: find, create, link ──────────────────────────────────────────────────────────────────────────

def _runner_items(monkeypatch, root, reg, **kw):
    from resource_explorer import dr_egeria_runner as runner
    from tests import test_dr_egeria_runner as t

    for name in ("ENGINE_GUID", "SERVICE_GUID", "LINK_GUID"):        # the Fakes read these at call time
        monkeypatch.setattr(t, name, f"Prefixed{name.split('_')[0].title()}-{getattr(t, name)}")
    fakes = t.Fakes(monkeypatch, **kw)
    runner.run_document("engine-host/decl.md", identity=t.IDENT, registry=reg)
    return fakes, t._rows(reg)[0]["items"], t


def test_dr_egeria_runner_finds_prefixed_guids_and_creates_nothing(monkeypatch, request):
    root, reg = request.getfixturevalue("root"), request.getfixturevalue("reg")
    fakes, items, t = _runner_items(monkeypatch, root, reg, engine_exists=True, service_exists=True, link_exists=True)
    fakes.maker.create_software_capability.assert_not_called()
    fakes.maker.create_asset.assert_not_called()
    assert [i["outcome"] for i in items[:2]] == ["found", "found"]
    assert items[0]["guid"] == t.ENGINE_GUID and t.ENGINE_GUID.startswith("PrefixedEngine-")


def test_dr_egeria_runner_accepts_prefixed_guids_from_creates_and_the_link(monkeypatch, request):
    root, reg = request.getfixturevalue("root"), request.getfixturevalue("reg")
    fakes, items, t = _runner_items(monkeypatch, root, reg)
    assert [(i["status"], i["outcome"], i["guid"]) for i in items[:3]] == [
        ("ok", "created", t.ENGINE_GUID), ("ok", "created", t.SERVICE_GUID), ("ok", "created", t.LINK_GUID)]


# ── engine_host: the engine and the request types ─────────────────────────────────────────────────────────────────

@pytest.mark.usefixtures("as_daemon")
def test_engine_host_resolves_a_prefixed_engine_guid(monkeypatch, request):
    from tests.test_engine_host import Fakes, _host

    reg = request.getfixturevalue("host_reg")
    request.getfixturevalue("enabled")
    fakes = Fakes(monkeypatch, [])
    fakes.expert.get_metadata_guid_by_unique_name.return_value = f"GovernanceEngine-{U}"
    host = _host(reg)
    try:
        assert host.resolve_engine_guid() == f"GovernanceEngine-{U}"
    finally:
        host.close()


@pytest.mark.usefixtures("as_daemon")
def test_engine_host_counts_a_prefixed_type_guid_as_present(monkeypatch, request):
    from tests.test_engine_host import Fakes, _host

    reg = request.getfixturevalue("host_reg")
    request.getfixturevalue("enabled")
    fakes = Fakes(monkeypatch, [])
    fakes.expert.get_metadata_guid_by_unique_name.return_value = f"GovernanceActionType-{U}"
    host = _host(reg)
    try:
        assert host.refresh_type_presence({"re-db-derived": "x"}) == {"re-db-derived": True}
    finally:
        host.close()


# ── arch_recovery materializers ───────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def no_live_classification(monkeypatch):
    monkeypatch.setattr("resource_explorer.egeria_identity.classification_client", lambda identity=None: MagicMock())


@pytest.mark.usefixtures("signed_in_caller", "no_live_classification")
def test_component_materializer_keeps_a_prefixed_created_guid():
    from tests.test_component_materializer import _materializer

    m = _materializer(registry=MagicMock(get_materialized_component=MagicMock(return_value=None)))
    m._solution_architect.create_solution_component.return_value = f"SolutionComponent-{U}"
    assert m.materialize("repo", "p", "src/svc", name="svc")["guid"] == f"SolutionComponent-{U}"


@pytest.mark.usefixtures("as_daemon", "no_live_classification")
def test_blueprint_materializer_keeps_a_prefixed_created_guid():
    from tests.test_blueprint_materializer import _materializer

    m = _materializer(registry=MagicMock(get_materialized_blueprint=MagicMock(return_value=None)))
    m._solution_architect.create_solution_blueprint.return_value = f"SolutionBlueprint-{U}"
    out = m.materialize_blueprint_element("repo", "p", "deployment", "c", display_name="c")
    assert out["guid"] == f"SolutionBlueprint-{U}"


@pytest.mark.usefixtures("as_daemon", "no_live_classification")
def test_blueprint_content_pack_search_adopts_a_prefixed_guid():
    from resource_explorer.surveyors.arch_recovery.blueprint_materializer import CONTENT_PACK_QN_PREFIX
    from tests.test_blueprint_materializer import _materializer

    m = _materializer()
    m._solution_architect.get_solution_components_by_name.return_value = [
        {"elementHeader": {"guid": f"SolutionComponent-{U}"},
         "properties": {"qualifiedName": f"{CONTENT_PACK_QN_PREFIX}x", "displayName": "View Server"}}]
    assert m.find_content_pack_component("View Server")["guid"] == f"SolutionComponent-{U}"


@pytest.mark.usefixtures("as_daemon", "no_live_classification")
def test_port_materializer_keeps_a_prefixed_created_guid():
    from tests.test_port_materializer import _materializer

    m = _materializer(registry=MagicMock(get_materialized_port=MagicMock(return_value=None)))
    m._metadata_expert.create_metadata_element.return_value = f"SolutionPort-{U}"
    out = m.materialize_port_element("repo", "p", "src/web", "http", component_guid="c")
    assert out["guid"] == f"SolutionPort-{U}"


@pytest.mark.usefixtures("as_daemon")
@pytest.mark.parametrize("answer", [f"SolutionPort-{U}", [f"SolutionPort-{U}"], [{"guid": f"SolutionPort-{U}"}]])
def test_port_materializer_lookup_finds_a_prefixed_guid(answer):
    from tests.test_port_materializer import _materializer

    m = _materializer()
    m._metadata_expert.get_metadata_guid_by_unique_name.return_value = answer
    assert m._find_element_guid("SolutionPort::x") == f"SolutionPort-{U}"


# ── the file system surveyor: create, adopt, the cached GUID ──────────────────────────────────────────────────────

@pytest.mark.usefixtures("signed_in_caller")
def test_filesystem_root_folder_created_with_a_prefixed_guid_is_recorded():
    from tests.test_lookup_failure_never_creates import MISS, _FS, _FS_DATA, _fs_surveyor

    s = _fs_surveyor(lambda *a, **k: MISS)
    s._automated_curation.create_folder_element_from_template.return_value = PREFIXED
    assert s.catalog_and_survey(_FS, dict(_FS_DATA))["filesystem_guid"] == PREFIXED


@pytest.mark.usefixtures("signed_in_caller")
def test_filesystem_root_folder_found_with_a_prefixed_guid_is_adopted():
    from tests.test_lookup_failure_never_creates import _FS, _FS_DATA, _fs_surveyor

    s = _fs_surveyor(lambda *a, **k: element_answer(PREFIXED, "FileFolder"))
    assert s.catalog_and_survey(_FS, dict(_FS_DATA))["filesystem_guid"] == PREFIXED
    s._automated_curation.create_folder_element_from_template.assert_not_called()


@pytest.mark.usefixtures("signed_in_caller")
def test_attach_reads_back_a_cached_prefixed_guid_and_looks_nothing_up():
    from tests.test_lookup_failure_never_creates import _FS, _fs_surveyor, _unreachable

    s = _fs_surveyor(_unreachable)                    # a name look-up would raise
    s._asset_maker.get_asset_by_guid.return_value = {
        "elementHeader": {"guid": PREFIXED, "type": {"typeName": s.ROOT_FOLDER_TYPE}},
        "properties": {"qualifiedName": "FileFolder::fs1:/data/fs1"}}
    out = s.attach_root_folder(SimpleNamespace(**{**vars(_FS), "egeria_asset_guid": PREFIXED}))
    assert (out["guid"], out["created"], out["matched"]) == (PREFIXED, False, True)
    s._automated_curation.create_folder_element_from_template.assert_not_called()


# ── the CSV file profiles port ────────────────────────────────────────────────────────────────────────────────────

def _port_self(surveyor):
    return SimpleNamespace(_enter=lambda: None, _surveyor_for=lambda fs: surveyor)


def test_file_profiles_reads_the_file_system_name_by_a_prefixed_root_guid():
    from resource_explorer.surveyors.filesystem.file_profiles import ROOT_FOLDER_TYPES, pyegeria_port_class

    surveyor = MagicMock()
    surveyor._read_back_by_guid.return_value = {"matched": True, "qualified_name": "FileFolder::egfs:/data/fs1"}
    fs = SimpleNamespace(egeria_asset_guid=PREFIXED, canonical_mount_point="/data/fs1", local_mount_point="/mnt/fs1")
    assert pyegeria_port_class().egeria_file_system_name(_port_self(surveyor), fs) == "egfs"
    surveyor._read_back_by_guid.assert_called_once_with(PREFIXED, expect_type=ROOT_FOLDER_TYPES)


def test_file_profiles_keeps_a_prefixed_guid_for_a_created_csv_asset(monkeypatch):
    from resource_explorer.surveyors.filesystem import file_profiles

    surveyor = MagicMock()
    surveyor._find_element_guid.return_value = ""
    surveyor._create_data_file_asset.return_value = f"CSVFile-{U}"
    monkeypatch.setattr(file_profiles, "guid_by_exact_path_name", lambda *a, **k: None)
    got = file_profiles.pyegeria_port_class().csv_asset_guid(_port_self(surveyor), SimpleNamespace(), "a.csv",
                                                             "/data/fs1/a.csv", "egfs")
    assert got == f"CSVFile-{U}"


def test_file_profiles_exact_path_name_search_returns_a_prefixed_guid():
    from resource_explorer.surveyors.filesystem.file_profiles import CSV_FILE_TYPE, guid_by_exact_path_name
    from tests.test_egeria_lookup import found, searcher

    path = "/data/fs1/a.csv"
    fake = searcher([found(path, "pathName", guid=f"CSVFile-{U}", type_name=CSV_FILE_TYPE)])
    assert guid_by_exact_path_name(fake, path, type_name=CSV_FILE_TYPE) == f"CSVFile-{U}"


# ── catalog_and_survey: the database name inside an annotation's qualifiedName ───────────────────────────────────

@pytest.mark.parametrize("suffix", [U, f"Annotation-{U}"])
@pytest.mark.parametrize("name", ["sales", "odd::name"])
def test_database_name_is_read_from_a_qualified_name_with_a_bare_or_prefixed_suffix(suffix, name):
    from resource_explorer.catalog_and_survey import DATABASE_ANNOTATION_TYPE, discovered_database_names

    ann = {"annotation_type": DATABASE_ANNOTATION_TYPE,
           "detail": {"qualified_name": f"Annotation::Capture Database Measurements::{name}::{suffix}"}}
    assert discovered_database_names([ann]) == [name]


def test_a_qualified_name_whose_suffix_is_not_a_guid_gives_no_name():
    from resource_explorer.catalog_and_survey import DATABASE_ANNOTATION_TYPE, discovered_database_names

    ann = {"annotation_type": DATABASE_ANNOTATION_TYPE,
           "detail": {"qualified_name": f"Annotation::Capture Database Measurements::sales::Run-Extract-{U}"}}
    assert discovered_database_names([ann]) == []
