"""TR-107 S3 P2 + P3: the review reads only its own verdict rows, and a verdict answers with a delta.

- P2: `ProjectRegistry.newest_resource_scope_choices` / `fs_review.current_verdicts` read this resource's
  `fs_folder_description` / `fs_data_class` rows whose choice is confirm or reject, newest per key AMONG them (F1), each
  kind's keys in the order of their first verdict. They return exactly what the old read-everything loop returned:
  same rows, same key order (the order `gone` lists them in).
- P3: `save_verdict` (and the PUT) returns `{kind, item, proposed, confirmed, rejected, to_review}`; `item` and the
  counts equal what a fresh `GET /review` says after the same verdict; the three refusals still refuse.

Offline: a temp SQLite registry and synthetic names. The F2 publish case is in test_tr107_s1_proposals_only.py.
"""
from __future__ import annotations

import pytest

from resource_explorer import fs_review
from tests.test_c3_fs_publish_and_curate import _class_run, _match, _narr, _walk_with_narratives
from tests.test_files_walk_extensions import api, registry  # noqa: F401 - fixtures reused

F, C = fs_review.KIND_FOLDER, fs_review.KIND_CLASS
T0 = "2026-11-29T00:00:00"


def _old_current_verdicts(registry, slug):
    """A copy of `current_verdicts` as it was before P2 (edf4c2f2 fs_review.py:104-110): the reference."""
    out = {k: {} for k in fs_review.KINDS}
    for ev in registry.list_resource_scope_events("filesystem", slug):
        if ev.get("kind") in out and ev.get("choice") in fs_review.VERDICTS:
            out[ev["kind"]][ev["locator"]] = ev
    return out


def _ev(registry, locator, kind, choice="", *, action="set", author="tester", changed_at=T0):
    registry.append_resource_scope_event("filesystem", "walkme", locator=locator, kind=kind, choice=choice,
                                         action=action, source="proposal" if kind in fs_review.KINDS else "person",
                                         proposal_rule="r1", author=author, changed_at=changed_at)


def _mixed_events(registry):
    """Every case the brief names, interleaved with events of other kinds."""
    _ev(registry, "d/x.csv", "file", "include")                                    # another kind
    _ev(registry, "a.md", F, "confirm", author="dan")                              # a: first
    _ev(registry, "b.md", F, "reject", author="dan")                               # b: second
    _ev(registry, "a.md", F, "reject", author="mandy")                             # a re-verdicted after b: order stays a, b
    _ev(registry, "sales.orders", "measure", "publish")                            # another kind
    _ev(registry, "k1", C, "confirm", author="dan")
    _ev(registry, "k1", C, "reject", author="mandy")                               # tie on changed_at: the larger id wins
    _ev(registry, "k2", C, "confirm", author="dan")
    _ev(registry, "k2", C, action="clear", author="mandy")                         # a cleared choice: the verdict is kept
    _ev(registry, "a.md", "folder", "leave_out")                                   # F1: another kind, same locator, later
    _ev(registry, "b.md", F, action="clear")                                       # F1: a later non-verdict, same key
    _ev(registry, "gone.md", F, "confirm")                                         # a key nobody proposes (gone)
    _ev(registry, "k0", C, "confirm")


# ── P2 ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_p2_the_filtered_read_returns_the_old_verdict_map_rows_and_key_order(registry, tmp_path):
    _walk_with_narratives(registry, tmp_path, [_narr("a.md"), _narr("b.md")])
    _mixed_events(registry)
    old, new = _old_current_verdicts(registry, "walkme"), fs_review.current_verdicts(registry, "walkme")
    assert new == old
    for kind in fs_review.KINDS:
        assert list(new[kind]) == list(old[kind])                                  # dict equality ignores order; this does not
    assert list(new[F]) == ["a.md", "b.md", "gone.md"] and list(new[C]) == ["k1", "k2", "k0"]
    assert new[F]["a.md"]["choice"] == "reject" and new[F]["b.md"]["choice"] == "reject"     # F1: kept, not hidden
    assert new[C]["k1"]["author"] == "mandy" and new[C]["k2"]["choice"] == "confirm"


def test_p2_only_the_kinds_asked_for_and_the_same_slug_normalisation(registry, tmp_path):
    _walk_with_narratives(registry, tmp_path, [])
    _mixed_events(registry)
    classes = fs_review.current_verdicts(registry, "WalkMe", (C,))
    assert list(classes) == [C] and classes[C] == _old_current_verdicts(registry, "walkme")[C]
    assert registry.newest_resource_scope_choices("filesystem", "walkme", kinds=(), choices=fs_review.VERDICTS) == []
    assert registry.newest_resource_scope_choices("filesystem", "walkme", kinds=("file",), choices=("include",)) == [
        e for e in registry.list_resource_scope_events("filesystem", "walkme") if e["kind"] == "file"]


def test_p2_the_review_reads_no_event_of_another_kind(registry, tmp_path, monkeypatch):
    _walk_with_narratives(registry, tmp_path, [_narr("a.md")])
    _mixed_events(registry)
    monkeypatch.setattr(type(registry), "list_resource_scope_events",
                        lambda *a, **k: pytest.fail("the review read every event"))
    review = fs_review.build_review(registry, "walkme")
    assert review["folders"]["items"][0]["verdict"]["by"] == "mandy"
    fs_review.confirmed_classes(registry, "walkme")


