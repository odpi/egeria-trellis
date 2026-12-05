"""The lab flag (BRIEF-RE-REACH-PROVENANCE-2026-11-30 (b); the Architect's R1-R3): a file system marked `lab_no_egeria` is
surveyed by Resource Explorer only, and nothing is sent to Egeria, whoever asks.

Every Layer-1 path (the survey choice) and every Layer-2 path (an Egeria write) is listed here and run twice: with the flag
ON (refused, or RE-led) and OFF (as today, against the same fakes). Nothing here reaches Egeria: the Egeria surveyor is
replaced by a recorder that fails the test if any write method is called, and the conftest guard refuses live probes.
"""
from __future__ import annotations

import json

import pytest

from resource_explorer import file_reach, lab_mode
from resource_explorer import native_survey_run as nsr
from resource_explorer.registry import FileSystemEntity, ProjectRegistry

LAB = lab_mode.LAB_WORDS
ASSET = "bbbbbbbb-0000-0000-0000-00000000000a"


@pytest.fixture
def registry(tmp_path):
    return ProjectRegistry(db_path=str(tmp_path / "lab.db"))


def _fs(registry, tmp_path, *, lab: bool, slug="lake", make_dir=True, guid=ASSET):
    root = tmp_path / slug
    if make_dir:
        root.mkdir(exist_ok=True)
    registry.register_filesystem(FileSystemEntity(
        slug=slug, display_name=slug.title(), local_mount_point=str(root), canonical_mount_point="/deployments/data-lake",
        egeria_asset_guid=guid, egeria_url="https://egeria.invalid", egeria_server="view-server", lab_no_egeria=lab))
    return registry.get_filesystem(slug), root


def _row(registry, outcome, *, at="2026-11-30T10:00:00+00:00", slug="lake", **detail):
    registry.record_reachability_check(slug, probed_at=at, outcome=outcome,
                                       error_detail=json.dumps({"path": "/deployments/data-lake", **detail}))


#: The stored outcomes that make Egeria's Folder Survey lead (file_reach._EGERIA_LEADS).
EGERIA_LEAD_ROWS = [
    ("egeria_verified", {}, file_reach.EGERIA),
    ("expected_reachable", {"prefix": "/deployments/data-lake", "source": "configured"}, file_reach.EXPECTED),
    ("egeria_connection_broken", {"placeholder": "~{directoryAddress}~", "egeria_message": "404-001"},
     file_reach.CONNECTION_BROKEN),
]


class _NoEgeria:
    """Stands in for EgeriaFileSystemSurveyor: building it is allowed (routes build it before the write), any WRITE
    method is recorded and refused. A lab file system must never reach one."""
    writes: list = []

    def __init__(self, *a, **k):
        pass

    def __getattr__(self, name):
        def write(*a, **k):
            _NoEgeria.writes.append(name)
            raise RuntimeError(f"test fake: Egeria write {name} reached")
        return write


@pytest.fixture
def no_egeria(monkeypatch):
    _NoEgeria.writes = []
    monkeypatch.setattr(
        "resource_explorer.surveyors.filesystem.egeria_filesystem_surveyor.EgeriaFileSystemSurveyor", _NoEgeria)
    return _NoEgeria


# ── Layer 1: the survey choice ──────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("outcome,detail,egeria_state", EGERIA_LEAD_ROWS)
def test_layer1_an_egeria_lead_reads_lab_and_re_led_when_re_can_read(registry, tmp_path, outcome, detail, egeria_state):
    fs, _ = _fs(registry, tmp_path, lab=True)
    _row(registry, outcome, **detail)
    s = file_reach.fork_for(registry, fs)
    assert s.state == file_reach.LAB and s.surveyor == file_reach.SURVEYOR_RE
    assert s.sentence == LAB
    assert s.checked_at == "2026-11-30T10:00:00+00:00"          # the probe's row stays the evidence
    assert file_reach.refusal_words(s, for_egeria_lead=False) == ""   # RE's walk may run
    assert file_reach.refusal_words(s, for_egeria_lead=True) == LAB    # Egeria's may not


