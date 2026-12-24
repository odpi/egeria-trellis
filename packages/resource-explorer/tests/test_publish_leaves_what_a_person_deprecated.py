"""Publish leaves alone what a person deprecated in Egeria: a data class on a column and a quality rule, both for a database.
Resource Explorer brings back only what it withdrew itself, and never withdraws a link somebody else made. The stand-ins for
Egeria are the ones of the two suites this extends."""
from __future__ import annotations

import pytest

from resource_explorer import db_review
from resource_explorer.surveyors.database.quality import egeria_rules as er
from resource_explorer.surveyors.database.quality import run_checks
from tests import test_dva_db_data_value_assignment as dc
from tests import test_quality_q5_data_quality_rule as qr

KEY, SLUG = dc.EMAIL_KEY, dc.SLUG
LINK_WORDS = "Someone withdrew this link in Egeria, so it is left alone. To use it again, change it in Egeria."
RULE_WORDS = "Someone withdrew this rule in Egeria, so it is left alone. To use it again, change it in Egeria."


# ── a data class on a column ────────────────────────────────────────────────────────────────────────────────────

class Match:
    """One proposed match, its verdicts and its publishes, over one stand-in Egeria."""

    def __init__(self, registry, monkeypatch):
        self.registry, self.monkeypatch = registry, monkeypatch
        self.egeria = dc.FakeExpert()
        self.designer = dc.FakeDesigner(self.egeria)

    def say(self, verdict):
        db_review.save_verdict(self.registry, SLUG, key=KEY, verdict=verdict, author="ann")

    def publish(self, **kw):
        proof, _, _ = dc._send(self.monkeypatch, self.registry, self.egeria, self.designer, **kw)
        return proof, dc._by_key(proof).get(KEY)

    def link(self):
        (guid, rel), = self.egeria.rels.items()
        return guid, rel["props"]

    def words(self):
        return next(i for i in db_review.build_review(self.registry, SLUG)["items"] if i["key"] == KEY)["egeria"]


@pytest.fixture
def match(tmp_path, monkeypatch):
    return Match(dc.registry.__wrapped__(tmp_path), monkeypatch)


def test_a_link_a_person_deprecated_is_left_alone_however_often_it_is_published(match):
    match.say("confirm")
    match.publish()
    match.link()[1]["assignmentStatus"] = "DEPRECATED"          # a person, in Egeria
    for _ in range(2):
        proof, row = match.publish()
        assert row["state"] == "left_alone" and match.link()[1]["assignmentStatus"] == "DEPRECATED"
        assert (proof["left_alone"], proof["validated"], proof["failed"], proof["updated"]) == (1, 0, 0, 0)
        assert db_review.step_outcome(proof) == ("skipped", "1 left alone: withdrawn by someone in Egeria")
        assert match.words() == LINK_WORDS
        assert db_review.waiting(match.registry, SLUG) == 0, "not \"1 to publish\" for ever"
        match.say("confirm")                                    # confirming again does not override it
    assert match.egeria.writes() == []

    match.link()[1]["assignmentStatus"] = "VALIDATED"            # the person changes their mind, in Egeria
    assert match.publish()[1]["state"] == "validated" and match.words() == "assigned in Egeria (validated)"


@pytest.mark.parametrize("status", ["DEPRECATED", "OBSOLETE"])
def test_a_withdrawn_link_somebody_else_made_is_left_alone_too(match, status):
    match.egeria.add("col-email", "dc-email", {"assignmentStatus": status, "steward": "erin"})
    match.say("confirm")
    assert match.publish()[1]["state"] == "left_alone"
    assert match.egeria.writes() == [] and match.designer.links == []


