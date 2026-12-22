"""One broken analytic step package is left out and named; every other package still loads.

The packages here are real ones as Python sees them: a module and a dist-info directory with an entry point, on
sys.path. Nothing in the loader or the library is faked, except where a test says so.
"""
import logging
import sys

import pytest

from resource_explorer.surveyors import step_packages, survey_step_host
from tests.test_survey_step_host import reg  # noqa: F401 - the registry fixture

SECRET = "hunter2-do-not-show"
GOOD = '''
from trellis_analytics.manifest import StepManifest
MANIFEST = StepManifest(name="{name}", function="{name}_pkg.run", description="A probe step.", source="ods",
                        version="1.0", resource_types=["{kind}"], credential_tier="none", inputs=[]{extra})
def run(inputs, *a, **k):
    return [{{"scope": inputs.slug, "state": "measured", "summary": "probe ran"}}]
'''


@pytest.fixture
def install(tmp_path, monkeypatch):
    """install(name, code) puts a package with one entry point on sys.path; RE re-reads its steps, and again at the end."""
    monkeypatch.syspath_prepend(str(tmp_path))

    def put(name, code=None, *, kind="database", extra="", package=None):
        (tmp_path / f"{name}_pkg.py").write_text(code if code is not None else GOOD.format(name=name, kind=kind, extra=extra))
        d = tmp_path / f"probe_{name}-1.0.dist-info"
        d.mkdir()
        (d / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {package or 'probe-' + name}\nVersion: 1.0\n")
        (d / "entry_points.txt").write_text(f"[pyegeria.analytics]\n{name} = {name}_pkg:MANIFEST\n")

    yield put
    monkeypatch.undo()
    for module in [m for m in sys.modules if m.endswith("_pkg") and str(tmp_path) in str(getattr(sys.modules[m], "__file__", ""))]:
        del sys.modules[module]
    step_packages.load()
    for kind in ("database", "filesystem"):
        survey_step_host.refresh(kind)


BROKEN_IMPORT = f'raise RuntimeError("cannot open /Users/someone/private/key.pem with password {SECRET}")\n'


def _run(reg, step):  # noqa: F811
    from resource_explorer.surveyors.survey_definition_executor import SurveyDefinitionExecutor

    return SurveyDefinitionExecutor(reg).run_synthetic_step("database", "shop", step, "resource-explorer",
                                                            engine_override="resource-explorer")


def test_a_package_broken_at_import_is_left_out_and_the_good_ones_steps_load_and_run(install, reg, caplog):  # noqa: F811
    before = set(step_packages.load())
    install("probe_bad", BROKEN_IMPORT)
    install("probe_good")
    with caplog.at_level(logging.ERROR):
        attached = survey_step_host.refresh("database")
    assert "probe_good" in attached and "probe_bad" not in attached
    assert set(step_packages.load()) == before | {"probe_good"}           # every other installed package too
    out = _run(reg, "probe_good")
    [entry] = [s for s in out["steps"] if s["re_analysis_step"] == "probe_good"]
    assert entry["status"] != "error" and not out["errors"]

    [gone] = step_packages.left_out()
    assert (gone["entry_point"], gone["package"], gone["version"]) == ("probe_bad", "probe-probe_bad", "1.0")
    assert gone["why"] == "RuntimeError while it was loading (probe_bad_pkg, line 1)"
    said = [r.getMessage() for r in caplog.records if "left out" in r.getMessage()]
    assert len(said) == 1 and "'probe_bad' is not available" in said[0]     # once, not on every read
    for text in (gone["why"], caplog.text):
        assert SECRET not in text and "/Users/" not in text


def test_all_good_is_the_librarys_own_discovery_and_nothing_else(install, monkeypatch):
    from trellis_analytics import discovery

    install("probe_good")
    monkeypatch.setattr(step_packages, "_entries", lambda: pytest.fail("read one by one though everything loads"))
    assert step_packages.load() == discovery.discover()
    assert step_packages.left_out() == []


def test_the_librarys_own_discovery_still_raises_on_a_broken_package(install):
    from trellis_analytics.discovery import discover

    install("probe_bad", BROKEN_IMPORT)
    with pytest.raises(RuntimeError, match="probe_bad"):
        discover()


def test_when_every_package_is_broken_the_app_starts_and_says_so(install, monkeypatch):
    from fastapi.testclient import TestClient
    from importlib.metadata import EntryPoint

    from resource_explorer.engine_host import library_steps_line
    from resource_explorer.surveyors.database.survey_definition_adapter import DATABASE_STEP_REGISTRY
    from resource_explorer.web.app import app

    bad = [EntryPoint(n, "no_such_module_here:MANIFEST", "pyegeria.analytics") for n in ("one", "two")]
    monkeypatch.setattr("trellis_analytics.discovery._entry_points", lambda: [("pyegeria.analytics", ep) for ep in bad])
    survey_step_host.refresh("database")
    assert step_packages.load() == {}
    assert [g["entry_point"] for g in step_packages.left_out()] == ["one", "two"]
    assert "it needs the Python module 'no_such_module_here', which is not installed here" in library_steps_line()
    assert "postgres_schema_and_stats" in DATABASE_STEP_REGISTRY              # the built-in steps are unaffected
    assert TestClient(app).get("/next").status_code == 200


def test_a_step_refused_at_admission_leaves_the_others_admitted(install):
    install("probe_good")
    install("probe_graded", extra=', annotation_type="QualityAnnotation"')
    survey_step_host.refresh("database")
    assert "probe_good" in {s.step_key for s in survey_step_host.library_steps().values()}
    assert "QualityAnnotation" in survey_step_host.library_step_refusals()["probe_graded"]


def test_a_description_that_cannot_be_read_is_refused_alone():
    class Bad:
        @property
        def request_type(self):
            raise ValueError(SECRET)

    good = next(iter(_good_manifest().values()))
    admitted, refused = survey_step_host._admit("database", {"bad": Bad(), good.name: good}, {})
    assert [s.step_key for s in admitted.values()] == [good.name]
    assert refused["bad"].startswith("its description could not be read") and SECRET not in refused["bad"]


def _good_manifest():
    from trellis_analytics.manifest import StepManifest

    m = StepManifest(name="probe_ok", function="x.y", description="d", source="ods", version="1", resource_types=["database"])
    return {m.name: m}


def test_a_catalogued_step_whose_package_broke_reads_not_available_never_not_installed(install, reg):  # noqa: F811
    """The card's reason and a run's error, for a step the catalogue lists (its package is `trellis-step-hub-tables`)."""
    from resource_explorer.workflows.stage_page import runnable_and_reason

    install("hub_tables", BROKEN_IMPORT, package="trellis-step-hub-tables")
    survey_step_host.refresh("database")
    if "hub_tables" not in survey_step_host.missing_library_steps():
        pytest.skip("the real hub_tables package is installed here and still provides the step")
    runnable, why = runnable_and_reason("hub_tables", "database")
    assert runnable is False and why.startswith("'hub_tables' is not available: package trellis-step-hub-tables 1.0")
    out = _run(reg, "hub_tables")
    assert any("is not available" in e for e in out["errors"])
    for said in [why, *out["errors"]]:
        assert "not installed here" not in said and "not measured" not in said and "nothing found" not in said
        assert SECRET not in said


def test_a_broken_package_does_not_drop_the_questions_the_others_declare(install):
    from resource_explorer.surveyors import question_catalog_reader as q

    install("probe_bad", BROKEN_IMPORT)
    install("probe_good", extra=', question_defs=[{"id": "probe_good:Q1", "question": "Did the probe run?"}]')
    q.clear_cache()
    try:
        assert [g["entry_point"] for g in (step_packages.load(), step_packages.left_out())[1]] == ["probe_bad"]
        assert "probe_good:Q1" in {e.id for e in q._load()["database"]}
    finally:
        q.clear_cache()


@pytest.mark.parametrize("code, words", [
    ("import a_module_nobody_has\n", "it needs the Python module 'a_module_nobody_has', which is not installed here"),
    ("from json import nothing_like_this\n", "something it needs could not be imported from 'json'"),
    ("def broken(:\n", "its code has a syntax error on line 1"),
    ("MANIFEST = 42\n", "it does not give a step description Resource Explorer can read"),
    ("import sys\nsys.exit(3)\n", "it tried to stop the program while it was loading"),
])
def test_each_kind_of_failure_is_said_in_plain_words(install, code, words):
    install("probe_bad", code)
    step_packages.load()
    assert [g["why"] for g in step_packages.left_out()] == [words]


@pytest.mark.usefixtures("signed_in_caller")
def test_admin_sees_what_was_left_out_and_nobody_else_does(install, reg, monkeypatch):  # noqa: F811
    from fastapi.testclient import TestClient

    from resource_explorer.web import admin_auth
    from resource_explorer.web.app import app

    install("probe_bad", BROKEN_IMPORT)
    install("probe_good")
    survey_step_host.refresh("database")
    client = TestClient(app)
    assert client.get("/api/analyses/step-packages").status_code in (401, 403)
    monkeypatch.setattr(admin_auth, "require_admin", lambda request: None)
    from resource_explorer.web.routes.analyses import step_packages_route

    body = step_packages_route(None)
    assert [g["entry_point"] for g in body["left_out"]] == ["probe_bad"]
    assert "probe_good" in {s["step"] for s in body["steps"]}
    assert SECRET not in str(body)


def test_a_check_that_cannot_be_made_does_not_stop_the_good_steps(install, monkeypatch, caplog):
    install("probe_bad", BROKEN_IMPORT)
    install("probe_good")

    def broken(found):
        raise KeyError("the purposes list")

    monkeypatch.setattr("trellis_analytics.discovery.check_purposes", broken)
    with caplog.at_level(logging.WARNING):
        assert "probe_good" in step_packages.load()
    assert "purposes and questions not checked: KeyError" in caplog.text
