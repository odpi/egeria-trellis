"""RE layout L4: publish a chosen layout profile to Egeria and bind the root folder to it.

The profiles are pyegeria's shipped ones, translated for real (`profile_to_template`); Egeria is an in-memory fake
behind the `LayoutGateway` protocol, so what is asserted is what would be written, once only, and what the card says.
Names are SYNTHETIC.
"""
from __future__ import annotations

import pytest

from resource_explorer import layout_publish as lp

FOLDER = "folder-guid-1"
OTHER_FOLDER = "folder-guid-2"


class FakeEgeria:
    """Elements by GUID, found by qualified name; links as sets. No delete call exists: nothing can be purged."""

    def __init__(self):
        self.elements: dict[str, dict] = {}
        self.by_qn: dict[str, str] = {}
        self.children: dict[str, list[tuple[int, str]]] = {}     # parent guid -> [(position, segment guid)]
        self.implemented: set[tuple[str, str]] = set()          # (rule, layout)
        self.governed: set[tuple[str, str]] = set()             # (folder, rule)
        self.writes: list[tuple] = []
        self.fail: dict[str, Exception] = {}
        self.hidden: set[str] = set()
        self.default_zones: list[str] = []       # what Egeria's access connector adds to every create
        self.specification: bool | None = False  # has Egeria's 0583 model (folder layout specifications)
        self.definitions: set[tuple[str, str]] = set()          # (rule, specification): DataFolderLayoutDefinition
        self._n = 0

    def _new(self, kind: str, qn: str, **props) -> str:
        self._n += 1
        guid = f"{kind}-{self._n}"
        self.elements[guid] = {"kind": kind, "qualifiedName": qn, **props}
        self.by_qn[qn] = guid
        return guid

    def _maybe_fail(self, call: str):
        if call in self.fail:
            raise self.fail[call]

    # the protocol
    def has_specification(self):
        self._maybe_fail("has_specification")
        return self.specification

    def publish_specification(self, translation, *, rule_guid, bases, zones):
        """pyegeria's publisher, as far as RE sees it: found by name, created once, re-run unchanged."""
        from pyegeria.layout.publish import PublishResult

        self._maybe_fail("publish_specification")
        qn = translation.qualified_name
        self.writes.append(("publish_specification", qn, rule_guid, tuple(sorted(bases)), tuple(zones)))
        out = PublishResult(qualified_name=qn)
        guid = self.by_qn.get(qn)
        if guid is None:
            guid = self._new("specification", qn, zones=sorted({*zones, *self.default_zones}),
                             bases=dict(bases))
            out.created = 1 + len(translation.segments)
        else:
            out.unchanged = 1 + len(translation.segments)
        if rule_guid and (rule_guid, guid) not in self.definitions:
            self.definitions.add((rule_guid, guid))
            out.linked += 1
        out.specification_guid = guid
        return out

    def find(self, qualified_name, type_name):
        self._maybe_fail("find")
        if qualified_name in self.hidden:
            raise lp.NotVisible("an element of another type holds this name")
        return self.by_qn.get(qualified_name, "")

    def create_layout(self, qualified_name, *, display_name, description, version, additional_properties, zones):
        self._maybe_fail("create_layout")
        self.writes.append(("create_layout", qualified_name, tuple(zones)))
        return self._new("layout", qualified_name, zones=sorted({*zones, *self.default_zones}),
                         additionalProperties=additional_properties)

    def create_segment(self, parent_guid, position, segment, *, parent_is_schema_type, qualified_name, anchor_guid):
        self._maybe_fail("create_segment")
        self.writes.append(("create_segment", qualified_name))
        guid = self._new("segment", qualified_name, **{k: v for k, v in segment.items() if k != "children"})
        self.children.setdefault(parent_guid, []).append((position, guid))
        return guid

    def _tree(self, parent: str) -> list[dict]:
        out = []
        for position, guid in sorted(self.children.get(parent, [])):
            e = self.elements[guid]
            seg = {k: e[k] for k in ("segmentType", "namePattern", "required", "multiple", "artifactRole",
                                     "qualifiedName") if e.get(k) is not None}
            seg["position"] = position
            kids = self._tree(guid)
            if kids:
                seg["children"] = kids
            out.append(seg)
        return out

    def read_layout(self, layout_guid):
        self._maybe_fail("read_layout")
        return {"schemaType": {"guid": layout_guid}, "rule": None, "segments": self._tree(layout_guid)}

    def create_rule(self, qualified_name, *, display_name, mode, description, version, additional_properties, zones):
        self._maybe_fail("create_rule")
        self.writes.append(("create_rule", qualified_name, tuple(zones)))
        return self._new("rule", qualified_name, mode=mode, zones=sorted({*zones, *self.default_zones}), contentStatus="ACTIVE",
                         createdBy="person-a", createTime="2026-12-10T21:00:00Z")

    def read_rule(self, rule_guid):
        e = self.elements.get(rule_guid)
        if e is None:
            return None
        return lp.RuleRead(rule_guid, e["qualifiedName"], e.get("mode", ""), e.get("contentStatus", ""),
                           e.get("createdBy", ""), e.get("createTime", ""))

    def rule_implements(self, rule_guid, layout_guid):
        return (rule_guid, layout_guid) in self.implemented

    def link_implemented_by(self, rule_guid, layout_guid):
        self._maybe_fail("link_implemented_by")
        self.writes.append(("link_implemented_by", rule_guid, layout_guid))
        self.implemented.add((rule_guid, layout_guid))

    def folder_rules(self, folder_guid):
        self._maybe_fail("folder_rules")
        return [self.read_rule(r) for f, r in sorted(self.governed) if f == folder_guid]

    def governed_folders(self, rule_guid):
        return [f for f, r in self.governed if r == rule_guid]

    def link_governed_by(self, folder_guid, rule_guid):
        self._maybe_fail("link_governed_by")
        self.writes.append(("link_governed_by", folder_guid, rule_guid))
        self.governed.add((folder_guid, rule_guid))

    def unlink_governed_by(self, folder_guid, rule_guid):
        self._maybe_fail("unlink_governed_by")
        self.writes.append(("unlink_governed_by", folder_guid, rule_guid))
        self.governed.discard((folder_guid, rule_guid))

    def deprecate_rule(self, rule_guid):
        self.writes.append(("deprecate_rule", rule_guid))
        self.elements[rule_guid]["contentStatus"] = lp.DEPRECATED

    def activate_rule(self, rule_guid):
        self._maybe_fail("activate_rule")
        self.writes.append(("activate_rule", rule_guid))
        self.elements[rule_guid]["contentStatus"] = lp.ACTIVE

    def zones_of(self, guid):
        self._maybe_fail("zones_of")
        return list(self.elements[guid].get("zones") or [])