@pytest.mark.parametrize("outcome,detail,egeria_state", EGERIA_LEAD_ROWS)
def test_layer1_flag_off_leaves_the_egeria_lead_as_today(registry, tmp_path, outcome, detail, egeria_state):
    fs, _ = _fs(registry, tmp_path, lab=False)
    _row(registry, outcome, **detail)
    s = file_reach.fork_for(registry, fs)
    assert s.state == egeria_state and s.surveyor == file_reach.SURVEYOR_EGERIA


@pytest.mark.parametrize("outcome,detail,egeria_state", EGERIA_LEAD_ROWS)
def test_r1_lab_refuses_when_re_cannot_read_the_path_here(registry, tmp_path, outcome, detail, egeria_state):
    fs, root = _fs(registry, tmp_path, lab=True, make_dir=False)
    _row(registry, outcome, **detail)
    s = file_reach.fork_for(registry, fs)
    assert s.state == file_reach.LAB_UNREADABLE and s.surveyor == ""
    assert s.sentence.startswith(f"Lab: RE-led only, and RE cannot read {root} here")
    assert file_reach.refusal_words(s, for_egeria_lead=False).startswith("Lab: RE-led only, and RE cannot read")
    assert file_reach.refusal_words(s, for_egeria_lead=True).startswith("Lab: RE-led only, and RE cannot read")


@pytest.mark.parametrize("outcome,state", [("re_only", file_reach.RE_ONLY), ("mounts_unknown", file_reach.MOUNTS_UNKNOWN),
                                           ("nobody_can_read", file_reach.NOBODY)])
@pytest.mark.parametrize("lab", [True, False])
def test_layer1_states_that_are_not_egeria_leads_are_unchanged(registry, tmp_path, outcome, state, lab):
    fs, _ = _fs(registry, tmp_path, lab=lab)
    _row(registry, outcome)
    assert file_reach.fork_for(registry, fs).state == state


@pytest.mark.parametrize("lab", [True, False])
def test_layer1_the_folder_survey_row_reason(registry, tmp_path, lab):
    """native_survey_run.cannot_run_reason: Egeria's Folder Survey row is RE-led words with the flag, runnable without."""
    fs, _ = _fs(registry, tmp_path, lab=lab)
    _row(registry, "egeria_verified")
    proc = next(p for p in nsr._processes_for_rows("filesystem", "File System Directory")
                if p.qualified_name == nsr.FOLDER_SURVEY_QN)
    reason = nsr.cannot_run_reason(proc, fs, registry=registry, technology_type="File System Directory")
    assert (LAB in reason) is lab
    assert (reason == "") is (not lab)


@pytest.mark.parametrize("lab", [True, False])
def test_layer1_other_egeria_surveys_say_lab(registry, tmp_path, lab):
    fs, _ = _fs(registry, tmp_path, lab=lab)
    _row(registry, "egeria_verified")
    others = [p for p in nsr._processes_for_rows("filesystem", "File System Directory")
              if p.qualified_name != nsr.FOLDER_SURVEY_QN]
    for proc in others:
        reason = nsr.cannot_run_reason(proc, fs, registry=registry, technology_type="File System Directory")
        assert (reason == str(lab_mode.LabNoEgeria("Egeria survey"))) is lab


@pytest.mark.parametrize("lab", [True, False])
def test_layer1_executor_inventory_step_walks_on_a_lab_file_system(registry, tmp_path, lab):
    """The executor's folder-survey step (a scheduled-style run, survey_definition_adapter): RE walks on a lab file
    system Egeria would lead; without the flag it refuses, as today, because Egeria's survey leads."""
    from resource_explorer.surveyors.filesystem import survey_definition_adapter as sda

    fs, root = _fs(registry, tmp_path, lab=lab)
    (root / "a.csv").write_text("a,b\n1,2\n")
    _row(registry, "egeria_verified")
    if lab:
        out = sda._run_filesystem_inventory(fs, registry)
        assert out["survey_data"]["surveyed_by"]["surveyor"] == file_reach.SURVEYOR_RE
        assert out["survey_data"]["surveyed_by"]["reach"]["state"] == file_reach.LAB
    else:
        with pytest.raises(sda.FolderSurveyNotRunHere, match="Egeria's Folder Survey leads"):
            sda._run_filesystem_inventory(fs, registry)
    assert sda._egeria_leads(registry, "lake") is (not lab)


