"""A survey's profiling step runs as whoever started the survey, never stores an empty profile over a good one, and never
says "ok" when it could not read the files; where Egeria's Folder Survey leads, the listing step is Egeria's, not an error;
and a database's Publish says "sign in again" when Egeria no longer takes the sign-in.

The registry is a temp sqlite one and the files are under tmp_path. The Egeria boundary is a fake bound to the real
port's signatures. Every name and token is invented.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import jwt
import pytest

sys.path.insert(0, str(Path(__file__).parent))

from fake_egeria_catalogue import FakeEgeria  # noqa: F401  (the `fake` fixture builds one)
from test_catalogue_commit import (  # noqa: F401  (fixtures and helpers, no tests)
    ME, _curation_access_reads, _zones, as_user, choose, client, fake, registry, view, world)
from test_file_profiles import LIMIT, _inspect, _port, _report, _schema, _states, _tree, _walk
from test_files2_reach_fork_folder_survey import _fs, _row
from test_survey_definition_executor_row_wording import _ok, _run as _run_survey

from resource_explorer import catalogue_commit as cc
from resource_explorer import catalogue_gateway as gw
from resource_explorer import presser_hold
from resource_explorer.egeria_clients import (
    CallerTokenExpired, Daemon, DaemonReason, EgeriaTokenRefused, NoCallerIdentity, acting_as)
from resource_explorer.registry import DatabaseEntity, ProjectRegistry
from resource_explorer.surveyors.database import survey_definition_adapter as db_adapter
from resource_explorer.surveyors.filesystem import file_profiles as fp
from resource_explorer.surveyors.filesystem import survey_definition_adapter as ad

PERSON = "person-one"


@pytest.fixture
def files(tmp_path):
    return ProjectRegistry(db_path=str(tmp_path / "files.db"))


@pytest.fixture
def pressed():
    """A survey run in the worker, pressed by a person whose session is held."""
    token = jwt.encode({"sub": PERSON, "exp": int(time.time() + 3600)}, "k", algorithm="HS256")
    presser_hold.hold("run-1", PERSON, token)
    with acting_as(Daemon(DaemonReason.RUN_QUEUE, requested_by=PERSON)), presser_hold.pressed_run("run-1", PERSON):
        yield token
    presser_hold.release("run-1")


def _answering(*, after=0, only=None):
    """A port whose Egeria gives each file's report from the `after`-th read on, or only for the files in `only`."""
    port, asked = _port(), {}

    def report_for(action):
        asked[action] = asked.get(action, 0) + 1
        ready = asked[action] > after and (only is None or action.removeprefix("action-asset-") in only)
        return f"rep-{action}" if ready else None

    port.report_guid_for_action.side_effect = report_for
    port.read_report.return_value = _report([_schema(["id"]), _inspect("id", {"1": 1, "2": 1})])
    return port


def _made_with(monkeypatch, port=None):
    """`make_port` recording the identity each port of the run was made with; no waiting between reads."""
    made, port = [], port or _answering()
    monkeypatch.setattr(fp, "make_port", lambda identity=None: (made.append(identity), port)[1])
    monkeypatch.setattr(fp, "EGERIA_POLL_SECONDS", 0)
    monkeypatch.setattr(fp, "EGERIA_QUIET_SECONDS", 0.2)
    return made


def _good(files, tmp_path):
    """A folder whose stored run holds Egeria's results for all four CSV files."""
    fs, root, run = _earlier(files, tmp_path)
    fp.read_back_egeria(fs, files, _answering())
    assert _states(files)[0]["a.csv"]["state"] == fp.MEASURED
    return fs, root, run


def _earlier(files, tmp_path, *, led_by="egeria"):
    """A folder with a good stored profile. Returns (file system, folder, the stored run's id)."""
    root = _tree(tmp_path)
    fs = _walk(files, root, led_by=led_by)
    fp.run_file_profiles(fs, files, port=_port(), limit=LIMIT)
    return fs, root, files.list_filesystem_file_column_runs("lake")[0]


