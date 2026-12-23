"""RE layout L5's press and routes: "Compare with Egeria" reads only what Resource Explorer holds, walks the folder,
keeps the newest result per (file system, profile), and writes nothing to Egeria.

Egeria's side is RE's stored copy of a survey report (the registry's annotation read, faked here by report GUID); every
Egeria client and the layout gateway are tripwires, and the access check's fake records only reads. Trees and names are
SYNTHETIC: the public conformance suite's trees, as in test_layout_compare."""
from __future__ import annotations

import re

import pytest

from resource_explorer import file_reach
from resource_explorer import layout_compare as lc
from resource_explorer import layout_compare_run as lcr
from resource_explorer import layout_publish as lp
from resource_explorer.registry import LAYOUT_COMPARISONS_DDL, FileSystemEntity, ProjectRegistry
from tests.test_layout_compare import build_tree, conformance_row, fingerprint_row, violation_rows

SLUG = "trial-fs"
PROFILE = "cae-sweep"
CASE = "cae-sweep-faulty"
BASE = f"/api/filesystems/{SLUG}"
REPORT, OLD_REPORT = "report-new-1", "report-old-1"


@pytest.fixture
def tree(tmp_path):
    return build_tree(CASE, tmp_path / "tree", tmp_path / "outside")


@pytest.fixture
def registry(tmp_path, tree):
    r = ProjectRegistry(db_path=str(tmp_path / "l5.db"))
    r.register_filesystem(FileSystemEntity(slug=SLUG, display_name="Trial", local_mount_point=str(tree),
                                           egeria_asset_guid="folder-guid-1"))
    return r


@pytest.fixture
def layout_qn():
    return lp.prepare(PROFILE).layout_qn


@pytest.fixture
def no_egeria(monkeypatch):
    """Every way to Egeria is a tripwire: building a client, or the layout gateway (a publish's way in)."""
    import pyegeria

    calls: list = []

    def boom(*a, **k):
        calls.append(a)
        raise AssertionError("an Egeria client was built by the comparison")

    monkeypatch.setattr("resource_explorer.egeria_clients.egeria_client", boom)
    monkeypatch.setattr(lp, "egeria_gateway", boom)
    for name in ("MetadataExpert", "EgeriaTech", "SchemaMaker", "GovernanceOfficer", "AssetMaker"):
        monkeypatch.setattr(pyegeria, name, boom, raising=False)
    return calls


class Stored:
    """RE's stored survey reports: annotation rows by report GUID, the newest report, and every GUID read."""

    def __init__(self, monkeypatch, registry, reports: dict, newest: str | None, at="2026-12-11T01:00:00+00:00"):
        self.reports, self.read = reports, []
        monkeypatch.setattr("resource_explorer.folder_survey_view.newest_egeria_report",
                            lambda reg, slug: {"at": at, "report_guid": newest, "published": True} if newest else None)

        def query(guid):
            self.read.append(guid)
            return list(self.reports.get(guid, []))

        monkeypatch.setattr(registry, "query_native_survey_annotations", query)


def _report(layout_qn: str, fp: str, *, with_fingerprint=True) -> list[dict]:
    rows = violation_rows(CASE, new_shape=True) + [conformance_row(CASE, layout_qn=layout_qn)]
    return rows + ([fingerprint_row(fp)] if with_fingerprint else [])


def _choose_and_publish(registry, *, publish=True):
    from resource_explorer import layout_profile_choice as lpc

    lpc.save(registry, SLUG, [PROFILE], author="l5-tester")
    if publish:
        lp.record(registry, SLUG, PROFILE, lp.RECORD_PUBLISHED, author="l5-tester")


@pytest.fixture
def reach_egeria(monkeypatch):
    monkeypatch.setattr(file_reach, "fork_for", lambda registry, fs: file_reach.ForkState(state=file_reach.EGERIA))


@pytest.fixture
def api(registry, monkeypatch):
    from fastapi.testclient import TestClient

    from resource_explorer.auth import create_access_token
    from resource_explorer.web.app import app
    from tests.zone_fakes import open_access

    monkeypatch.setattr("resource_explorer.registry.ProjectRegistry.__init__",
                        lambda self, db_path=None, **k: setattr(self, "__dict__", registry.__dict__) or None)
    access = open_access(monkeypatch, caller_if_none="l5-tester")
    headers = {"Authorization": "Bearer " + create_access_token(user_id="l5-tester", egeria_token="tok")}
    return TestClient(app), headers, access