@pytest.mark.parametrize("status", ["DISCOVERED", "PROPOSED", "IMPORTED"])
def test_a_link_nobody_withdrew_still_becomes_valid(match, status):
    match.egeria.add("col-email", "dc-email", {"assignmentStatus": "DEPRECATED"}, created="2025-01-01T00:00:00")
    later = match.egeria.add("col-email", "dc-email", {"assignmentStatus": status})
    match.say("confirm")
    assert match.publish()[1]["outcome"] == "updated to validated"
    assert match.egeria.rels[later]["props"]["assignmentStatus"] == "VALIDATED"


def test_a_link_resource_explorer_withdrew_comes_back_when_confirmed_again(match):
    match.say("confirm")
    match.publish()
    match.say("reject")
    assert match.publish()[1]["outcome"] == "deprecated"
    match.say("confirm")
    match.publish(lookup_fails=True)                            # a Publish that got nowhere does not lose who withdrew it
    match.publish(columns={})
    assert match.publish()[1]["outcome"] == "updated to validated"
    assert match.link()[1]["assignmentStatus"] == "VALIDATED"


def test_a_link_a_person_deprecated_before_the_reject_is_theirs(match):
    match.say("confirm")
    match.publish()
    match.link()[1]["assignmentStatus"] = "DEPRECATED"
    match.say("reject")
    assert match.publish()[1]["outcome"] == "already deprecated"
    match.say("confirm")
    assert match.publish()[1]["state"] == "left_alone"


def test_what_is_left_alone_stays_so_while_egeria_cannot_be_asked(match):
    match.say("confirm")
    match.publish()
    match.link()[1]["assignmentStatus"] = "DEPRECATED"
    match.publish()
    match.publish(lookup_fails=True)
    assert match.words() == LINK_WORDS and db_review.waiting(match.registry, SLUG) == 0


@pytest.mark.parametrize("older", [False, True])
def test_rejecting_does_not_withdraw_a_link_somebody_else_made(match, older):
    match.egeria.add("col-email", "dc-email", {"assignmentStatus": "VALIDATED", "steward": "erin", "method": "by hand"})
    match.say("confirm")
    assert match.publish()[1]["outcome"] == "already assigned"
    if older:                                                   # published before this was recorded: Egeria is asked
        real = db_review.sent_state
        match.monkeypatch.setattr(db_review, "sent_state", lambda *a: {
            k: {x: y for x, y in v.items() if x != "ours"} for k, v in real(*a).items()})
    match.say("reject")
    assert db_review.waiting(match.registry, SLUG) == (1 if older else 0)
    proof, row = match.publish()
    if older:
        assert row["state"] == "others_link" and proof["failed"] == 0
        assert db_review.step_outcome(proof) == ("skipped", "1 left alone: linked by someone else in Egeria")
        assert db_review.waiting(match.registry, SLUG) == 0
    assert match.words() == "Someone else linked it in Egeria, so it is left alone"
    assert match.egeria.writes() == [] and match.link()[1]["assignmentStatus"] == "VALIDATED"


@pytest.mark.parametrize("shown", [True, False])
def test_the_first_publish_finds_the_link_egeria_gave_no_id_for(match, shown):
    """Egeria makes the link and answers without its id: that is not a failure, unless the link is not there."""
    real = match.designer.link_data_value_assignment
    match.designer.link_data_value_assignment = lambda *a: real(*a) and None if shown else None
    match.say("confirm")
    row = match.publish()[1]
    if shown:
        assert (row["state"], row["outcome"], row["relationship_guid"]) == ("validated", "assigned", match.link()[0])
    else:
        assert row["state"] == "failed" and row["why"] == "the link was sent, but Egeria does not show it"


