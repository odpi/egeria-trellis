"""odpi/egeria #9499, interim (2026-12-06): what RE publishes to an Egeria that reuses report annotations.

#9499 (38ae6032) anchors an annotation added to a survey report to the element the report describes, not to the
anchorGUID RE sends (AnnotationHandler.createOrReuseAnnotation, lines 191-240), and reuses a matching annotation of
the described element.

* `RE_ANNOTATION_ANCHOR_RULE`: unset (or anything but "report") is that platform; "report" is one built before it.
* A private investigation's findings are held on that platform: the publish raises `PrivateAwaitsAnchorRule` (a
  `PrivateAwaitsOwner`, so every caller records it as waiting) before anything is written, for the owner too, and
  the outbox drain leaves a private finding pending. A public resource publishes as before.
* A finding with `described_element_guid` is sent as a NewAnnotationRequestBody with `describedElementGUID`, through
  pyegeria's `described_element_guid` argument (pyegeria 6.3.8). An earlier pyegeria cannot send it: the key is left
  out and the body sent as before.
"""
from __future__ import annotations

import logging

import pytest

from resource_explorer import private_publish as pp
from resource_explorer.surveyors.annotation_props import (
    build_annotation_body, create_annotation_in_egeria, pyegeria_sends_described_element,
)
from resource_explorer.surveyors.survey_report import Annotation, AnnotationType
from tests.test_publisher_private_zones_e2e import (  # noqa: F401  (world is a fixture)
    OWNER, _of, _publisher, _result, _signed_in, world,
)

REPORT = "SurveyReport-2b1c0b7e-0d1f-4c55-9a6e-1f0f3e1a5c11"
COLUMN = "RelationalColumn-6a8f1d22-5c3e-4b8e-9d17-0c2a4b6e8f90"


def _finding(**kw):
    return Annotation(annotation_type=AnnotationType.CLASSIFICATION, summary="a finding",
                      analysis_step="repo_language", **kw)


# ── the setting ─────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.anchor_rule_default
def test_unset_is_the_described_element_rule():
    assert pp.annotation_anchor_rule() == pp.ANCHOR_RULE_DESCRIBED_ELEMENT


@pytest.mark.anchor_rule_default
@pytest.mark.parametrize("value, rule", [("report", "report"), (" Report ", "report"),
                                         ("described-element", "described-element"),
                                         ("reprot", "described-element"), ("", "described-element")])
def test_only_report_is_the_report_rule(monkeypatch, value, rule):
    monkeypatch.setenv(pp.ANCHOR_RULE_ENV, value)
    assert pp.annotation_anchor_rule() == rule


# ── the hold ────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.anchor_rule_default
def test_a_private_resource_is_held_and_a_public_one_is_not():
    with pytest.raises(pp.PrivateAwaitsAnchorRule) as held:
        pp.require_private_findings_publishable("repo", "r", OWNER)
    assert isinstance(held.value, pp.PrivateAwaitsOwner)
    assert "nothing was written" in str(held.value) and "RE_ANNOTATION_ANCHOR_RULE=report" in str(held.value)
    pp.require_private_findings_publishable("repo", "r", "")


def test_the_report_rule_lets_a_private_resource_through():
    pp.require_private_findings_publishable("repo", "r", OWNER)


@pytest.mark.anchor_rule_default
def test_the_wait_is_recorded_once_under_its_own_marker(monkeypatch):
    written = []

    class Registry:
        def list_activity(self, **kw):
            return [{"detail": d} for d in written]

    import resource_explorer.activity_logger as al

    monkeypatch.setattr(al, "log_catalog", lambda registry, **kw: written.append(kw["detail"]))
    exc = pp.PrivateAwaitsAnchorRule("repo", "r", OWNER)
    assert pp.record_waiting(Registry(), exc, run_key="run-1", source="bulk")
    assert not pp.record_waiting(Registry(), exc, run_key="run-1", source="bulk")
    assert written == [f"awaits-anchor-rule · {OWNER} · bulk · run-1"]