@pytest.fixture(scope="module")
def cae():
    return lp.prepare("cae-sweep", profile_zones=[])


def _creates(eg):
    return [w for w in eg.writes if w[0].startswith("create") or w[0].startswith("link")]


# ── translation: publishable, refused, empty ─────────────────────────────────────────────────────────────────────

def test_shipped_profiles_translate_as_step0_found(cae):
    assert cae.state == lp.PUBLISHABLE and cae.source == "shipped" and cae.segment_count() == len(lp._lines(cae.template)) > 40
    assert cae.not_carried and all(": " in w for w in cae.not_carried_words())
    assert cae.additional_properties["sourceProfile"] == "cae-sweep" and cae.additional_properties["notCarried"]
    assert cae.profile_zones == [], "a shipped profile's layout has NO zones, never a zone named public"


def test_a_profile_that_does_not_translate_is_refused_in_plain_words_and_never_published_empty():
    bids = lp.prepare("bids-dataset", profile_zones=[])
    assert bids.state == lp.REFUSED and not bids.template and not bids.segments
    assert bids.reason.startswith("Egeria's layout grammar cannot say this profile's layout: ")
    assert "VALIDATION_ERROR" not in bids.reason and "User Action" not in bids.reason
    # The template model cannot say it, the specification model can (0583): on an Egeria without 0583 nothing is sent.
    assert bids.specification_publishable
    eg = FakeEgeria()
    out = lp.publish(bids, mode=lp.ADVISORY, folder_guid=FOLDER, folder_zones=[], gateway=eg)
    assert out.state == lp.PARTLY and out.words.startswith("Not published: Egeria's layout grammar cannot say")
    assert eg.writes == []


def test_a_profile_neither_model_can_publish_is_refused_before_any_egeria_call():
    p = lp.prepare("code-repo", profile_zones=[])
    eg = FakeEgeria()
    eg.fail["has_specification"] = AssertionError("asked Egeria")
    with pytest.raises(ValueError, match="not publishable"):
        lp.publish(p, mode=lp.ADVISORY, folder_guid=FOLDER, folder_zones=[], gateway=eg)


def test_a_relevance_only_profile_is_empty_and_says_why():
    p = lp.prepare("code-repo", profile_zones=[])
    assert p.state == lp.EMPTY and p.reason == lp.EMPTY_WORDS


def test_an_unknown_profile_is_unloadable():
    assert lp.prepare("no-such-profile", profile_zones=[]).state == lp.UNLOADABLE


# ── qualified names ──────────────────────────────────────────────────────────────────────────────────────────────

def test_qualified_names_are_stable_and_carry_version_configuration_mode_and_zones(cae):
    again = lp.prepare("cae-sweep", profile_zones=[])
    assert again.layout_qn == cae.layout_qn == f"TrellisRE::DirectorySchemaType::cae-sweep::{cae.version}::{cae.cfg8}"
    assert len(cae.cfg8) == 8
    adv, enf = cae.rule_qn(lp.ADVISORY, []), cae.rule_qn(lp.ENFORCED, [])
    assert adv != enf and adv.endswith(f"::advisory::z{lp.zone_hash([])}")
    assert cae.rule_qn(lp.ADVISORY, ["b", "a"]) == cae.rule_qn(lp.ADVISORY, ["a", "b", "a"])
    assert cae.rule_qn(lp.ADVISORY, ["a"]) != adv, "folders with different zones never share a rule"
    assert lp.parse_rule_qualified_name(enf)["mode"] == lp.ENFORCED
    assert lp.parse_rule_qualified_name("SomethingElse::x") is None


def test_a_changed_configuration_is_a_different_layout_never_an_overwrite(cae):
    import dataclasses

    changed = dataclasses.replace(cae, cfg8="00000000")
    assert changed.layout_qn != cae.layout_qn and changed.rule_qn(lp.ADVISORY, []) != cae.rule_qn(lp.ADVISORY, [])


# ── publish, once only ───────────────────────────────────────────────────────────────────────────────────────────

def test_publish_creates_one_layout_one_rule_and_one_binding(cae):
    eg = FakeEgeria()
    out = lp.publish(cae, mode=lp.ADVISORY, folder_guid=FOLDER, folder_zones=[], gateway=eg)
    assert out.state == lp.PUBLISHED and out.words.startswith("Published cae-sweep")
    assert "Egeria will not check:" in out.words
    kinds = [w[0] for w in eg.writes]
    assert kinds.count("create_layout") == 1 and kinds.count("create_rule") == 1
    assert kinds.count("create_segment") == cae.segment_count()
    assert kinds.count("link_implemented_by") == 1 and kinds.count("link_governed_by") == 1
    rule = eg.by_qn[out.rule_qn]
    assert (rule, eg.by_qn[out.layout_qn]) in eg.implemented and (FOLDER, rule) in eg.governed


