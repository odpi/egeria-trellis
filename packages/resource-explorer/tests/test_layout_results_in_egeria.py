"""Resource Explorer's own layout result in Egeria, for a folder Egeria can't survey: what goes, what never does, and why."""
from __future__ import annotations

import json
from unittest.mock import create_autospec

import pytest

from resource_explorer import file_reach, layout_result
from resource_explorer import layout_profile_choice as lpc
from resource_explorer import layout_publish as lp
from resource_explorer import layout_result_record as record
from resource_explorer import publish_table as pt
from resource_explorer.registry import FileSystemEntity, ProjectRegistry
from tests.test_files_survey_report_publish import _walk

SLUG, PROFILE = "campaigns", "cae-sweep"
LOC = "fs_layout_conformance/fs_layout_conformance"
SECRET = "campaign=2026-01-wing/dp=001_pressure=1.0_cup=0.8_fric=0.1/my_password_store/x.bin"


@pytest.fixture
def step_installed(tmp_path, monkeypatch):
    from resource_explorer.surveyors import survey_step_host
    from tests.library_step_install import _entries

    for entry in reversed(_entries(tmp_path, ["fs_layout_conformance"])):
        monkeypatch.syspath_prepend(entry)
    survey_step_host.refresh("filesystem")
    yield
    monkeypatch.undo()
    survey_step_host.refresh("filesystem")


@pytest.fixture
def world(step_installed, tmp_path, monkeypatch):
    """A walked and checked folder with real problems, one of them inside a secret-looking folder."""
    from resource_explorer.workflows.analysis import run_filesystem_analysis

    monkeypatch.setattr("resource_explorer.lab_mode.is_lab", lambda fs, registry=None: False)
    registry = ProjectRegistry(db_path=str(tmp_path / "l.db"))
    root = tmp_path / "campaigns"
    for p in ("campaign=2026-01-wing/_campaign_manifest.json", "campaign=2026-01-wing/_directory_schema.json",
              "campaign=2026-01-wing/dp=001_pressure=1.0_cup=0.8_fric=0.1/kpis.json", "campaign=2026-01-wing/dp=002_pressure=1.0_cup=0.8_fric=0.1/odd.tmp",
              "campaign=2026-01-wing/copy_of_dp/kpis.json", SECRET):
        (root / p).parent.mkdir(parents=True, exist_ok=True)
        (root / p).write_text("x")
    registry.register_filesystem(FileSystemEntity(slug=SLUG, display_name=SLUG, local_mount_point=str(root), egeria_asset_guid="fs-1"))
    fs = registry.get_filesystem(SLUG)
    lpc.save(registry, SLUG, [PROFILE], author="erin")

    class World:
        def __init__(self):
            self.registry, self.fs, self.root = registry, fs, root
            self.walk()

        def reach(self, state, **kw):
            fork = file_reach.ForkState(state=state, sentence=f"the {state} sentence", **kw)
            monkeypatch.setattr("resource_explorer.file_reach.fork_for", lambda registry, fs: fork)

        def walk(self):
            self.sd = _walk(registry, fs)
            self.sd["surveyed_by"] = {"surveyor": file_reach.SURVEYOR_RE, "reach": {"state": "re_only"}}     # as the walk's own route records it
            with registry._conn() as conn:
                conn.execute("DELETE FROM filesystem_surveys WHERE surveyed_at = ?", (self.sd["surveyed_at"],))
            registry.add_filesystem_survey(SLUG, self.sd["surveyed_at"], self.sd)

        def check(self):
            done = run_filesystem_analysis(SLUG, "fs_layout_conformance", registry=registry)
            assert done.status == "ok", done.error

        def row(self):
            return next(r for r in pt.build_rows(registry, "filesystem", SLUG, ask=False)["rows"] if r["locator"] == LOC)

        def choose(self, choice):
            return pt.save_choice(registry, "filesystem", SLUG, analysis_id="fs_layout_conformance", measure="fs_layout_conformance",
                                  choice=choice, author="erin")

        def sent(self):
            got = pt.annotations_for(registry, SLUG, "filesystem")
            assert got["state"] != "not_read" and not got["not_built"], got["not_built"]
            return [a for a in got["annotations"] if a.annotation_type_name == record.ANNOTATION_TYPE_NAME]

    w = World()
    w.reach(file_reach.RE_ONLY)
    w.check()
    return w