@pytest.mark.parametrize("status", ["DISCOVERED", "PROPOSED", "IMPORTED"])
def test_rejecting_puts_a_link_somebody_else_proposed_back_as_it_was(match, status):
    guid = match.egeria.add("col-email", "dc-email", {"assignmentStatus": status, "steward": "erin"})
    match.say("confirm")
    assert match.publish()[1]["outcome"] == "updated to validated"
    match.publish()                                             # "already assigned" does not lose what it was
    match.publish(lookup_fails=True)
    match.publish(columns={})
    assert match.publish()[1]["outcome"] == "already assigned"
    match.say("reject")
    assert match.words() == f"goes back to '{status.lower()}' in Egeria on the next Publish"
    assert db_review.waiting(match.registry, SLUG) == 1
    proof, row = match.publish()
    assert row["state"] == "put_back" and match.link() == (guid, {"assignmentStatus": status, "steward": "erin"})
    assert (proof["updated"], proof["deprecated"], proof["left_alone"], proof["failed"]) == (1, 0, 0, 0)
    assert db_review.step_outcome(proof) == ("done", "1 put back as it was: linked by someone else in Egeria")
    assert match.words() == f"back to '{status.lower()}' in Egeria" and db_review.waiting(match.registry, SLUG) == 0
    match.say("confirm")                                        # and round again
    assert match.publish()[1]["outcome"] == "updated to validated"
    match.say("reject")
    assert match.publish()[1]["state"] == "put_back"


@pytest.mark.parametrize("now, state", [("PROPOSED", "others_link"), ("DEPRECATED", "deprecated"), ("OBSOLETE", "deprecated")])
def test_somebody_elses_link_changed_since_our_confirm_is_left_alone_on_a_reject(match, now, state):
    match.egeria.add("col-email", "dc-email", {"assignmentStatus": "DISCOVERED", "steward": "erin"})
    match.say("confirm")
    match.publish()
    match.link()[1]["assignmentStatus"] = now
    match.say("reject")
    assert match.publish()[1]["state"] == state
    assert len(match.egeria.writes()) == 1 and match.link()[1]["assignmentStatus"] == now, "only our confirm wrote"


def test_a_failed_publish_that_did_land_does_not_lose_what_the_link_was(match):
    match.egeria.add("col-email", "dc-email", {"assignmentStatus": "PROPOSED", "steward": "erin"})
    match.say("confirm")
    match.egeria.update_mode = "replace"                        # the write lands, and its read-back does not match
    assert match.publish()[1]["state"] == "failed"
    match.egeria.update_mode = "merge"
    assert match.link()[1]["assignmentStatus"] == "VALIDATED"
    match.say("reject")
    assert match.publish()[1]["state"] == "put_back" and match.link()[1]["assignmentStatus"] == "PROPOSED"


# ── a quality rule ──────────────────────────────────────────────────────────────────────────────────────────────

registry, entity = qr.registry, qr.entity


def _status(gw):
    return gw.rules["rule-1"].properties["contentStatus"]


def _deprecated_by_a_person(registry, entity, status="DEPRECATED"):
    qr._accept(registry, qr.UNIQUE, "Unique")
    gw = qr._gateway(entity)
    qr._publish(registry, entity, gw)
    gw.rules["rule-1"].properties["contentStatus"] = status
    gw.calls.clear()
    return gw


def _the_run(registry, gw):
    """What the check run does with the rule: its refusal, or '' when it runs."""
    rules = er.read_rules_for_run(registry, qr.SLUG, gateway_factory=lambda: gw)
    if not rules:
        return ""
    return run_checks.apply_rule(rules[qr.UNIQUE], run_checks.load_catalogue()["Unique"], {}, {})[1]