# ── the press, through the route ─────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.usefixtures("signed_in_caller", "reach_egeria")
def test_the_press_compares_keeps_the_result_and_writes_nothing_to_egeria(api, registry, tree, layout_qn, no_egeria,
                                                                           monkeypatch):
    client, headers, access = api
    _choose_and_publish(registry)
    fp = lc.walk(str(tree)).fingerprint
    stored = Stored(monkeypatch, registry, {REPORT: _report(layout_qn, fp)}, REPORT)
    r = client.post(f"{BASE}/layout-compare", headers=headers, json={"profile_id": PROFILE})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["state"] == lc.COMPARED
    assert body["counts"] == {"agree": 3, "known_gap": None, "disagreement": 0, "caught_elsewhere": None,
                              "egeria_only": 0}, "no kept RE check: not a count"
    assert body["egeria_fingerprint"] == body["re_fingerprint"] == fp
    assert body["layout_qualified_name"] == layout_qn and body["report_guid"] == REPORT
    assert stored.read == [REPORT]
    assert no_egeria == [], "no Egeria client was built"
    assert {c[0] for c in access.calls} <= {"element", "control"}, "the access check only reads"

    got = client.get(f"{BASE}/layout-compare").json()["profiles"]
    assert len(got) == 1 and got[0]["stored"] is True and got[0]["state"] == lc.COMPARED
    assert got[0]["compared_at"] and got[0]["counts"]["agree"] == 3
    assert stored.read == [REPORT], "the card's read never reads a report again, nor walks"


@pytest.mark.usefixtures("signed_in_caller", "reach_egeria")
def test_the_fingerprint_comes_from_the_compared_report_only(api, registry, tree, layout_qn, no_egeria, monkeypatch):
    """Reviewer's Step 0 condition: a fingerprint on another report (an older survey, or one run without layout
    analysis) is never borrowed. The newest report has the findings and no fingerprint: not comparable."""
    client, headers, _ = api
    _choose_and_publish(registry)
    fp = lc.walk(str(tree)).fingerprint
    stored = Stored(monkeypatch, registry, {REPORT: _report(layout_qn, fp, with_fingerprint=False),
                                            OLD_REPORT: [fingerprint_row(fp)]}, REPORT)
    body = client.post(f"{BASE}/layout-compare", headers=headers, json={"profile_id": PROFILE}).json()
    assert body["state"] == lc.NO_FINGERPRINT and body["egeria_fingerprint"] == ""
    assert body["result"]["words"] == lc.STATE_WORDS[lc.NO_FINGERPRINT]
    assert stored.read == [REPORT]


@pytest.mark.usefixtures("signed_in_caller", "reach_egeria")
def test_a_changed_folder_keeps_both_fingerprints(api, registry, tree, layout_qn, no_egeria, monkeypatch):
    client, headers, _ = api
    _choose_and_publish(registry)
    Stored(monkeypatch, registry, {REPORT: _report(layout_qn, "e" * 64)}, REPORT)
    body = client.post(f"{BASE}/layout-compare", headers=headers, json={"profile_id": PROFILE}).json()
    assert body["state"] == lc.CHANGED
    assert body["egeria_fingerprint"] == "e" * 64 and body["re_fingerprint"] == lc.walk(str(tree)).fingerprint


@pytest.mark.usefixtures("signed_in_caller", "reach_egeria")
def test_absence_is_stored_in_its_own_words_never_as_zero(api, registry, layout_qn, no_egeria, monkeypatch):
    client, headers, _ = api
    _choose_and_publish(registry, publish=False)
    stored = Stored(monkeypatch, registry, {REPORT: _report(layout_qn, "f" * 64)}, REPORT)
    body = client.post(f"{BASE}/layout-compare", headers=headers, json={"profile_id": PROFILE}).json()
    assert body["state"] == lc.NOT_PUBLISHED and body["counts"] == {}
    assert body["result"]["words"] == lc.STATE_WORDS[lc.NOT_PUBLISHED] and stored.read == []
    lp.record(registry, SLUG, PROFILE, lp.RECORD_PUBLISHED, author="l5-tester")
    Stored(monkeypatch, registry, {}, None)
    body = client.post(f"{BASE}/layout-compare", headers=headers, json={"profile_id": PROFILE}).json()
    assert body["state"] == lc.NO_SURVEY


@pytest.mark.usefixtures("signed_in_caller", "reach_egeria")
def test_two_layout_checks_none_for_this_layout_is_its_own_state(api, registry, layout_qn, no_egeria, monkeypatch):
    client, headers, _ = api
    _choose_and_publish(registry)
    rows = [conformance_row(CASE, guid="a", layout_qn="Example::other::1"),
            conformance_row(CASE, guid="b", layout_qn="Example::other::2"), fingerprint_row("f" * 64)]
    Stored(monkeypatch, registry, {REPORT: rows}, REPORT)
    body = client.post(f"{BASE}/layout-compare", headers=headers, json={"profile_id": PROFILE}).json()
    assert body["state"] == lc.TWO_LAYOUT_CHECKS and "1 layout rule (" in body["result"]["words"]
    assert "survey again" not in body["result"]["words"] and len(body["result"]["rules"]) == 1, "one rule, named once"