# ── who the step runs as ─────────────────────────────────────────────────────────────────────────────────────────────

def test_a_pressed_surveys_profile_runs_as_the_person_who_pressed_it(files, tmp_path, monkeypatch, pressed):
    fs = _walk(files, _tree(tmp_path), led_by="egeria")
    made = _made_with(monkeypatch)
    out = ad._run_file_profiles(fs, files)
    assert {(i.kind, i.user_id, i.token) for i in made} == {("caller", PERSON, pressed)}   # the send and the read back
    assert out["egeria_half"] == fp.EGERIA_HALF_SUBMITTED and not out["could_not_read"]


def test_a_scheduled_surveys_profile_runs_as_the_job(files, tmp_path, monkeypatch):
    fs = _walk(files, _tree(tmp_path), led_by="egeria")
    made = _made_with(monkeypatch)
    with acting_as(Daemon(DaemonReason.SCHEDULER)):
        ad._run_file_profiles(fs, files)
    assert {(i.kind, i.reason) for i in made} == {("daemon", DaemonReason.SCHEDULER)}


def test_a_pressed_run_whose_session_ended_is_refused_and_never_runs_as_the_service_account(files, tmp_path, monkeypatch):
    fs, _, before = _earlier(files, tmp_path)
    made = _made_with(monkeypatch)
    with acting_as(Daemon(DaemonReason.RUN_QUEUE)), presser_hold.pressed_run("run-gone", PERSON):
        with pytest.raises(CallerTokenExpired, match="sign in again"):
            ad._run_file_profiles(fs, files)
    assert made == [] and files.list_filesystem_file_column_runs("lake")[0] == before


def test_with_nobody_at_all_the_step_is_refused_and_stores_nothing(files, tmp_path):
    fs = _walk(files, _tree(tmp_path), led_by="egeria")
    with pytest.raises(NoCallerIdentity):
        ad._run_file_profiles(fs, files)
    assert files.list_filesystem_file_column_runs("lake") == []


def test_a_folder_resource_explorer_reads_itself_needs_no_egeria_sign_in(files, tmp_path):
    fs = _walk(files, _tree(tmp_path), led_by="re")
    with presser_hold.pressed_run("run-gone", PERSON):
        out = ad._run_file_profiles(fs, files)
    assert out["egeria_half"] == fp.EGERIA_HALF_NONE and "files profiled" in out["words"]


# ── a good profile is never replaced by an empty one ─────────────────────────────────────────────────────────────────

def _not_listed(port):
    port.csv_survey_listed.return_value = False


def _check_fails(port):
    port.csv_survey_listed.side_effect = TimeoutError("timed out")


def _no_name(port):
    port.egeria_file_system_name.side_effect = fp.FileSystemNameUnknown("not attached")


def _all_refused(port):
    port.csv_asset_guid.side_effect = RuntimeError("refused")


@pytest.mark.parametrize("breaks, why", [
    (_not_listed, "not installed"), (_check_fails, "timed out"), (_no_name, "not attached"), (_all_refused, "refused")])
def test_when_egeria_takes_none_of_the_files_the_earlier_profile_is_kept(files, tmp_path, breaks, why):
    fs, _, before = _earlier(files, tmp_path)
    port = _port()
    breaks(port)
    with pytest.raises(fp.EarlierProfileKept, match=f"4 CSV files could not be profiled by Egeria: .*{why}.*the earlier profile was kept"):
        fp.run_file_profiles(fs, files, port=port, limit=LIMIT)
    assert files.list_filesystem_file_column_runs("lake") == [before]
    assert _states(files)[0]["a.csv"]["state"] == fp.SUBMITTED


def test_a_port_that_cannot_be_made_keeps_the_earlier_profile_and_says_why(files, tmp_path):
    fs, _, before = _earlier(files, tmp_path)

    def broken():
        raise TimeoutError("no answer")

    with pytest.raises(fp.EarlierProfileKept, match="no answer"):
        fp.run_file_profiles(fs, files, port_factory=broken, limit=LIMIT)
    assert files.list_filesystem_file_column_runs("lake") == [before]