def _body(a) -> str:
    """Everything of one annotation that would go over the wire."""
    from resource_explorer.surveyors.annotation_props import build_annotation_body

    return json.dumps(build_annotation_body(a, f"Annotation::FileSystem::{SLUG}::2026-12-23T10:00:00::{a.check_name}", "r-1"))


# ── the three choices ──

def test_untouched_it_sends_a_summary_with_no_file_name_in_any_field(world):
    row = world.row()
    assert row["default"]["choice"] == layout_result.SUMMARY_CHOICE and row["goes"] is True
    assert [c["label"] for c in row["choices"]] == ["Summary", "Findings with paths", "Keep in RE"]
    (a,) = world.sent()
    assert "violations" not in a.json_properties and a.json_properties["detail"] == "summary"
    assert a.json_properties["violationCount"] > 0 and 0 <= a.conformance_score < 100
    wire = _body(a)
    for part in ("campaign=2026-01-wing", "copy_of_dp", "odd.tmp", "dp=001", "my_password_store", "kpis.json"):
        assert part not in wire, part


def test_findings_name_their_paths_and_withhold_a_secret_looking_name_anywhere_in_a_path(world):
    row = world.choose("paths")
    assert row["goes"] is True and row["choice"]["by"] == "erin"
    (a,) = world.sent()
    listed = a.json_properties["violations"]
    assert len(listed) == a.json_properties["violationCount"] <= record.MAX_PATHS
    paths = [v["offendingPath"] for v in listed]
    with world.registry._conn() as conn:
        kept = json.loads(conn.execute("SELECT record_json FROM layout_findings_runs").fetchone()["record_json"])["findings"]
    assert len(kept) > len(listed), "the parts it recognised are kept too, and a part is not a problem"
    assert any("copy_of_dp" in p for p in paths)
    assert "my_password_store" not in _body(a)
    # a folder with a secret-looking name, above a file whose own name is plain
    v = record.violation({"path": "a/my_password_store/plain.txt", "kind": "structure", "status": "unexpected", "rule_id": "R"})
    assert v == {"violationType": "UNEXPECTED", "offendingPath": record.WITHHELD_PATH, "ruleId": "R"}


def test_s3_storage_sends_the_same_result(world):
    world.reach(file_reach.REMOTE)
    assert world.row()["goes"] is True
    (a,) = world.sent()
    assert a.json_properties["cannotSurveyReason"] == "remote" and "violations" not in a.json_properties


def test_keep_sends_nothing(world):
    assert world.choose("keep")["goes"] is False and world.sent() == []


def test_paths_is_no_choice_for_any_other_row(world):
    with pytest.raises(pt.ChoiceRefused, match="paths"):
        pt.save_choice(world.registry, "filesystem", SLUG, analysis_id="filesystem_inventory", measure="files", choice="paths", author="erin")


def test_the_choice_lasts_across_walks(world):
    world.choose("paths")
    world.walk()
    world.check()
    assert world.row()["choice"]["choice"] == "paths" and world.sent()[0].json_properties["detail"] == "paths"


# ── what the record never says ──

def test_it_is_never_taken_for_egerias_own_check_or_a_proposal(world):
    world.choose("paths")
    (a,) = world.sent()
    from resource_explorer.surveyors.annotation_props import build_annotation_body

    props = build_annotation_body(a, "Annotation::FileSystem::x::2026-12-23T10:00:00::c", "r")["properties"]
    assert props["class"] == "DirectoryStructureAnnotationProperties"
    assert props["annotationType"] == "Resource Explorer Layout Check" != "Directory Layout Conformance"
    assert "proposedTemplate" not in props and props["conformanceScore"] == a.conformance_score