@pytest.mark.usefixtures("signed_in_caller", "reach_egeria")
def test_of_two_rules_on_the_folder_the_published_one_is_compared_with_the_checks_own_score(
        api, registry, tree, layout_qn, no_egeria, monkeypatch):
    """Egeria #9507: a second rule on the folder no longer stops the comparison. RE's own kept check rides along with
    its score, and the Known gap count is not blended into either score."""
    client, headers, _ = api
    _choose_and_publish(registry)
    prep = lp.prepare(PROFILE)
    rule_qn = prep.rule_qn("enforced", [])
    ours = conformance_row(CASE, layout_qn=layout_qn)
    ours["detail"]["json_properties"]["rule"] = ours["detail"]["annotation_subject"] = rule_qn
    trial = conformance_row(CASE, guid="trial", layout_qn="trial-Nested-Readme-Layout")
    trial["detail"]["json_properties"]["rule"] = trial["detail"]["annotation_subject"] = "trial-Nested-Readme-Rule"
    rows = violation_rows(CASE, new_shape=True) + [trial, ours, fingerprint_row(lc.walk(str(tree)).fingerprint)]
    Stored(monkeypatch, registry, {REPORT: rows}, REPORT)
    registry.record_layout_findings_run(SLUG, "run-1", [{
        "profile_id": PROFILE, "state": "checked", "findings_count": 0,
        "record": {"findings": [], "check": {"score": 52 / 57, "checked": 57, "conformant": 52, "findings_total": 5}}}])
    body = client.post(f"{BASE}/layout-compare", headers=headers, json={"profile_id": PROFILE}).json()
    assert body["state"] == lc.COMPARED
    assert body["result"]["re_check"]["check"] == {"percent": 91, "findings_total": 5, "checked": 57, "conformant": 52}
    assert set(body["result"]["scores"]) == {"egeria", "resource_explorer_parity"}


@pytest.mark.usefixtures("signed_in_caller", "reach_egeria")
def test_refusals_and_the_not_compared_yet_read(api, registry, no_egeria):
    client, headers, _ = api
    _choose_and_publish(registry)
    assert client.post(f"{BASE}/layout-compare", headers=headers, json={"profile_id": "fea-sweep"}).status_code == 400
    assert client.post("/api/filesystems/nope/layout-compare", headers=headers,
                       json={"profile_id": PROFILE}).status_code == 404
    assert client.get("/api/filesystems/nope/layout-compare").status_code == 404
    (row,) = client.get(f"{BASE}/layout-compare").json()["profiles"]
    prerequisite = row.pop("prerequisite")
    assert row == {"profile_id": PROFILE, "stored": False, "state": "not_compared_yet",
                   "words": "Not compared yet: press Compare with Egeria"}
    # Published, Egeria leads, and no Egeria survey since: Compare's input is missing, and the read says so
    # (step_prerequisites, test_layout_compare_prerequisite).
    from resource_explorer import step_prerequisites as sp

    assert prerequisite["why"] == sp.SURVEY_BEFORE_PUBLISH_WORDS
    assert registry.layout_comparisons(SLUG) == []


# ── the store ────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_a_second_comparison_replaces_the_first(registry):
    base = {"compared_at": "2026-12-11T01:00:00+00:00", "state": "changed", "counts_json": {}, "result_json": {"a": 1}}
    registry.record_layout_comparison(SLUG, PROFILE, base)
    registry.record_layout_comparison(SLUG, PROFILE, {**base, "compared_at": "2026-12-11T02:00:00+00:00",
                                                      "state": "compared", "counts_json": {"agree": 3}})
    (row,) = registry.layout_comparisons(SLUG)
    assert row["state"] == "compared" and row["compared_at"].startswith("2026-12-11T02")
    assert row["counts"] == {"agree": 3} and row["result"] == {"a": 1}


def test_the_ddl_holds_no_token_the_postgres_translator_rewrites():
    for ddl in LAYOUT_COMPARISONS_DDL:
        assert "?" not in ddl and not re.search(r":[A-Za-z_]", ddl) and "--" not in ddl