def test_a_path_that_cannot_be_reached_keeps_the_earlier_profile_and_submits_nothing(files, tmp_path):
    fs, root, before = _earlier(files, tmp_path)
    root.rename(tmp_path / "gone")
    port = _port()
    with pytest.raises(fp.EarlierProfileKept, match="not reachable from here · the earlier profile was kept"):
        fp.run_file_profiles(fs, files, port=port, limit=LIMIT)
    assert files.list_filesystem_file_column_runs("lake") == [before]
    port.initiate.assert_not_called()


def test_one_file_refused_among_others_is_that_files_state_and_the_run_is_stored(files, tmp_path):
    fs, _, before = _earlier(files, tmp_path)
    port = _port()
    port.csv_asset_guid.side_effect = lambda fs, rel, path, name: f"asset-{rel}" if rel != "a.csv" else ""
    out = fp.run_file_profiles(fs, files, port=port, limit=LIMIT)
    assert out["egeria_half"] == fp.EGERIA_HALF_PARTIAL and out["could_not_read"] == ""
    assert files.list_filesystem_file_column_runs("lake")[0] != before


# ── the step waits for Egeria's results, because the next steps read the columns ─────────────────────────────────────

def _as_job():
    return acting_as(Daemon(DaemonReason.SCHEDULER))


def test_the_step_ends_with_egerias_results_in_place(files, tmp_path, monkeypatch):
    fs = _walk(files, _tree(tmp_path), led_by="egeria")
    _made_with(monkeypatch, _answering(after=2))
    with _as_job():
        out = ad._run_file_profiles(fs, files)
    assert "(4 by Egeria," in out["words"] and "without a result" not in out["words"]
    assert _states(files)[0]["a.csv"]["state"] == fp.MEASURED


def test_a_file_egeria_never_answers_for_is_said_beside_those_it_did(files, tmp_path, monkeypatch):
    fs = _walk(files, _tree(tmp_path), led_by="egeria")
    _made_with(monkeypatch, _answering(only={"a.csv", "b.csv"}))
    with _as_job():
        out = ad._run_file_profiles(fs, files)
    assert "(2 by Egeria," in out["words"] and out["words"].endswith("2 CSV files without a result from Egeria")


def test_when_egeria_answers_for_none_the_good_profile_is_the_newest_again(files, tmp_path, monkeypatch):
    fs, _, before = _good(files, tmp_path)
    _made_with(monkeypatch, _answering(only=set()))
    with _as_job(), pytest.raises(fp.EarlierProfileKept, match="4 CSV files without a result from Egeria · the earlier profile was kept"):
        ad._run_file_profiles(fs, files)
    assert files.list_filesystem_file_column_runs("lake") == [before]
    assert _states(files)[0]["a.csv"]["state"] == fp.MEASURED


def test_reports_with_no_columns_do_not_replace_a_good_profile(files, tmp_path, monkeypatch):
    fs, _, before = _good(files, tmp_path)
    port = _answering()
    port.read_report.return_value = _report([])
    _made_with(monkeypatch, port)
    with _as_job(), pytest.raises(fp.EarlierProfileKept, match="hold no column profile · the earlier profile was kept"):
        ad._run_file_profiles(fs, files)
    assert files.list_filesystem_file_column_runs("lake") == [before]


def test_with_nothing_earlier_an_unanswered_run_is_an_error_and_can_still_be_read_later(files, tmp_path, monkeypatch):
    fs = _walk(files, _tree(tmp_path), led_by="egeria")
    _made_with(monkeypatch, _answering(only=set()))
    with _as_job(), pytest.raises(fp.EgeriaResultsMissing, match="4 CSV files without a result from Egeria"):
        ad._run_file_profiles(fs, files)
    assert fp.read_back_egeria(fs, files, _answering())["read"] == 4