def test_a_repeated_check_of_the_same_folder_is_the_same_record(world):
    """No time in the compared properties, and a subject without the version, so Egeria can say nothing changed."""
    (one,) = world.sent()
    world.walk()
    world.check()
    (two,) = world.sent()
    assert json.dumps(one.json_properties) == json.dumps(two.json_properties)
    assert one.check_name == two.check_name == f"layout_check:{PROFILE}" and one.measurement_time != two.measurement_time
    assert two.measurement_scope == record.WHOLE_FOLDER


def test_a_private_layouts_name_is_in_no_field(world, monkeypatch):
    real = lp.prepare
    def private(pid, **k):
        prep = real(pid, **k)
        prep.profile_zones = ["team-zone"]
        return prep
    monkeypatch.setattr(lp, "prepare", private)
    world.choose("paths")
    (a,) = world.sent()
    wire = _body(a)
    assert PROFILE not in wire and "ruleId" not in wire and "expectedPattern" not in wire
    assert a.json_properties["layoutPrivate"] is True and record.PRIVATE_LAYOUT in a.summary
    assert world.sent()[0].check_name == a.check_name, "the same random id each time"
    assert layout_result._private_id(world.registry, SLUG, "another") not in a.check_name


# ── what is not sent, and why ──

@pytest.mark.parametrize("state, words", [
    (file_reach.EGERIA, layout_result.EGERIA_SURVEYS_WORDS), (file_reach.EXPECTED, layout_result.EGERIA_EXPECTED_WORDS),
    (file_reach.CONNECTION_BROKEN, layout_result.CONNECTION_BROKEN_WORDS), (file_reach.MOUNTS_UNKNOWN, layout_result.SET_MAPPING_WORDS),
    (file_reach.NOT_CHECKED, layout_result.CHECK_REACH_WORDS), (file_reach.UNDECIDED, layout_result.CHECK_REACH_WORDS),
    (file_reach.REMOTE_UNREACHABLE, layout_result.STORAGE_UNREACHABLE_WORDS),
    (file_reach.NOBODY, "the nobody sentence"), (file_reach.LAB, None), (file_reach.LAB_UNREADABLE, None)])
def test_no_other_reach_sends_a_layout_result(world, state, words):
    world.reach(state)
    row = world.row()
    assert row["goes"] is False and row["publishable"] is False and "choices" not in row and row["why_not"]
    assert words is None or row["why_not"] == words
    assert world.sent() == []


def test_a_check_of_another_walk_is_not_sent_with_this_one(world):
    old = world.sd["walk_extensions"]["run_id"]
    world.walk()
    row = world.row()
    assert row["goes"] is False and row["why_not"] == layout_result.OTHER_WALK_WORDS and world.sent() == []
    # and the walk being published decides, not the newest one
    assert any(a.annotation_type_name == record.ANNOTATION_TYPE_NAME
               for a in pt.annotations_for(world.registry, SLUG, "filesystem", walk_run=old)["annotations"])


def test_findings_that_were_not_kept_leave_the_summary_and_hold_the_paths(world):
    with world.registry._conn() as conn:
        conn.execute("DELETE FROM layout_findings_runs")
    assert world.row()["goes"] is True and len(world.sent()) == 1
    row = world.choose("paths")
    assert row["goes"] is False and row["why_not"] == layout_result.NOT_KEPT_WORDS and row["choices"], "still changeable"
    assert world.sent() == []