def test_a_rule_a_person_deprecated_is_left_alone_and_its_check_does_not_run(registry, entity):
    gw = _deprecated_by_a_person(registry, entity)
    for _ in range(2):
        out = qr._publish(registry, entity, gw)
        assert out["counts"] == {"left_alone": 1} and out["line"] == "quality rules: 1 left alone: withdrawn by someone in Egeria"
        assert out["state_words"] == "nothing to publish · 1 left alone: withdrawn by someone in Egeria"
        states = er.rule_states(registry, qr.SLUG)
        assert states["rules"][qr.UNIQUE]["words"] == RULE_WORDS
        assert states["preview"]["words"] == "1 left alone: withdrawn by someone in Egeria"
        assert _the_run(registry, gw) == "rule deprecated in Egeria"
        qr._accept(registry, qr.UNIQUE, "Unique", threshold_value=5)       # accepting again does not override it
    assert not gw.made("update") and not gw.made("create") and not gw.made("link") and _status(gw) == "DEPRECATED"

    gw.unreadable = True
    assert _the_run(registry, gw) == "rule deprecated in Egeria", "nor when Egeria can't be read"
    qr._publish(registry, entity, gw)                                      # and a Publish that got nowhere keeps it so
    assert _the_run(registry, gw) == "rule deprecated in Egeria"
    gw.unreadable = False
    gw.rules["rule-1"].properties["contentStatus"] = "ACTIVE"              # the person makes it active again
    assert _the_run(registry, gw) == ""
    assert qr._publish(registry, entity, gw)["state"] == "published"


def test_a_rule_resource_explorer_retired_comes_back_even_after_a_publish_that_got_nowhere(registry, entity):
    qr._accept(registry, qr.UNIQUE, "Unique")
    gw = qr._gateway(entity)
    qr._publish(registry, entity, gw)
    registry.record_quality_verdict(qr.SLUG, qr.UNIQUE, "rejected", {}, decided_by="steward")
    assert qr._publish(registry, entity, gw)["counts"] == {"retired": 1}
    qr._accept(registry, qr.UNIQUE, "Unique")
    elements, gw.elements = gw.elements, {}
    assert qr._publish(registry, entity, gw)["counts"] == {"not_in_egeria": 1}
    gw.elements = elements
    assert qr._publish(registry, entity, gw)["counts"] == {"reactivated": 1} and _status(gw) == "ACTIVE"


def test_a_rule_already_deprecated_when_it_was_rejected_is_the_persons(registry, entity):
    gw = _deprecated_by_a_person(registry, entity)
    registry.record_quality_verdict(qr.SLUG, qr.UNIQUE, "rejected", {}, decided_by="steward")
    assert qr._publish(registry, entity, gw)["counts"] == {"retired": 1} and not gw.made("update")
    qr._accept(registry, qr.UNIQUE, "Unique")
    assert qr._publish(registry, entity, gw)["counts"] == {"left_alone": 1} and _status(gw) == "DEPRECATED"


@pytest.mark.parametrize("status", ["OBSOLETE", "REJECTED"])
def test_a_rule_a_person_made_obsolete_or_rejected_is_withdrawn_too(registry, entity, status):
    gw = _deprecated_by_a_person(registry, entity, status)
    assert _the_run(registry, gw) == f"rule {status.lower()} in Egeria"
    assert qr._publish(registry, entity, gw)["counts"] == {"left_alone": 1}
    assert _the_run(registry, gw) == f"rule {status.lower()} in Egeria"
    registry.record_quality_verdict(qr.SLUG, qr.UNIQUE, "rejected", {}, decided_by="steward")
    qr._publish(registry, entity, gw)
    qr._accept(registry, qr.UNIQUE, "Unique")
    assert qr._publish(registry, entity, gw)["counts"] == {"left_alone": 1}
    assert not gw.made("update") and _status(gw) == status


def test_a_rule_we_retired_that_a_person_then_made_obsolete_is_theirs(registry, entity):
    qr._accept(registry, qr.UNIQUE, "Unique")
    gw = qr._gateway(entity)
    qr._publish(registry, entity, gw)
    registry.record_quality_verdict(qr.SLUG, qr.UNIQUE, "rejected", {}, decided_by="steward")
    qr._publish(registry, entity, gw)
    gw.rules["rule-1"].properties["contentStatus"] = "OBSOLETE"
    qr._accept(registry, qr.UNIQUE, "Unique")
    assert qr._publish(registry, entity, gw)["counts"] == {"left_alone": 1} and _status(gw) == "OBSOLETE"