def test_a_folder_published_under_an_earlier_version_says_so_and_publishing_again_replaces_it(cae):
    """A profile that ships a new version: the folder stays bound to the old layout until someone presses Publish."""
    import dataclasses

    eg = FakeEgeria()
    old = dataclasses.replace(cae, version="0.1.0", cfg8="0" * 8)
    assert lp.publish(old, mode=lp.ADVISORY, folder_guid=FOLDER, folder_zones=[], gateway=eg).state == lp.PUBLISHED
    said = lp.profile_state(cae, folder_guid=FOLDER, gateway=eg, record=None)
    assert said["state"] == lp.PUBLISHED and said["current"] is False
    assert said["words"].endswith("; from version 0.1.0 of the profile, which has changed; publish again to replace it")
    assert lp.publish(cae, mode=lp.ADVISORY, folder_guid=FOLDER, folder_zones=[], gateway=eg).state == lp.PUBLISHED
    now = lp.profile_state(cae, folder_guid=FOLDER, gateway=eg, record=None)
    assert now["current"] is True and "changed" not in now["words"]
    assert [r.qualified_name for r in eg.folder_rules(FOLDER)] == [cae.rule_qn(lp.ADVISORY, [])], "the old rule is detached"


def test_a_second_publish_creates_nothing_new(cae):
    eg = FakeEgeria()
    lp.publish(cae, mode=lp.ADVISORY, folder_guid=FOLDER, folder_zones=[], gateway=eg)
    before = list(eg.writes)
    out = lp.publish(cae, mode=lp.ADVISORY, folder_guid=FOLDER, folder_zones=[], gateway=eg)
    assert out.state == lp.PUBLISHED and eg.writes == before
    assert out.parts["layout"]["state"] == "found" and out.parts["rule"]["state"] == "found"
    assert out.parts["segments"]["found"] == cae.segment_count() and out.parts["segments"]["created"] == 0


def test_a_second_folder_shares_the_layout_and_gets_its_own_rule_only_when_its_zones_differ(cae):
    eg = FakeEgeria()
    lp.publish(cae, mode=lp.ADVISORY, folder_guid=FOLDER, folder_zones=[], gateway=eg)
    lp.publish(cae, mode=lp.ADVISORY, folder_guid=OTHER_FOLDER, folder_zones=[], gateway=eg)
    assert [w[0] for w in eg.writes].count("create_rule") == 1, "same zones: the same rule"
    out = lp.publish(cae, mode=lp.ADVISORY, folder_guid="folder-guid-3", folder_zones=["team-zone"], gateway=eg)
    kinds = [w[0] for w in eg.writes]
    assert kinds.count("create_layout") == 1 and kinds.count("create_rule") == 2
    assert ("create_rule", out.rule_qn, ("team-zone",)) in eg.writes, "the rule carries the folder's zones"
    assert ("create_layout", cae.layout_qn, ()) in eg.writes, "the shared layout carries the profile's: none"


def test_the_rule_link_is_checked_from_the_rules_side(cae):
    """get_directory_layout names only one rule, so a second mode's rule must check ITS OWN ImplementedBy."""
    eg = FakeEgeria()
    lp.publish(cae, mode=lp.ADVISORY, folder_guid=FOLDER, folder_zones=[], gateway=eg)
    out = lp.publish(cae, mode=lp.ENFORCED, folder_guid=OTHER_FOLDER, folder_zones=[], gateway=eg)
    layout = eg.by_qn[cae.layout_qn]
    assert (eg.by_qn[out.rule_qn], layout) in eg.implemented
    assert len([1 for (_r, lay) in eg.implemented if lay == layout]) == 2


def test_a_mode_change_binds_the_new_rule_then_detaches_the_old(cae):
    eg = FakeEgeria()
    first = lp.publish(cae, mode=lp.ADVISORY, folder_guid=FOLDER, folder_zones=[], gateway=eg)
    out = lp.publish(cae, mode=lp.ENFORCED, folder_guid=FOLDER, folder_zones=[], gateway=eg)
    assert out.state == lp.PUBLISHED and out.parts["governed_by"]["detached"] == [first.rule_qn]
    order = [w[0] for w in eg.writes if w[0] in ("link_governed_by", "unlink_governed_by")]
    assert order[-2:] == ["link_governed_by", "unlink_governed_by"], "linked first: never left with no rule"
    assert [r.qualified_name for r in eg.folder_rules(FOLDER)] == [out.rule_qn]


# ── no silent loss: a press that stops part way ──────────────────────────────────────────────────────────────────

def test_a_failed_write_part_way_never_says_published_and_names_what_exists(cae):
    eg = FakeEgeria()
    eg.fail["create_rule"] = lp.LayoutGatewayError("create the rule: 500 server error")
    out = lp.publish(cae, mode=lp.ADVISORY, folder_guid=FOLDER, folder_zones=[], gateway=eg)
    assert out.state == lp.PARTLY and not out.words.startswith("Published")
    assert out.words.startswith("Not published: the layout-standard rule could not be created")
    assert "the layout (created)" in out.words and f"{cae.segment_count()} created, 0 found of {cae.segment_count()}" in out.words
    assert "the layout-standard rule (failed)" in out.words
    assert not eg.governed