# ── Layer 2: no Egeria write of any kind ────────────────────────────────────────────────────────────────────────────

SURVEYOR_WRITES = [
    ("attach_root_folder", lambda fs: (fs,)),
    ("catalog_and_survey", lambda fs: (fs, {})),
    ("publish_step_annotations", lambda fs: (fs, {})),
    ("publish_file_profiles", lambda fs: (fs, "run-1", [])),
    ("publish_confirmed_data_classes", lambda fs: (fs, "run-1", [])),
    ("request_action_for_finding", lambda fs: (fs, {}, "lab-tester")),
]


@pytest.mark.parametrize("method,args", SURVEYOR_WRITES)
@pytest.mark.parametrize("lab", [True, False])
def test_layer2_every_surveyor_write_refuses_a_lab_file_system(registry, tmp_path, method, args, lab):
    """Each write method's first act is the lab check, whoever calls it (route, executor, CLI). The surveyor is not
    initialised here, so a method that gets PAST the check fails on something else: that is the flag-off proof."""
    from resource_explorer.surveyors.filesystem.egeria_filesystem_surveyor import EgeriaFileSystemSurveyor

    fs, _ = _fs(registry, tmp_path, lab=lab)
    surveyor = EgeriaFileSystemSurveyor.__new__(EgeriaFileSystemSurveyor)
    if lab:
        with pytest.raises(lab_mode.LabNoEgeria, match="Lab: RE-led only; nothing is sent to Egeria"):
            getattr(surveyor, method)(*args(fs), registry=registry)
    else:
        with pytest.raises(Exception) as caught:
            getattr(surveyor, method)(*args(fs), registry=registry)
        assert not isinstance(caught.value, lab_mode.LabNoEgeria)


def test_layer2_a_stale_entity_is_caught_by_the_stored_flag(registry, tmp_path):
    """An entity read before the flag was set cannot slip a write through: the stored row is read too."""
    from resource_explorer.surveyors.filesystem.egeria_filesystem_surveyor import EgeriaFileSystemSurveyor

    fs, _ = _fs(registry, tmp_path, lab=False)
    registry.update_filesystem_details("lake", lab_no_egeria=True)
    with pytest.raises(lab_mode.LabNoEgeria):
        EgeriaFileSystemSurveyor.__new__(EgeriaFileSystemSurveyor).publish_step_annotations(fs, {}, registry=registry)


@pytest.mark.parametrize("lab", [True, False])
def test_layer2_egeria_trigger_handler(registry, tmp_path, monkeypatch, lab):
    """The executor's `egeria` handler (trigger_survey_by_guid takes only a GUID, so it is guarded at its caller)."""
    from resource_explorer.surveyors.filesystem import survey_definition_adapter as sda

    calls = []

    class _Trigger:
        def trigger_survey_by_guid(self, guid):
            calls.append(guid)
            raise RuntimeError("test fake: no Egeria")

    monkeypatch.setattr("resource_explorer.surveyors.filesystem.egeria_filesystem_surveyor.EgeriaFileSystemSurveyor",
                        lambda *a, **k: _Trigger())
    fs, _ = _fs(registry, tmp_path, lab=lab)
    if lab:
        with pytest.raises(lab_mode.LabNoEgeria):
            sda._trigger_egeria_native_survey(fs, registry, step=None)
        assert calls == []
    else:
        with pytest.raises(RuntimeError, match="no Egeria"):
            sda._trigger_egeria_native_survey(fs, registry, step=None)
        assert calls == [ASSET]