def test_too_many_findings_send_the_summary_and_say_so(world):
    with world.registry._conn() as conn:
        for r in conn.execute("SELECT id, record_json FROM layout_findings_runs").fetchall():
            rec = json.loads(r["record_json"])
            rec.update(findings=None, too_many=120_000)
            conn.execute("UPDATE layout_findings_runs SET record_json = ? WHERE id = ?", (json.dumps(rec), r["id"]))
    row = world.choose("paths")
    assert row["goes"] is True and record.TOO_MANY_WORDS in row["choice_note"]
    (a,) = world.sent()
    assert "violations" not in a.json_properties and a.json_properties["violationsNotListed"] == record.TOO_MANY_WORDS


def test_no_score_is_never_a_zero():
    with pytest.raises(ValueError):
        record.annotation({"profile_id": "x", "score": None}, detail="summary", findings=None, too_many=False, cannot_survey="re_only",
                          as_of="", root_path="/x")
    p = record.annotation({"profile_id": "x", "score": 1.0, "findings_total": 0, "checked": 3, "conformant": 3}, detail="paths",
                          findings=[], too_many=False, cannot_survey="re_only", as_of="", root_path="/x")
    assert p.conformance_score == 100 and p.json_properties["violations"] == [], "an empty list is not a missing one"


def test_the_three_scope_sentences_are_fixed():
    """The Portal compares them word for word, and says a folder conforms only for the first."""
    assert (record.WHOLE_FOLDER, record.WALKED_PART, record.SCOPE_NOT_RECORDED) == (
        "the whole folder", "the walked part only: the walk was capped", "not recorded whether the whole folder was walked")
    for scope in (record.WHOLE_FOLDER, record.WALKED_PART, record.SCOPE_NOT_RECORDED):
        a = record.annotation({"profile_id": "x", "score": 1.0, "checked": 3, "conformant": 3}, detail="summary", findings=None,
                              too_many=False, cannot_survey="re_only", as_of="", root_path="/x", scope=scope)
        assert json.loads(_body(a))["properties"]["measurementScope"] == scope


def test_at_most_a_hundred_paths_with_the_true_total():
    found = [{"path": f"f{i}", "kind": "structure", "status": "unexpected"} for i in range(250)]
    a = record.annotation({"profile_id": "x", "score": 0.5, "findings_total": 250, "checked": 500, "conformant": 250}, detail="paths",
                          findings=found, too_many=False, cannot_survey="re_only", as_of="", root_path="/x")
    assert len(a.json_properties["violations"]) == 100 and a.json_properties["violationCount"] == 250


# ── through the real publisher, with an Egeria that keeps one annotation per type and subject ──

class FakeEgeria:
    def __init__(self):
        self.held: dict[str, dict] = {}
        self.updates = 0
        self.made = 0

    def create_annotation(self, body, **_k):
        props = body["properties"]
        for guid, there in self.held.items():
            if (there["annotationType"], there["annotationSubject"]) == (props["annotationType"], props["annotationSubject"]):
                self.held[guid] = {**there, **{k: v for k, v in props.items() if k != "qualifiedName"}}
                return guid
        guid = f"a{self.made}"                 # as in Egeria, a GUID is never used twice
        self.made += 1
        self.held[guid] = dict(props)
        return guid

    def update_annotation(self, guid, body):
        assert body["mergeUpdate"] is True and "qualifiedName" not in body["properties"]
        self.updates += 1
        self.held[guid] = {**self.held[guid], **body["properties"]}

    def layout_guid(self):
        (guid,) = [g for g, p in self.held.items() if p["annotationType"] == record.ANNOTATION_TYPE_NAME]
        return guid

    def layouts(self):
        return [p for p in self.held.values() if p["annotationType"] == record.ANNOTATION_TYPE_NAME]