def test_a_segment_found_but_not_linked_stops_the_press_and_is_named(cae):
    eg = FakeEgeria()
    lp.publish(cae, mode=lp.ADVISORY, folder_guid=FOLDER, folder_zones=[], gateway=eg)
    layout = eg.by_qn[cae.layout_qn]
    eg.children[layout] = eg.children[layout][1:]               # the first top-level segment comes unlinked
    out = lp.publish(cae, mode=lp.ADVISORY, folder_guid=OTHER_FOLDER, folder_zones=[], gateway=eg)
    assert out.state == lp.PARTLY and "not linked under their parent" in out.words
    assert out.parts["segments"]["not_linked"] and (OTHER_FOLDER, eg.by_qn.get(out.rule_qn, "")) not in eg.governed


def test_a_stored_layout_that_differs_from_the_profile_stops_the_press(cae):
    eg = FakeEgeria()
    lp.publish(cae, mode=lp.ADVISORY, folder_guid=FOLDER, folder_zones=[], gateway=eg)
    seg = next(g for g, e in eg.elements.items() if e["kind"] == "segment")
    eg.elements[seg]["namePattern"] = "changed-by-hand"
    out = lp.publish(cae, mode=lp.ENFORCED, folder_guid=OTHER_FOLDER, folder_zones=[], gateway=eg)
    assert out.state == lp.PARTLY and lp.DIFFERS_WORDS in out.words


def _press(prep, eg, folder=FOLDER):
    return lp.publish(prep, mode=lp.ADVISORY, folder_guid=folder, folder_zones=[], gateway=eg)


def test_one_configuration_translated_differently_is_another_layout(cae, monkeypatch):
    """A newer pyegeria translates the same profile another way: a new name, and the stored layout is left alone."""
    import dataclasses

    from pyegeria.layout import translate
    real = translate.profile_to_template
    monkeypatch.setattr(translate, "profile_to_template",
                        lambda *a, **k: (lambda t: dataclasses.replace(t, template=t.template + "extra.txt [optional]\n"))(real(*a, **k)))
    new = lp.prepare("cae-sweep", profile_zones=[])
    assert new.version == cae.version and new.cfg8 != cae.cfg8 and new.layout_qn != cae.layout_qn

    eg = FakeEgeria()
    _press(cae, eg)
    _press(cae, eg, OTHER_FOLDER)
    said = lp.profile_state(new, folder_guid=FOLDER, gateway=eg, record=None)
    assert said["current"] is False and said["words"].startswith("published (advisory) by person-a")
    assert said["words"].endswith("; from an earlier form of this layout; publish again to replace it")
    before = eg.read_layout(eg.by_qn[cae.layout_qn])
    assert _press(new, eg).state == lp.PUBLISHED
    assert lp.profile_state(new, folder_guid=FOLDER, gateway=eg, record=None)["current"] is True
    assert eg.read_layout(eg.by_qn[cae.layout_qn]) == before
    assert [r.qualified_name for r in eg.folder_rules(OTHER_FOLDER)] == [cae.rule_qn(lp.ADVISORY, [])]


def _an_extra_entry(eg, layout, first):
    eg.children[layout].append((99, eg._new("segment", "an-extra-entry", segmentType="file", namePattern="extra.txt",
                                            required=False, multiple=False)))


def _other_settings(eg, layout, first):
    eg.elements[first]["required"] = not eg.elements[first].get("required")


def _another_order(eg, layout, first):
    eg.children[layout] = [(-position, guid) for position, guid in eg.children[layout]]


@pytest.mark.parametrize("change, says", [
    (_an_extra_entry, "extra.txt is not in this profile's layout"), (_other_settings, "has other settings"),
    (_another_order, "in another order")])
def test_nothing_is_written_to_a_stored_layout_that_differs(cae, change, says):
    eg = FakeEgeria()
    _press(cae, eg)
    layout = eg.by_qn[cae.layout_qn]
    first = eg.children[layout][0][1]
    last = eg.children[layout].pop()                    # an entry is missing too, which a publish would otherwise add
    del eg.by_qn[eg.elements[last[1]]["qualifiedName"]]
    change(eg, layout, first)
    eg.writes.clear()
    out = _press(cae, eg, OTHER_FOLDER)
    assert out.state == lp.PARTLY and says in out.words and "nothing was written to it" in out.words
    assert eg.writes == []


def test_publishing_again_finishes_a_layout_that_is_only_missing_entries(cae):
    eg = FakeEgeria()
    made, create = [], eg.create_segment

    def stops_after_ten(*a, **k):
        if len(made) == 10:
            raise lp.LayoutGatewayError("500 server error")
        made.append(1)
        return create(*a, **k)

    eg.create_segment = stops_after_ten
    assert _press(cae, eg).state == lp.PARTLY and not eg.governed
    eg.create_segment = create
    out = _press(cae, eg)
    assert out.state == lp.PUBLISHED
    assert (out.parts["segments"]["found"], out.parts["segments"]["created"]) == (10, cae.segment_count() - 10)


def test_a_rule_egeria_will_not_check_says_what_it_asks_for(cae):
    lines = {w.split(":")[0]: w for w in cae.not_carried_words()}
    assert lines["RQ-point-dated-fvschemes"].endswith(" · an OpenFOAM case holds system/fvSchemes")
    assert lines["RQ-dp-deck"].endswith(" · a single-attempt design point holds its input deck input_deck.inp")


def test_a_folder_egeria_does_not_look_inside_is_named_by_its_path(cae):
    import dataclasses

    prep = dataclasses.replace(cae, not_judged=["baseline"], not_carried=[
        {"gap": 11, "item": "PG-base contents", "what": "x"}, {"gap": 1, "item": "RQ-a", "what": "a condition"}])
    assert prep.not_carried_words() == [f"baseline: {lp.NOT_INSIDE_WORDS}", "RQ-a: a condition"]