@pytest.mark.parametrize("lab", [True, False])
def test_layer2_hybrid_forced_publish(registry, tmp_path, no_egeria, lab):
    from resource_explorer.surveyors.filesystem.hybrid_filesystem_surveyor import run_hybrid_filesystem_survey

    _fs(registry, tmp_path, lab=lab)
    if lab:
        with pytest.raises(lab_mode.LabNoEgeria):
            run_hybrid_filesystem_survey("lake", registry, force_egeria_publish=True)
        assert registry.list_filesystem_surveys("lake") == []      # refused before anything ran
    else:
        out = run_hybrid_filesystem_survey("lake", registry, force_egeria_publish=True)
        # past the lab check: the local survey ran and the (faked) publish was attempted or refused in its own words
        assert "total_files" in out and len(registry.list_filesystem_surveys("lake")) >= 1


@pytest.mark.parametrize("lab", [True, False])
def test_layer2_scheduled_adaptive_run_publishes_nothing_for_lab(registry, tmp_path, no_egeria, lab):
    """A Survey Definition run (force_egeria_publish not given) on a file system that names its Egeria: a lab one walks and
    publishes nothing; otherwise it publishes as today (the fake records the write)."""
    from resource_explorer.surveyors.filesystem import survey_definition_adapter as sda

    fs, _ = _fs(registry, tmp_path, lab=lab)
    out = sda._run_egeria_adaptive(fs, registry, step=None)
    assert out["status"] == "ok"
    assert (no_egeria.writes == []) is lab


def test_layer2_an_explicit_publish_on_a_lab_adaptive_run_is_refused_in_words(registry, tmp_path, no_egeria):
    from resource_explorer.surveyors.filesystem import survey_definition_adapter as sda

    fs, _ = _fs(registry, tmp_path, lab=True)
    out = sda._run_egeria_adaptive(fs, registry, step=None, force_egeria_publish=True)
    assert out["status"] == "error" and LAB in out["errors"][0]
    assert no_egeria.writes == []


@pytest.mark.parametrize("lab", [True, False])
def test_layer2_executor_publish_step(registry, tmp_path, no_egeria, lab):
    from resource_explorer.surveyors.filesystem import survey_definition_adapter as sda
    from resource_explorer.surveyors.survey_definition_executor import NothingToPublish

    fs, _ = _fs(registry, tmp_path, lab=lab)
    _row(registry, "re_only")
    if lab:
        with pytest.raises(NothingToPublish, match="Lab: RE-led only"):
            sda._publish(fs, [{"survey_data": {"total_files": 1}}], "2026-11-30T10:00:00+00:00", registry)
    else:
        with pytest.raises(RuntimeError, match="test fake"):
            sda._publish(fs, [{"survey_data": {"total_files": 1}}], "2026-11-30T10:00:00+00:00", registry)
    assert (no_egeria.writes == []) is lab


@pytest.mark.parametrize("lab", [True, False])
def test_layer2_native_survey_submit(registry, tmp_path, lab):
    """submit_native_survey for a lab file system raises before any port call (the port here is None)."""
    _fs(registry, tmp_path, lab=lab)
    _row(registry, "egeria_verified")
    if lab:
        with pytest.raises(lab_mode.LabNoEgeria, match="Egeria survey not sent"):
            nsr.submit_native_survey(registry, None, "filesystem", "lake", nsr.FOLDER_SURVEY_QN,
                                     technology_type="File System Directory", submitted_by="lab-tester")
    else:
        with pytest.raises(Exception) as caught:      # gets past the lab check, then has no port to call
            nsr.submit_native_survey(registry, None, "filesystem", "lake", nsr.FOLDER_SURVEY_QN,
                                     technology_type="File System Directory", submitted_by="lab-tester")
        assert not isinstance(caught.value, lab_mode.LabNoEgeria)