@pytest.mark.anchor_rule_default
def test_the_owners_own_publish_writes_nothing(world):
    store, reg = world
    with _signed_in(OWNER), pytest.raises(pp.PrivateAwaitsAnchorRule):
        _publisher(reg).publish(_result(), defer_drain=False)
    assert store.elements == {}, f"something was written: {sorted(e['kind'] for e in store.elements.values())}"


def test_the_owners_own_publish_goes_ahead_under_the_report_rule(world):
    store, reg = world
    with _signed_in(OWNER):
        _publisher(reg).publish(_result(), defer_drain=False)
    assert len(_of(store, "Annotation")) == 2


@pytest.mark.anchor_rule_default
def test_the_drain_leaves_a_private_finding_pending_for_its_owner(monkeypatch):
    from resource_explorer import egeria_outbox as eo

    monkeypatch.setattr(pp, "resolve_private_owner", lambda registry, kind, slug: OWNER)
    owner = type("Caller", (), {"kind": "caller", "user_id": OWNER})()
    row = {"element_kind": "annotation", "entity_type": "repo", "entity_slug": "r"}
    with pytest.raises(eo.OutboxAwaitsOwner) as waits:
        eo._private_findings_await_owner(object(), row, owner)
    assert "would not stay creator-only" in str(waits.value)
    monkeypatch.setenv(pp.ANCHOR_RULE_ENV, "report")
    eo._private_findings_await_owner(object(), row, owner)


# ── the described element ───────────────────────────────────────────────────────────────────────────────────

def test_a_finding_with_a_described_element_builds_an_annotation_request_body():
    body = build_annotation_body(_finding(described_element_guid=COLUMN), "qn", REPORT)
    assert body["class"] == "NewAnnotationRequestBody" and body["describedElementGUID"] == COLUMN
    assert body["parentGUID"] == REPORT and body["parentRelationshipTypeName"] == "ReportedAnnotation"


def test_a_finding_without_one_builds_the_body_as_before():
    body = build_annotation_body(_finding(), "qn", REPORT)
    assert body["class"] == "NewElementRequestBody" and "describedElementGUID" not in body


class _NewPyegeria:
    def __init__(self):
        self.calls = []

    def create_annotation(self, body, described_element_guid=None):
        self.calls.append((body, described_element_guid))
        return "Annotation-1"


class _OldPyegeria:
    def __init__(self):
        self.calls = []

    def create_annotation(self, body):
        self.calls.append(body)
        return "Annotation-1"


def test_a_pyegeria_that_takes_the_argument_is_given_it():
    discovery = _NewPyegeria()
    body = build_annotation_body(_finding(described_element_guid=COLUMN), "qn", REPORT)
    assert create_annotation_in_egeria(discovery, body) == "Annotation-1"
    [(sent, described)] = discovery.calls
    assert described == COLUMN
    assert "describedElementGUID" not in sent and sent["class"] == "NewElementRequestBody"


def test_an_older_pyegeria_sends_the_body_as_before_and_says_so(caplog):
    discovery = _OldPyegeria()
    body = build_annotation_body(_finding(described_element_guid=COLUMN), "qn", REPORT)
    with caplog.at_level(logging.WARNING):
        create_annotation_in_egeria(discovery, body)
    [sent] = discovery.calls
    assert "describedElementGUID" not in sent and sent["class"] == "NewElementRequestBody"
    assert "needs 6.3.8 or later" in caplog.text


def test_a_body_without_a_described_element_is_passed_through_untouched():
    discovery = _OldPyegeria()
    body = build_annotation_body(_finding(), "qn", REPORT)
    create_annotation_in_egeria(discovery, body)
    assert discovery.calls == [body]


def test_the_installed_pyegeria_is_read_by_its_signature():
    from pyegeria.omvs.data_discovery import DataDiscovery

    import inspect

    takes = "described_element_guid" in inspect.signature(DataDiscovery.create_annotation).parameters
    assert pyegeria_sends_described_element(DataDiscovery) is takes