def test_a_name_held_by_what_the_person_cannot_see_is_refused_never_duplicated(cae):
    eg = FakeEgeria()
    eg.hidden.add(cae.layout_qn)
    out = lp.publish(cae, mode=lp.ADVISORY, folder_guid=FOLDER, folder_zones=[], gateway=eg)
    assert out.state == lp.PARTLY and "you cannot see" in out.words and "no duplicate was made" in out.words
    assert eg.writes == []


def test_a_second_press_of_the_same_profile_while_one_runs_is_refused(cae):
    lock = lp._lock_for(cae.layout_qn)
    lock.acquire()
    try:
        with pytest.raises(lp.Busy):
            lp.publish(cae, mode=lp.ADVISORY, folder_guid=FOLDER, folder_zones=[], gateway=FakeEgeria())
    finally:
        lock.release()


# ── withdraw: detach only (project owner, 2026-12-10); never deprecate, never purge ─────────────────────────────────

def test_withdraw_only_detaches_never_deprecates_or_deletes(cae):
    """Project owner, 2026-12-10: detach only. The person may not see every folder a shared rule governs."""
    eg = FakeEgeria()
    out = lp.publish(cae, mode=lp.ADVISORY, folder_guid=FOLDER, folder_zones=[], gateway=eg)
    w = lp.withdraw("cae-sweep", folder_guid=FOLDER, gateway=eg)
    rule = eg.by_qn[out.rule_qn]
    assert w["state"] == lp.WITHDRAWN and w["detached"] == [out.rule_qn] and "nothing was deleted or deprecated" in w["words"]
    assert eg.elements[rule]["contentStatus"] == lp.ACTIVE and (FOLDER, rule) not in eg.governed
    assert not any(k[0] == "deprecate_rule" for k in eg.writes)
    assert eg.by_qn[cae.layout_qn] in eg.elements, "the layout stays"


def test_withdraw_leaves_other_folders_bound(cae):
    eg = FakeEgeria()
    out = lp.publish(cae, mode=lp.ADVISORY, folder_guid=FOLDER, folder_zones=[], gateway=eg)
    lp.publish(cae, mode=lp.ADVISORY, folder_guid=OTHER_FOLDER, folder_zones=[], gateway=eg)
    lp.withdraw("cae-sweep", folder_guid=FOLDER, gateway=eg)
    assert (OTHER_FOLDER, eg.by_qn[out.rule_qn]) in eg.governed


def test_withdraw_with_nothing_bound_writes_nothing():
    eg = FakeEgeria()
    assert lp.withdraw("cae-sweep", folder_guid=FOLDER, gateway=eg)["state"] == lp.NOT_PUBLISHED and not eg.writes


# ── the card's state ─────────────────────────────────────────────────────────────────────────────────────────────

def test_the_card_state_per_profile(cae):
    eg = FakeEgeria()
    assert lp.profile_state(cae, folder_guid=FOLDER, gateway=eg, record=None)["state"] == lp.NOT_PUBLISHED
    lp.publish(cae, mode=lp.ENFORCED, folder_guid=FOLDER, folder_zones=[], gateway=eg)
    s = lp.profile_state(cae, folder_guid=FOLDER, gateway=eg, record=None)
    assert s["state"] == lp.PUBLISHED and s["mode"] == lp.ENFORCED and s["current"] is True
    assert s["published_by"] == "person-a" and s["published_at"] and s["not_carried"]
    lp.withdraw("cae-sweep", folder_guid=FOLDER, gateway=eg)
    s = lp.profile_state(cae, folder_guid=FOLDER, gateway=eg,
                         record={"choice": lp.RECORD_WITHDRAWN, "author": "person-a", "changed_at": "2026-12-10"})
    assert s["state"] == lp.WITHDRAWN and "person-a" in s["words"]
    bids = lp.prepare("bids-dataset", profile_zones=[])
    s = lp.profile_state(bids, folder_guid=FOLDER, gateway=eg, record=None)
    assert s["state"] == lp.NOT_PUBLISHABLE and s["kind"] == lp.REFUSED and s["words"] == bids.reason


def test_a_half_done_mode_change_shows_two_rules(cae):
    eg = FakeEgeria()
    lp.publish(cae, mode=lp.ADVISORY, folder_guid=FOLDER, folder_zones=[], gateway=eg)
    eg.fail["unlink_governed_by"] = lp.LayoutGatewayError("detach: 503")
    out = lp.publish(cae, mode=lp.ENFORCED, folder_guid=FOLDER, folder_zones=[], gateway=eg)
    assert out.state == lp.PARTLY
    s = lp.profile_state(cae, folder_guid=FOLDER, gateway=eg, record=None)
    assert s["state"] == lp.TWO_RULES and len(s["rules"]) == 2 and "Publish again to finish it" in s["words"]
    del eg.fail["unlink_governed_by"]
    assert lp.publish(cae, mode=lp.ENFORCED, folder_guid=FOLDER, folder_zones=[], gateway=eg).state == lp.PUBLISHED
    assert lp.profile_state(cae, folder_guid=FOLDER, gateway=eg, record=None)["state"] == lp.PUBLISHED


def test_egeria_unreadable_is_said_never_not_published(cae):
    eg = FakeEgeria()
    eg.fail["folder_rules"] = lp.LayoutGatewayError("read: connection refused")
    s = lp.profile_state(cae, folder_guid=FOLDER, gateway=eg, record=None)
    assert s["state"] == lp.UNREADABLE and "connection refused" in s["words"]