@pytest.mark.parametrize("lab", [True, False])
def test_layer2_register_with_egeria(registry, tmp_path, lab):
    from resource_explorer import catalog_and_survey as cas

    _fs(registry, tmp_path, lab=lab)
    if lab:
        with pytest.raises(lab_mode.LabNoEgeria, match="registration with Egeria not sent"):
            cas.register_with_egeria(registry, None, "filesystem", "lake", technology_type="File System Directory")
    else:
        with pytest.raises(Exception) as caught:
            cas.register_with_egeria(registry, None, "filesystem", "lake", technology_type="File System Directory")
        assert not isinstance(caught.value, lab_mode.LabNoEgeria)


@pytest.mark.parametrize("lab", [True, False])
def test_layer2_queued_writes_are_refused_at_drain(registry, tmp_path, lab):
    """Whatever queued it (a tag, a group, feedback, a documentation source), a write for a lab file system is never sent;
    a read-back row only reads."""
    from resource_explorer import egeria_outbox as eo

    _fs(registry, tmp_path, lab=lab)
    write = {"entity_type": "filesystem", "entity_slug": "lake", "element_kind": "tag_link"}
    read = {**write, "element_kind": eo.PUBLISH_READ_BACK}
    assert (LAB in eo._lab_refusal(registry, write)) is lab
    assert eo._lab_refusal(registry, read) == ""
    assert eo._lab_refusal(registry, {**write, "entity_type": "database"}) == ""


@pytest.mark.parametrize("lab", [True, False])
def test_layer2_the_single_publish_and_curation_and_feedback_entry_points(registry, tmp_path, lab, monkeypatch):
    from resource_explorer import curation_egeria, feedback_egeria, single_publish

    _fs(registry, tmp_path, lab=lab)
    if lab:
        assert LAB in single_publish.send_with_publish(registry, "filesystem", "lake", ASSET, "lab-tester")["skipped"]
        assert LAB in feedback_egeria.publish_my_feedback(registry, "filesystem", "lake", ASSET, "lab-tester")["refused"]
        with pytest.raises(lab_mode.LabNoEgeria):
            curation_egeria.retry_item(registry, "filesystem", "lake", "tag", "x", by="lab-tester")
    else:
        assert lab_mode.lab_words_for(registry, "filesystem", "lake", "x") == ""
    # sync_curation refuses before queueing when there is something to queue (a plan with one link to make)
    from types import SimpleNamespace

    enqueued = []
    monkeypatch.setattr(curation_egeria, "curation_plan", lambda *a, **k: {
        "items": [SimpleNamespace(action="link", cancel_ids=[], kind="tag", name="lab-tag", retry=False)],
        "element_guid": ASSET})
    monkeypatch.setattr(curation_egeria, "plan_as_dict", lambda plan: {})
    monkeypatch.setattr(curation_egeria, "_enqueue", lambda *a, **k: enqueued.append(a) or "row-1")
    out = curation_egeria.sync_curation(registry, "filesystem", "lake", by="lab-tester", asset_guid=ASSET,
                                        check_access=False, drain=False, display_names={})
    assert (LAB in out["refused"]) is lab
    assert (enqueued == []) is lab


@pytest.mark.parametrize("lab", [True, False])
def test_layer2_file_profiles_send_no_csv_to_egeria_for_lab(registry, tmp_path, monkeypatch, lab):
    """A walk Egeria led would send its .csv files to Egeria's CSV Survey Service; on a lab file system all are profiled
    here (the price says so)."""
    from resource_explorer.surveyors.filesystem import file_profiles as fp

    _fs(registry, tmp_path, lab=lab)
    files = [{"file_path": "a.csv", "size_bytes": 10}, {"file_path": "b.parquet", "size_bytes": 10}]
    monkeypatch.setattr(fp, "walk_data_files", lambda reg, slug: ({"led_by": "egeria", "run_id": "w1"}, files))
    price = fp.price(registry, "lake")
    assert price["egeria_files"] == (0 if lab else 1)


# ── Routes (Layer 2 at the press, and Layer 1 through the folder-survey press) ─────────────────────────────────────