def test_a_stage_surveys_profile_waits_and_a_press_of_its_own_does_not():
    from resource_explorer import filesystem_press
    from resource_explorer.web.routes import filesystems as routes

    assert isinstance(filesystem_press._request_for("profile", {"in_a_chain": True}), routes.ProfileInAChain)
    assert filesystem_press._request_for("profile", {}) is None
    summary = {"run_id": "r", "egeria_half": fp.EGERIA_HALF_SUBMITTED}
    with patch.object(routes, "ProjectRegistry"), patch("resource_explorer.web.routes.curate.require_resource_write"), \
         patch.object(fp, "run_file_profiles", return_value=summary), patch.object(fp, "profiles_view", return_value={}), \
         patch.object(fp, "finish_egeria_half", return_value="") as wait:
        routes.run_filesystem_file_profiles.__wrapped__("lake", routes.QueuedPress())
        wait.assert_not_called()
        routes.run_filesystem_file_profiles.__wrapped__("lake", routes.ProfileInAChain())
        wait.assert_called_once()


def test_the_chain_marks_its_profile_step():
    from resource_explorer import filesystem_chain, filesystem_press

    with patch.object(filesystem_press, "_open_activity", return_value="row"), \
         patch.object(filesystem_press, "run", return_value=MagicMock(state="succeeded")) as run:
        registry = MagicMock()
        registry.get_activity.return_value = {"status": "ok"}
        target = {"slug": "lake", "presser": PERSON}
        filesystem_chain._run_press(registry, target, {"press": "profile", "label": "Profile data files"}, None, PERSON)
        filesystem_chain._run_press(registry, target, {"press": "match-classes", "label": "Match"}, None, PERSON)
    assert [c.args[0].get("in_a_chain") for c in run.call_args_list] == [True, None]


# ── "ok" is never said over files that could not be read ─────────────────────────────────────────────────────────────

def test_a_first_run_that_could_not_read_its_files_is_stored_but_the_step_is_an_error(files, tmp_path, monkeypatch):
    fs = _walk(files, _tree(tmp_path), led_by="egeria")
    port = _port()
    _check_fails(port)
    _made_with(monkeypatch, port)
    with acting_as(Daemon(DaemonReason.SCHEDULER)), pytest.raises(ad.FileProfilesNotRead, match="4 CSV files could not be profiled"):
        ad._run_file_profiles(fs, files)
    assert _states(files)[0]["d.parquet"]["state"] == fp.MEASURED        # what it could read is kept


def test_the_run_route_answers_409_with_the_words_and_keeps_the_profile():
    from resource_explorer.web.routes import filesystems as routes

    kept = fp.EarlierProfileKept("1 CSV file could not be profiled by Egeria: x · the earlier profile was kept")
    with patch.object(routes, "ProjectRegistry"), patch("resource_explorer.web.routes.curate.require_resource_write"), \
         patch.object(fp, "run_file_profiles", side_effect=kept), pytest.raises(routes.HTTPException) as err:
        routes.run_filesystem_file_profiles.__wrapped__("lake", routes.QueuedPress())
    assert err.value.status_code == 409 and "the earlier profile was kept" in err.value.detail


# ── where Egeria's Folder Survey leads ───────────────────────────────────────────────────────────────────────────────

def test_the_listing_step_is_egerias_and_the_survey_ends_without_an_error(files, tmp_path, monkeypatch):
    monkeypatch.setattr("resource_explorer.workflows.curate.person_write_refusal", lambda *_a: "")   # not about zones
    _fs(files, tmp_path)
    _row(files, "egeria_verified")
    fs = files.get_filesystem("lake")
    result, (status, summary) = _run_survey({"list": lambda *_a, **_k: ad._inventory_step(fs, files), "b": _ok})
    step = result["steps"][0]
    assert result["errors"] == [] and status == "ok"
    assert step["status"] == "skipped_by_design" and step["detail"].startswith("Egeria does this step")
    assert summary == "Def: 2 steps: 1 ran, 1 done by Egeria"
    assert files.list_filesystem_surveys("lake") == []