# ── the queue: no held session ───────────────────────────────────────────────────────────────────────────────────────
def test_the_press_is_queued_without_a_held_session():
    from resource_explorer import filesystem_press as fp
    from resource_explorer.web.routes import filesystems as r

    assert "layout-compare" in fp.WHAT and "layout-compare" not in fp.NEEDS_SESSION
    assert fp._route_function("layout-compare") is r.queued_layout_compare
    req = fp._request_for("layout-compare", {"slug": SLUG, "press": "layout-compare", "profile_id": PROFILE})
    assert isinstance(req, r.LayoutCompareBody) and req.profile_id == PROFILE
    assert fp.label({"press": "layout-compare", "profile_id": PROFILE}) == f"Compare layout with Egeria ({PROFILE})"


def test_the_run_module_calls_no_egeria_client():
    from pathlib import Path

    src = Path(lcr.__file__).read_text(encoding="utf-8")
    for client in ("pyegeria.omvs", "SchemaMaker", "GovernanceOfficer", "MetadataExpert", "AssetMaker", "EgeriaTech",
                   "egeria_gateway", "egeria_client"):
        assert client not in src


@pytest.mark.usefixtures("signed_in_caller", "reach_egeria")
def test_with_no_kept_re_check_the_known_gap_is_not_a_count(api, registry, tree, layout_qn, no_egeria, monkeypatch):
    client, headers, _ = api
    _choose_and_publish(registry)
    Stored(monkeypatch, registry, {REPORT: _report(layout_qn, lc.walk(str(tree)).fingerprint)}, REPORT)
    body = client.post(f"{BASE}/layout-compare", headers=headers, json={"profile_id": PROFILE}).json()
    assert body["state"] == lc.COMPARED and body["counts"]["known_gap"] is None
    assert body["result"]["re_check"] == {"state": lc.RE_NO_RUN, "run_id": "", "words": lc.RE_NOT_RUN_WORDS}
    (row,) = client.get(f"{BASE}/layout-compare").json()["profiles"]
    assert row["counts"]["known_gap"] is None
    assert lcr.outcome_words(body)[1] == f"{PROFILE}: 3 agree · {lc.RE_NOT_RUN_WORDS} · 0 disagreement"


@pytest.mark.usefixtures("signed_in_caller", "reach_egeria")
def test_a_kept_re_check_gives_the_count_and_its_run(api, registry, tree, layout_qn, no_egeria, monkeypatch):
    client, headers, _ = api
    _choose_and_publish(registry)
    run = "2026-12-11T00:30:00+00:00"
    registry.record_layout_findings_run(SLUG, run, [{"profile_id": PROFILE, "state": "checked", "record": {"findings": [
        {"finding_id": "g1", "path": "campaign=x/dp_1", "kind": "directory", "status": "duplicate", "rule_id": "PG-dp"}]}}])
    Stored(monkeypatch, registry, {REPORT: _report(layout_qn, lc.walk(str(tree)).fingerprint)}, REPORT)
    body = client.post(f"{BASE}/layout-compare", headers=headers, json={"profile_id": PROFILE}).json()
    assert body["counts"]["known_gap"] == 1 and body["result"]["known_gap"][0]["gap"] == 13
    assert body["result"]["re_check"] == {"state": lc.RE_CHECKED, "run_id": run, "words": ""}


@pytest.mark.usefixtures("signed_in_caller", "reach_egeria")
def test_a_specification_survey_is_compared_with_the_full_check_and_kept(api, registry, tree, no_egeria, monkeypatch):
    client, headers, _ = api
    _choose_and_publish(registry)
    prep = lp.prepare(PROFILE)
    row = conformance_row(CASE, layout_qn="")
    props = row["detail"]["json_properties"]
    props.pop("layoutStandard", None)
    props.update(layoutSpecification=prep.specification_qn, uncheckedCount=0)
    Stored(monkeypatch, registry, {REPORT: [row, fingerprint_row(lc.walk(str(tree)).fingerprint)]}, REPORT)
    r = client.post(f"{BASE}/layout-compare", headers=headers, json={"profile_id": PROFILE})
    assert r.status_code == 200, r.text
    (kept,) = client.get(f"{BASE}/layout-compare").json()["profiles"]
    result = kept["result"]
    assert kept["state"] == lc.COMPARED and result["layout_model"] == "specification"
    assert result["layout_specification"] == prep.specification_qn and result["counts"]["agree"] == 3
    # Egeria's saved result is of the older layout, which has no conditional requirement: the specification has these two,
    # so nothing in its own list explains them away.
    assert [(d["only"], d["resource_explorer"]["rule_id"]) for d in result["disagreement"]] == [
        ("resource_explorer", "RQ-dp-kpis"), ("resource_explorer", "RQ-dp-deck")]