@pytest.fixture
def api(registry, monkeypatch):
    from fastapi.testclient import TestClient

    from resource_explorer.auth import create_access_token
    from resource_explorer.web.app import app

    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **k: setattr(self, "__dict__", registry.__dict__) or None)
    from tests.zone_fakes import open_access

    open_access(monkeypatch, caller_if_none="lab-tester")
    headers = {"Authorization": "Bearer " + create_access_token(user_id="lab-tester", egeria_token="tok")}
    return TestClient(app, raise_server_exceptions=False), headers


ROUTES = [
    ("post", "/api/filesystems/lake/attach-root", None, "attach root folder"),
    ("post", "/api/filesystems/lake/folder-survey/publish", None, "walk"),
    ("post", "/api/filesystems/lake/walk-extensions/publish", None, "measures"),
    ("post", "/api/filesystems/lake/review/publish-data-classes", None, "data classes"),
    ("post", "/api/filesystems/lake/walk-extensions/publish-fingerprints", None, "fingerprints"),
    ("post", "/api/filesystems/lake/findings/request-action", {"step": "fs_activity", "finding": "fs_activity"},
     "request for action"),
    ("post", "/api/filesystems/lake/file-profiles/publish", None, "file profiles"),
    ("post", "/api/native-surveys/filesystem/lake/run", {"process_qualified_name": nsr.FOLDER_SURVEY_QN}, "Egeria survey"),
    ("post", "/api/native-surveys/filesystem/lake/register", {}, "registration with Egeria"),
]


@pytest.mark.usefixtures("signed_in_caller")
@pytest.mark.parametrize("method,path,body,what", ROUTES)
@pytest.mark.parametrize("lab", [True, False])
def test_routes_refuse_every_egeria_write_with_409_and_the_lab_words(api, registry, tmp_path, no_egeria, monkeypatch,
                                                                    method, path, body, what, lab):
    client, headers = api
    monkeypatch.setattr("resource_explorer.web.routes.native_surveys._port",
                        lambda: (_ for _ in ()).throw(RuntimeError("test fake: no port")))
    _fs(registry, tmp_path, lab=lab)
    _row(registry, "egeria_verified")
    r = getattr(client, method)(path, json=body or {}, headers=headers)
    detail = str((r.json() if r.headers.get("content-type", "").startswith("application/json") else {}).get("detail", ""))
    if lab:
        assert r.status_code == 409, r.text
        assert detail == f"{LAB} · {what} not sent"
    else:
        assert LAB not in detail
    assert no_egeria.writes == [] if lab else True


@pytest.mark.usefixtures("signed_in_caller")
@pytest.mark.parametrize("lab", [True, False])
def test_route_folder_survey_takes_the_re_walk_and_never_submits(api, registry, tmp_path, monkeypatch, lab):
    client, headers = api
    submitted = []
    monkeypatch.setattr(nsr, "submit_native_survey", lambda *a, **k: submitted.append(a) or {"state": "submitted"})
    monkeypatch.setattr("resource_explorer.web.routes.native_surveys._port", lambda: None)
    monkeypatch.setattr(nsr, "port_session", lambda port: __import__("contextlib").nullcontext(port))
    _, root = _fs(registry, tmp_path, lab=lab)
    (root / "a.csv").write_text("a,b\n1,2\n")
    _row(registry, "egeria_verified")
    r = client.post("/api/filesystems/lake/folder-survey", json={}, headers=headers)
    assert r.status_code == 200, r.text
    if lab:
        assert r.json()["led_by"] == "resource_explorer" and submitted == []
        assert r.json()["reach"]["state"] == file_reach.LAB
    else:
        assert r.json()["led_by"] == "egeria" and len(submitted) == 1