# ── zones ────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_no_zones_are_sent_as_an_explicit_empty_list():
    body = lp.PyegeriaLayoutGateway._body("DirectorySchemaTypeProperties", "DirectorySchemaType",
                                          {"qualifiedName": "q"}, [])
    assert body["initialClassifications"] == {"ZoneMembership": {"class": "ZoneMembershipProperties",
                                                                 "zoneMembership": []}}


def test_an_install_profile_takes_the_configured_zones_and_a_shipped_one_never_does(monkeypatch):
    monkeypatch.setenv("LAYOUT_PROFILES_ZONES", " team-zone , other-zone ,")
    from resource_explorer.config import LayoutSettings

    assert LayoutSettings().profiles_zone_list() == ["team-zone", "other-zone"]
    assert lp.prepare("cae-sweep", profile_zones=["team-zone"]).profile_zones == []


def _account(user="person-a", **extra):
    return {"userId": user, "userAccountStatus": "AVAILABLE", "securityRoles": [], "securityGroups": [], **extra}


def test_zone_refusal(monkeypatch):
    monkeypatch.delenv("RE_ZONE_RULE", raising=False)         # the current connector rule
    controls = {"open-zone": {"associatedSecurityList": {"DEFAULT": ["allUsers"]}},
                "team-zone": {"associatedSecurityList": {"DEFAULT": ["team"]}},
                "bare-zone": None}

    def refusal(zones, account=None):
        return lp.zone_refusal("person-a", zones, what="the layout", control_for=controls.get,
                               account_for=lambda: account or _account())

    assert refusal([]) == ""
    assert refusal(["open-zone"]) == ""
    hidden = refusal(["bare-zone"])
    assert "no security control that grants reading" in hidden and "survey engine" in hidden
    assert "cannot both create in and see" in refusal(["team-zone"])
    assert refusal(["team-zone"], _account(securityGroups=["team"])) == ""


# ── after review: republish after withdraw, zones Egeria adds, progress ──────────────────────────────────────────────

def test_publish_onto_a_deprecated_rule_makes_it_active_again_and_creates_nothing(cae):
    eg = FakeEgeria()
    out = lp.publish(cae, mode=lp.ADVISORY, folder_guid=FOLDER, folder_zones=[], gateway=eg)
    lp.withdraw("cae-sweep", folder_guid=FOLDER, gateway=eg)
    rule = eg.by_qn[out.rule_qn]
    eg.deprecate_rule(rule)          # as someone in Egeria (or this branch's first build) may have left it
    creates = [w for w in eg.writes if w[0].startswith("create")]
    again = lp.publish(cae, mode=lp.ADVISORY, folder_guid=FOLDER, folder_zones=[], gateway=eg)
    assert again.state == lp.PUBLISHED and again.parts["rule"]["state"] == "found deprecated, made active again"
    assert eg.elements[rule]["contentStatus"] == lp.ACTIVE and (FOLDER, rule) in eg.governed
    assert [w for w in eg.writes if w[0].startswith("create")] == creates, "no second rule, no second layout"
    s = lp.profile_state(cae, folder_guid=FOLDER, gateway=eg, record=None)
    assert s["state"] == lp.PUBLISHED


def test_a_rule_that_cannot_be_made_active_again_is_never_bound(cae):
    eg = FakeEgeria()
    lp.publish(cae, mode=lp.ADVISORY, folder_guid=FOLDER, folder_zones=[], gateway=eg)
    lp.withdraw("cae-sweep", folder_guid=FOLDER, gateway=eg)
    eg.deprecate_rule(eg.by_qn[cae.rule_qn(lp.ADVISORY, [])])
    eg.fail["activate_rule"] = lp.LayoutGatewayError("update: 403")
    out = lp.publish(cae, mode=lp.ADVISORY, folder_guid=FOLDER, folder_zones=[], gateway=eg)
    assert out.state == lp.PARTLY and "could not be made active again" in out.words
    assert not eg.governed


def test_a_folder_bound_to_a_deprecated_rule_is_not_shown_as_published(cae):
    eg = FakeEgeria()
    out = lp.publish(cae, mode=lp.ADVISORY, folder_guid=FOLDER, folder_zones=[], gateway=eg)
    eg.elements[eg.by_qn[out.rule_qn]]["contentStatus"] = lp.DEPRECATED
    s = lp.profile_state(cae, folder_guid=FOLDER, gateway=eg, record=None)
    assert s["state"] == lp.PARTLY and "DEPRECATED" in s["words"]


def test_zones_egeria_adds_on_create_stop_the_press_and_are_named(cae):
    eg = FakeEgeria()
    eg.default_zones = ["publisher-default"]
    out = lp.publish(cae, mode=lp.ADVISORY, folder_guid=FOLDER, folder_zones=[], gateway=eg)
    assert out.state == lp.PARTLY
    assert "the layout was created in zone(s) publisher-default, not none as asked" in out.words
    assert not any(w[0] == "create_segment" for w in eg.writes), "nothing is built on an element in the wrong zones"


def test_the_press_says_how_far_it_has_got(cae):
    said = []
    lp.publish(cae, mode=lp.ADVISORY, folder_guid=FOLDER, folder_zones=[], gateway=FakeEgeria(), progress=said.append)
    assert said[0] == "the layout" and f"segments 25 of {(n := cae.segment_count())}" in said and f"segments {n} of {n}" in said
    assert said[-1] == "the layout-standard rule and the folder's binding"