def test_a_folder_nobody_can_read_is_still_an_error(files, tmp_path):
    _fs(files, tmp_path)
    _row(files, "nobody_can_read", re_why="not a folder on this server")
    with pytest.raises(ad.FolderSurveyNotRunHere, match="neither Egeria nor Resource Explorer"):
        ad._inventory_step(files.get_filesystem("lake"), files)


def test_the_filesystem_adapter_uses_the_step_that_says_so():
    from resource_explorer.surveyors.survey_definition_executor import get_adapter

    assert get_adapter("filesystem").re_analysis_steps["filesystem_inventory"] is ad._inventory_step


# ── databases ────────────────────────────────────────────────────────────────────────────────────────────────────────

def _connection():
    from resource_explorer.surveyors.database.connection import NO_CAPABILITIES

    conn = MagicMock(capabilities=NO_CAPABILITIES)
    conn.get_schema_info.return_value = {"schemas": []}
    conn.get_statistics.return_value = {}
    conn.get_database_owner.return_value = {}
    return conn


@pytest.mark.parametrize("run, step, module", [
    (db_adapter._run_postgres_column_profile, "run_column_profile", "column_profile_step"),
    (db_adapter._run_postgres_nested_columns, "run_nested_columns", "nested_columns_step")])
def test_a_database_profile_that_could_not_be_made_is_an_error_never_ok(files, run, step, module):
    db = DatabaseEntity(slug="shop", display_name="Shop", db_type="postgresql", host="localhost", port=5432, database_name="shop")
    files.register_database(db)
    conn = _connection()
    kwargs = {"read_egeria_catalog": False} if step == "run_column_profile" else {}
    with patch("resource_explorer.surveyors.database.database_surveyor.database_connection") as opened, \
         patch(f"resource_explorer.surveyors.database.{module}.{step}", side_effect=RuntimeError("permission denied")):
        opened.return_value.__enter__.return_value = conn
        with pytest.raises(db_adapter.ProfileNotMade, match="permission denied"):
            run(db, files, **kwargs)


def test_a_database_run_that_read_no_column_stores_no_profile(files):
    from resource_explorer.surveyors.database.database_surveyor import COLUMN_PROFILE_FAILED, DatabaseSurveyor

    db = DatabaseEntity(slug="shop", display_name="Shop", db_type="postgresql", host="localhost", port=5432, database_name="shop")
    files.register_database(db)
    conn = _connection()
    unread = {"column_profile_rows": [{"column_name": "id"}], "annotations": ["x"], "matches": [],
              "counts": {"sampled": 0, "errored": 3}, "first_error": "permission denied"}
    with patch("resource_explorer.surveyors.database.database_surveyor.database_connection") as opened, \
         patch("resource_explorer.surveyors.database.column_profile_step.run_column_profile", return_value=unread):
        opened.return_value.__enter__.return_value = conn
        result = DatabaseSurveyor(db, {}, files).survey(steps=["column_profile"])
    assert result["errors"][-1] == f"{COLUMN_PROFILE_FAILED}: no column could be read: permission denied"
    assert not result["column_profile"] and "column_sample_rows" not in result


# ── a database's Publish after the sign-in stopped being good ────────────────────────────────────────────────────────

@pytest.mark.usefixtures("signed_in_caller")
@pytest.mark.parametrize("read", ["schema_elements", "read_element"])
@pytest.mark.parametrize("refusal", [EgeriaTokenRefused, CallerTokenExpired])
def test_publish_says_sign_in_again_when_egeria_no_longer_takes_the_sign_in(world, fake, monkeypatch, read, refusal):
    choose(world, "sales", "catalogue")

    def refused(*_a, **_k):
        raise gw.GatewayError("could not read") from refusal()

    monkeypatch.setattr(fake, read, refused)
    with pytest.raises(refusal, match="sign in again"):
        cc.build_preview(world["registry"], "db", view(world), fake)
    with pytest.raises(refusal, match="sign in again"):
        cc.start_commit(world["registry"], "db", ME, gateway=fake)