@pytest.mark.usefixtures("signed_in_caller")
def test_route_folder_survey_with_publish_walks_and_says_why_it_did_not_publish(api, registry, tmp_path, no_egeria):
    client, headers = api
    _, root = _fs(registry, tmp_path, lab=True)
    (root / "a.csv").write_text("a,b\n1,2\n")
    _row(registry, "egeria_verified")
    r = client.post("/api/filesystems/lake/folder-survey", json={"publish": True}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["published"] is False and r.json()["publish_refused"] == f"{LAB} · survey annotations not sent"
    assert no_egeria.writes == []


@pytest.mark.usefixtures("signed_in_caller")
@pytest.mark.parametrize("lab", [True, False])
def test_route_walk_beside_egeria_refuses_for_lab(api, registry, tmp_path, lab, monkeypatch):
    client, headers = api
    from resource_explorer.surveyors.filesystem import walk_extensions as we

    monkeypatch.setattr(we, "run_alongside_egeria", lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError("fake")))
    _fs(registry, tmp_path, lab=lab)
    _row(registry, "egeria_verified")
    r = client.post("/api/filesystems/lake/walk-extensions", json={}, headers=headers)
    if lab:
        assert r.status_code == 409 and "Resource Explorer leads" in r.json()["detail"]
    else:
        assert r.status_code == 422             # got past the lead check to the (faked) walk


@pytest.mark.usefixtures("signed_in_caller")
def test_a_wrapped_lab_refusal_still_answers_409(api, registry, tmp_path, monkeypatch):
    """A route that wraps the refusal in its own 500 (an `except Exception`) still answers 409 with the lab words."""
    client, headers = api
    _fs(registry, tmp_path, lab=False)
    from resource_explorer.web.routes import filesystems

    monkeypatch.setattr(filesystems, "_refuse_lab", lambda fs, what: None)     # skip the route's own early check
    registry.update_filesystem_details("lake", lab_no_egeria=True)
    r = client.post("/api/filesystems/lake/attach-root", headers=headers)
    assert r.status_code == 409 and r.json()["detail"] == f"{LAB} · attach root folder not sent"
    assert r.json()["refused_by"] == "lab"


# ── CLI ─────────────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("lab", [True, False])
def test_cli_survey_with_egeria_is_refused_for_lab(registry, tmp_path, monkeypatch, no_egeria, lab):
    from typer.testing import CliRunner

    from resource_explorer.cli.main import app as cli

    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **k: setattr(self, "__dict__", registry.__dict__) or None)
    monkeypatch.setattr("resource_explorer.cli.main._require_resource_write", lambda *a, **k: None)
    _fs(registry, tmp_path, lab=lab)
    result = CliRunner().invoke(cli, ["filesystem", "survey", "lake", "--egeria"])
    if lab:
        assert result.exit_code == 1 and "Lab: RE-led only" in result.output
        assert registry.list_filesystem_surveys("lake") == []
    else:
        assert "Lab: RE-led only" not in result.output
    assert (no_egeria.writes == []) if lab else True


# ── R2: setting the flag while an Egeria action runs ────────────────────────────────────────────────────────────────

@pytest.mark.usefixtures("signed_in_caller")
def test_r2_setting_lab_while_an_egeria_survey_runs_succeeds_and_says_so(api, registry, tmp_path):
    client, headers = api
    _fs(registry, tmp_path, lab=False)
    registry.record_native_survey_submission("filesystem", "lake", nsr.FOLDER_SURVEY_QN, "2026-11-30T10:00:00+00:00",
                                             engine_action_guid="ea-lab-1", submitted_by="lab-tester")
    r = client.patch("/api/filesystems/lake", json={"lab_no_egeria": True}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["lab_no_egeria"] is True
    assert r.json()["note"] == f"an Egeria action is still running ({nsr.FOLDER_SURVEY_QN}); cancel it from Survey & analyses"
    # nothing was cancelled: the run is still the newest, in flight
    assert registry.list_native_survey_runs("filesystem", "lake")[0]["engine_action_guid"] == "ea-lab-1"


@pytest.mark.usefixtures("signed_in_caller")
def test_r2_no_note_when_nothing_runs(api, registry, tmp_path):
    client, headers = api
    _fs(registry, tmp_path, lab=False)
    r = client.patch("/api/filesystems/lake", json={"lab_no_egeria": True}, headers=headers)
    assert r.status_code == 200 and r.json()["note"] == ""