def test_an_account_with_default_zones_is_refused_before_any_write(monkeypatch):
    monkeypatch.delenv("RE_ZONE_RULE", raising=False)
    controls = {"open-zone": {"associatedSecurityList": {"DEFAULT": ["allUsers"]}}}
    acct = _account(otherProperties={"defaultZones": ["publisher-default"]})
    refused = lp.zone_refusal("person-a", [], what="the layout", control_for=controls.get, account_for=lambda: acct)
    assert "default zones (publisher-default)" in refused and "Nothing was created" in refused
    same = _account(otherProperties={"defaultZones": ["open-zone"]})
    assert lp.zone_refusal("person-a", ["open-zone"], what="x", control_for=controls.get, account_for=lambda: same) == ""
    assert "could not be read" in lp.zone_refusal("person-a", [], what="x", control_for=controls.get,
                                                   account_for=lambda: None)


# ── Egeria's 0583 model: folder layout specifications ────────────────────────────────────────────────────────────

def _spec_egeria() -> FakeEgeria:
    eg = FakeEgeria()
    eg.specification = True
    return eg


def test_on_0583_the_layout_is_published_as_a_specification_and_never_the_old_way(cae):
    eg = _spec_egeria()
    out = lp.publish(cae, mode=lp.ADVISORY, folder_guid=FOLDER, folder_zones=[], gateway=eg)
    assert out.state == lp.PUBLISHED, out.words
    kinds = [w[0] for w in eg.writes]
    assert "create_layout" not in kinds and "create_segment" not in kinds and "link_implemented_by" not in kinds
    assert kinds == ["create_rule", "publish_specification", "link_governed_by"]
    rule_qn = lp.specification_rule_qualified_name("cae-sweep", cae.version, lp.ADVISORY, [])
    assert out.rule_qn == rule_qn and eg.by_qn[rule_qn]
    spec_qn = f"DataFolderLayoutSpecification::cae-sweep::{cae.version}"
    assert out.layout_qn == spec_qn
    publish = [w for w in eg.writes if w[0] == "publish_specification"][0]
    assert publish[1] == spec_qn and publish[2] == eg.by_qn[rule_qn]
    assert (eg.by_qn[rule_qn], eg.by_qn[spec_qn]) in eg.definitions
    assert (FOLDER, eg.by_qn[rule_qn]) in eg.governed
    assert "folder layout specification" in out.words and "created" in out.words


def test_on_0583_a_second_press_makes_no_copies(cae):
    eg = _spec_egeria()
    lp.publish(cae, mode=lp.ADVISORY, folder_guid=FOLDER, folder_zones=[], gateway=eg)
    elements = dict(eg.elements)
    out = lp.publish(cae, mode=lp.ADVISORY, folder_guid=FOLDER, folder_zones=[], gateway=eg)
    assert out.state == lp.PUBLISHED and eg.elements == elements
    assert out.parts["specification"]["state"] == "unchanged" and out.parts["rule"]["state"] == "found"
    assert out.parts["governed_by"]["state"] == "found"
    assert len(eg.definitions) == 1


def test_on_0583_the_bases_with_checks_of_their_own_are_published_first_and_given_by_guid():
    # No shipped profile extends a base with checks of its own today, so the base here is another shipped profile.
    bids = lp.prepare("bids-dataset", profile_zones=[])
    base = lp.prepare("fea-sweep", profile_zones=[]).specification
    bids.bases = [("fea-sweep", base)]
    eg = _spec_egeria()
    out = lp.publish(bids, mode=lp.ENFORCED, folder_guid=FOLDER, folder_zones=[], gateway=eg)
    assert out.state == lp.PUBLISHED, out.words
    published = [w for w in eg.writes if w[0] == "publish_specification"]
    assert [w[1].split("::")[1] for w in published] == ["fea-sweep", "bids-dataset"]
    assert published[0][2] == ""                                # a base is not bound to the folder's rule
    assert published[1][3] == ("fea-sweep",)                    # the profile is given its base's GUID
    assert "the layouts it extends (fea-sweep created)" in out.words


def test_on_0583_a_profile_only_the_old_model_can_say_is_refused_in_its_words():
    p = lp.prepare("cae-sweep", profile_zones=[])
    p.specification, p.specification_refusal = None, "the specification model cannot say this"
    eg = _spec_egeria()
    out = lp.publish(p, mode=lp.ADVISORY, folder_guid=FOLDER, folder_zones=[], gateway=eg)
    assert out.state == lp.PARTLY and "the specification model cannot say this" in out.words
    assert eg.writes == []


def test_when_egeria_cannot_say_which_model_it_has_nothing_is_published(cae):
    eg = FakeEgeria()
    eg.specification = None
    out = lp.publish(cae, mode=lp.ADVISORY, folder_guid=FOLDER, folder_zones=[], gateway=eg)
    assert out.state == lp.PARTLY and out.words.startswith(f"Not published: {lp.UNKNOWN_MODEL_WORDS}")
    assert eg.writes == []


def test_on_0583_the_profile_zones_reach_the_specification_and_the_folder_zones_the_rule():
    own = lp.prepare("cae-sweep", profile_zones=["zone-a"])
    eg = _spec_egeria()
    lp.publish(own, mode=lp.ADVISORY, folder_guid=FOLDER, folder_zones=["zone-b"], gateway=eg)
    publish = [w for w in eg.writes if w[0] == "publish_specification"][0]
    rule = [w for w in eg.writes if w[0] == "create_rule"][0]
    assert publish[4] == tuple(own.profile_zones) and rule[2] == ("zone-b",)


def test_the_card_says_current_for_a_specification_rule_of_this_version(cae):
    eg = _spec_egeria()
    lp.publish(cae, mode=lp.ADVISORY, folder_guid=FOLDER, folder_zones=[], gateway=eg)
    row = lp.profile_state(cae, folder_guid=FOLDER, gateway=eg, record=None)
    assert row["state"] == lp.PUBLISHED and row["current"] is True