# ── P3 ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def _both(registry, tmp_path):
    _walk_with_narratives(registry, tmp_path, [_narr("data/README.md"), _narr("docs/NOTES.md", "Notes", "Design notes.")])
    _class_run(registry, [_match("data/p.csv", "email"), _match("data/p.csv", "phone", "Phone Number", "dc-2")])


def _section_of(review, kind):
    return review["folders"] if kind == F else review["classes"]


@pytest.mark.parametrize("kind,key", [(F, "docs/NOTES.md"), (C, "data/p.csv::phone::DataClass::Phone Number")])
def test_p3_the_answer_is_the_delta_and_equals_a_fresh_read(registry, tmp_path, kind, key):
    _both(registry, tmp_path)
    other = "data/README.md" if kind == F else "data/p.csv::email::DataClass::Email Address"
    fs_review.save_verdict(registry, "walkme", kind=kind, key=other, verdict="reject", author="dan")
    for verdict in ("confirm", "reject", "confirm"):
        delta = fs_review.save_verdict(registry, "walkme", kind=kind, key=key, verdict=verdict, author="tester")
        assert set(delta) == {"kind", "item", "proposed", "confirmed", "rejected", "to_review"} and delta["kind"] == kind
        fresh = _section_of(fs_review.build_review(registry, "walkme"), kind)
        assert delta["item"] == next(i for i in fresh["items"] if i["key"] == key)
        assert {k: delta[k] for k in ("proposed", "confirmed", "rejected", "to_review")} == {
            k: fresh[k] for k in ("proposed", "confirmed", "rejected", "to_review")}
        assert delta["item"]["verdict"]["verdict"] == verdict and delta["item"]["verdict"]["by"] == "tester"


def test_p3_a_verdict_does_not_rebuild_the_review_and_a_class_verdict_reads_no_walk(registry, tmp_path, monkeypatch):
    _both(registry, tmp_path)
    from resource_explorer.surveyors.filesystem import narrative_docs

    monkeypatch.setattr(fs_review, "build_review", lambda *a, **k: pytest.fail("the review was rebuilt"))
    fs_review.save_verdict(registry, "walkme", kind=F, key="data/README.md", verdict="confirm", author="dan")
    monkeypatch.setattr(narrative_docs, "newest_narratives", lambda *a, **k: pytest.fail("a class verdict read the walks"))
    delta = fs_review.save_verdict(registry, "walkme", kind=C, key="data/p.csv::email::DataClass::Email Address",
                                   verdict="confirm", author="dan")
    assert delta["confirmed"] == 1 and delta["to_review"] == 1


def test_p3_a_key_listed_twice_counts_twice_as_the_fresh_read_does(registry, tmp_path):
    _walk_with_narratives(registry, tmp_path, [_narr("data/README.md"), _narr("data/README.md")])
    delta = fs_review.save_verdict(registry, "walkme", kind=F, key="data/README.md", verdict="confirm", author="dan")
    fresh = fs_review.build_review(registry, "walkme")["folders"]
    assert (delta["proposed"], delta["confirmed"], delta["to_review"]) == (fresh["proposed"], fresh["confirmed"],
                                                                           fresh["to_review"]) == (2, 2, 0)


def test_p3_the_three_refusals_still_refuse_and_write_nothing(registry, tmp_path):
    _both(registry, tmp_path)
    for kw, why in (({"kind": F, "key": "nope.md", "verdict": "confirm"}, "not proposed now"),
                    ({"kind": C, "key": "data/p.csv::email::", "verdict": "confirm"}, "not proposed now"),
                    ({"kind": F, "key": "data/README.md", "verdict": "maybe"}, "confirm, reject"),
                    ({"kind": "fs_other", "key": "data/README.md", "verdict": "confirm"}, "not something")):
        with pytest.raises(fs_review.ReviewRefused, match=why):
            fs_review.save_verdict(registry, "walkme", author="dan", **kw)
    assert registry.list_resource_scope_events("filesystem", "walkme") == []


def test_p3_the_put_answers_with_the_delta_and_its_counts_equal_the_get(api, registry, tmp_path):
    client, headers = api
    _both(registry, tmp_path)
    key = "data/p.csv::email::DataClass::Email Address"
    r = client.put("/api/filesystems/walkme/review/verdict", headers=headers, json={"kind": C, "key": key, "verdict": "confirm"})
    assert r.status_code == 200, r.text
    got = client.get("/api/filesystems/walkme/review", headers=headers).json()["classes"]
    body = r.json()
    assert body["item"] == next(i for i in got["items"] if i["key"] == key)
    assert {k: body[k] for k in ("proposed", "confirmed", "rejected", "to_review")} == {
        k: got[k] for k in ("proposed", "confirmed", "rejected", "to_review")}
    refused = client.put("/api/filesystems/walkme/review/verdict", headers=headers,
                         json={"kind": C, "key": "nope", "verdict": "confirm"})
    assert refused.status_code == 422 and "not proposed now" in refused.json()["detail"]