@pytest.fixture
def publisher(world):
    from pyegeria import AssetMaker

    from resource_explorer.surveyors.filesystem.egeria_filesystem_surveyor import EgeriaFileSystemSurveyor

    eg = FakeEgeria()
    names: dict[str, str] = {}
    maker = create_autospec(AssetMaker, instance=True, spec_set=True)

    def create(body):
        names[body["properties"]["qualifiedName"]] = f"r{len(names)}"
        return names[body["properties"]["qualifiedName"]]
    maker.create_asset.side_effect = create
    maker.get_asset_by_guid.side_effect = lambda guid, **k: {"elementHeader": {"guid": guid, "type": {"typeName": "SurveyReport"}},
                                                             "properties": {"qualifiedName": "q"}}

    class Real(EgeriaFileSystemSurveyor):
        def __init__(self):
            super().__init__()
            self.connect = lambda: None
            self._asset_maker, self._discovery = maker, eg

        def _find_element_guid(self, name, **k):
            return names.get(name) or next((g for g, p in eg.held.items() if p["qualifiedName"] == name), "")

        def _report_annotations(self, report_guid):
            return [{"qualified_name": p["qualifiedName"], "guid": g, "annotation_type": p["annotationType"],
                     "annotation_subject": p["annotationSubject"], "conformance_score": p.get("conformanceScore"),
                     "json_properties": json.loads(p.get("jsonProperties") or "{}")} for g, p in eg.held.items()]

    def press():
        declared = pt.annotations_for(world.registry, SLUG, "filesystem")
        out = Real().publish_step_annotations(world.fs, world.sd, world.registry, declared_measures=declared)
        pt.record_proofs(world.registry, SLUG, out["declared_measures"]["sent"], report_guid=out["report_guid"], entity_type="filesystem")
        return out
    return eg, press


def test_paths_then_summary_for_the_same_walk_leaves_one_result_with_no_path(world, publisher):
    eg, press = publisher
    world.choose("paths")
    first = press()
    assert "copy_of_dp" in json.dumps(eg.layouts())
    assert pt.pending_for_report(world.registry, SLUG, first["report_guid"]) == []
    row = world.choose("publish")
    assert row["choice_note"] == layout_result.ONE_RESULT_WORDS
    assert pt.pending_for_report(world.registry, SLUG, first["report_guid"]) == [f"{LOC}#{PROFILE}"], "Publish is offered again"
    second = press()
    (only,) = eg.layouts()
    assert "copy_of_dp" not in json.dumps(only) and "violations" not in json.loads(only["jsonProperties"])
    assert second["report_guid"] == first["report_guid"] and second["nothing_new"] is False and eg.updates == 1
    assert pt.pending_for_report(world.registry, SLUG, first["report_guid"]) == []
    assert world.choose("publish")["choice_note"] == layout_result.PATHS_IN_HISTORY_WORDS, "said once the summary is read back"
    assert press()["nothing_new"] is True and eg.updates == 1
    world.choose("paths")
    press()
    assert world.choose("paths")["choice_note"] == layout_result.ONE_RESULT_WORDS, "the current result lists them again"
    assert "copy_of_dp" in json.dumps(eg.layouts()) and len(eg.layouts()) == 1
    assert world.choose("keep")["choice_note"] == layout_result.KEEP_AFTER_WORDS


def test_after_a_permanent_removal_the_new_result_has_no_paths_in_its_history(world, publisher):
    """The guide's order: Summary, the result removed for good, Publish."""
    eg, press = publisher
    world.choose("paths")
    press()
    world.choose("publish")
    press()
    assert world.choose("publish")["choice_note"] == layout_result.PATHS_IN_HISTORY_WORDS
    old = eg.layout_guid()
    del eg.held[old]
    press()
    new = eg.layout_guid()
    assert new != old and "copy_of_dp" not in json.dumps(eg.layouts())
    assert world.choose("publish")["choice_note"] == layout_result.ONE_RESULT_WORDS