def test_the_real_gateway_refuses_a_pyegeria_that_cannot_set_zones(monkeypatch):
    import pyegeria.layout.publish as pub

    def old_publish(client, translation, *, rule_guid=None, bases=None):
        raise AssertionError("must not be called")

    monkeypatch.setattr(pub, "publish_specification", old_publish)
    gw = lp.PyegeriaLayoutGateway(object(), object(), object())
    with pytest.raises(lp.LayoutGatewayError, match="6.3.16"):
        gw.publish_specification(object(), rule_guid="", bases={}, zones=[])


def test_the_card_offers_a_specification_only_profile_on_0583_and_not_on_an_older_egeria():
    # bids-dataset: the old template cannot say it, a folder layout specification can (live check, 2026-12-20).
    bids = lp.prepare("bids-dataset", profile_zones=[])
    assert bids.state == lp.REFUSED and bids.can_publish
    row = lp.profile_state(bids, folder_guid=FOLDER, gateway=_spec_egeria(), record=None)
    assert row["state"] == lp.NOT_PUBLISHED
    old = FakeEgeria()
    row = lp.profile_state(bids, folder_guid=FOLDER, gateway=old, record=None)
    assert row["state"] == lp.NOT_PUBLISHABLE and row["words"] == bids.reason and old.writes == []
    unsure = FakeEgeria()
    unsure.fail["has_specification"] = lp.LayoutGatewayError("no answer")
    assert lp.profile_state(bids, folder_guid=FOLDER, gateway=unsure, record=None)["state"] == lp.NOT_PUBLISHED


def test_on_0583_a_specification_only_profile_publishes_and_the_card_then_says_published():
    bids = lp.prepare("bids-dataset", profile_zones=[])
    eg = _spec_egeria()
    out = lp.publish(bids, mode=lp.ADVISORY, folder_guid=FOLDER, folder_zones=[], gateway=eg)
    assert out.state == lp.PUBLISHED, out.words
    row = lp.profile_state(bids, folder_guid=FOLDER, gateway=eg, record=None)
    assert row["state"] == lp.PUBLISHED and row["current"] is True


def test_a_profile_neither_model_can_say_is_not_publishable_on_the_card_without_asking_egeria():
    p = lp.prepare("code-repo", profile_zones=[])
    eg = _spec_egeria()
    eg.fail["has_specification"] = AssertionError("asked Egeria")
    assert not p.can_publish
    assert lp.profile_state(p, folder_guid=FOLDER, gateway=eg, record=None)["state"] == lp.NOT_PUBLISHABLE


# ── "Egeria will not check": the list of the form this Egeria would be sent ──────────────────────────────────────────

def _named(row: dict) -> set[str]:
    return {w.split(":")[0] for w in row["not_carried"]}


def test_with_the_specification_model_the_card_gives_the_specifications_own_list(cae):
    row = lp.profile_state(cae, folder_guid=FOLDER, gateway=_spec_egeria(), record=None)
    assert "RQ-point-dated-controldict" in _named(row)
    assert not {"RQ-dp-deck", "RQ-dp-kpis"} & _named(row), "Egeria does check these two under a specification"
    out = lp.publish(cae, mode=lp.ADVISORY, folder_guid=FOLDER, folder_zones=[], gateway=_spec_egeria())
    assert row["not_carried"] == out.not_carried, "the card says before the press what the press says after it"


def test_an_egeria_without_the_model_is_given_the_older_layouts_list(cae):
    row = lp.profile_state(cae, folder_guid=FOLDER, gateway=FakeEgeria(), record=None)
    assert {"RQ-dp-deck", "RQ-dp-kpis"} <= _named(row) and row["not_carried"] == cae.not_carried_words()


def test_a_profile_only_a_specification_can_say_has_a_list_too():
    bids = lp.prepare("bids-dataset", profile_zones=[])
    assert not bids.not_carried_words(), "the older layout refuses this profile, so its own list is empty"
    assert lp.profile_state(bids, folder_guid=FOLDER, gateway=_spec_egeria(), record=None)["not_carried"]


def test_when_the_model_is_not_known_the_specifications_list_is_given(cae):
    unsure = FakeEgeria()
    unsure.fail["has_specification"] = lp.LayoutGatewayError("no answer")
    want = lp.will_not_check(cae, True)
    assert want != cae.not_carried_words()
    assert lp.profile_state(cae, folder_guid=FOLDER, gateway=unsure, record=None)["not_carried"] == want
    assert lp.profile_state(cae, folder_guid="", gateway=None, record=None)["not_carried"] == want
    out = lp.publish(cae, mode=lp.ADVISORY, folder_guid=FOLDER, folder_zones=[], gateway=unsure)
    assert out.state == lp.PARTLY and out.not_carried == want and unsure.writes == []


def test_the_lists_of_the_layouts_a_profile_extends_are_given_too_and_each_item_once(cae):
    import dataclasses
    from types import SimpleNamespace as Made

    shared = {"gap": 5, "item": "RQ-both", "what": "a reason"}
    own = Made(publishable=True, not_judged=[], not_carried=[shared])
    base = Made(publishable=True, not_judged=["runs/"], not_carried=[
        shared, {"gap": 5, "item": "RQ-base", "what": "a reason"}, {"gap": 9, "item": "PG-run contents", "what": "a reason"}])
    prep = dataclasses.replace(cae, specification=own, bases=[("base-study", base)])
    assert lp.will_not_check(prep, True) == [f"runs/: {lp.NOT_INSIDE_WORDS}", "RQ-both: a reason", "RQ-base: a reason"]