def test_a_new_layout_version_with_the_same_score_waits_to_be_published(world, publisher, monkeypatch):
    eg, press = publisher
    guid = press()["report_guid"]
    assert pt.pending_for_report(world.registry, SLUG, guid) == []
    real = layout_result.plan

    def newer(*a, **k):
        p = real(*a, **k)
        p.sends = [({**b, "version": "9.9.9"}, f, t) for b, f, t in p.sends]
        return p
    monkeypatch.setattr(layout_result, "plan", newer)
    assert pt.pending_for_report(world.registry, SLUG, guid) == [f"{LOC}#{PROFILE}"]
    press()
    (only,) = eg.layouts()
    assert json.loads(only["jsonProperties"])["layoutVersion"] == "9.9.9"
    assert pt.pending_for_report(world.registry, SLUG, guid) == []


def test_an_update_egeria_does_not_take_is_never_said_to_be_there(world, publisher, monkeypatch):
    eg, press = publisher
    world.choose("paths")
    press()
    world.choose("publish")
    monkeypatch.setattr(eg, "update_annotation", lambda guid, body: None)      # answers, and changes nothing
    out = press()
    mine = [s for s in out["declared_measures"]["sent"] if s["analysis_id"] == "fs_layout_conformance"]
    assert mine and not mine[0]["guid"]
    assert world.row()["published"]["state"] == "not_read_back"
    assert pt.pending_for_report(world.registry, SLUG, out["report_guid"])


def test_an_egeria_without_the_type_refuses_only_this_result(world, publisher, monkeypatch):
    """The type came with Egeria 6.4. An older one refuses it: the rest of the report lands, and the row does not claim it."""
    eg, press = publisher
    real = eg.create_annotation

    def older(body, **k):
        if body["properties"]["class"] == "DirectoryStructureAnnotationProperties":
            raise RuntimeError("400: unknown class")
        return real(body, **k)
    monkeypatch.setattr(eg, "create_annotation", older)
    out = press()
    assert eg.layouts() == [] and len(eg.held) > 0
    states = {s["analysis_id"]: bool(s["guid"]) for s in out["declared_measures"]["sent"]}
    assert states.pop("fs_layout_conformance") is False and states and all(states.values())
    assert world.row()["published"]["state"] == "not_read_back"


def test_a_new_walk_updates_the_same_result(world, publisher):
    eg, press = publisher
    press()
    world.walk()
    world.check()
    press()
    assert len(eg.layouts()) == 1


def test_the_row_sent_to_the_browser_holds_no_path(world):
    world.choose("paths")
    assert "copy_of_dp" not in json.dumps(world.row(), default=str)


@pytest.mark.parametrize("ids, private, said", [
    ([], False, ""),
    (["RQ-s"], False, "1 rule couldn't be checked: RQ-s"),
    (["RQ-s", "AO-s-run"], False, "2 rules couldn't be checked: RQ-s, AO-s-run"),
    ([f"RQ-{i}" for i in range(7)], False, "7 rules couldn't be checked: RQ-0, RQ-1, RQ-2, RQ-3, RQ-4 and 2 more"),
    (["RQ-s"], True, "1 rule couldn't be checked"),
])
def test_the_summary_says_beside_the_score_which_rules_were_not_checked(ids, private, said):
    block = {"profile_id": "x", "score": 1.0, "findings_total": 0, "checked": 3, "conformant": 3}
    send = lambda b: record.annotation(b, detail="summary", findings=None, too_many=False, cannot_survey="re_only", as_of="t",  # noqa: E731
                                       root_path="/r", private_id="private-1" if private else "")
    a = send({**block, "uncheckable_rules": [{"rule_id": i, "kind": "required", "patterns": ["PG-s"], "names": ["s"]} for i in ids]})
    plain = send(block)
    assert a.json_properties == plain.json_properties, "said in the summary only"
    if said:
        assert f"0 problems · {said} · " in a.summary
        assert not private or "RQ-s" not in f"{a}"
    else:
        assert a.summary == plain.summary and "couldn't be checked" not in a.summary
