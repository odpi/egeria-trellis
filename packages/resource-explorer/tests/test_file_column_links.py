"""PR 3 of the glossary design: a confirmed term or data class on a data file's column is noted on the file, and linked to the
column itself once Egeria lists it. The real senders run over stand-ins for the Egeria clients; nothing contacts Egeria."""
from __future__ import annotations

import copy
import json
from types import SimpleNamespace

import pytest

from resource_explorer import file_column_links as fcl
from resource_explorer import fs_review, single_publish
from resource_explorer import glossary_terms as gt
from resource_explorer import semantic_assignment as sa
from tests.fs_egeria_fake import FakeEgeria, install
from tests.test_c3_fs_publish_and_curate import _class_run
from tests.test_fs_data_class_annotation_shape import _match
from tests.test_glossary_terms import Expert, say, suggest, term

FS, FILE, DF = "walkme", "data/people.csv", "df-people"
TERM_KEY, CLASS_KEY = f"{FILE} › e_mail › Term::Email", f"{FILE}::e_mail::DataClass::Email Address"
LINKED = "Linked to the column in Egeria"


class Columns(Expert):
    """An Egeria that lists a file's columns: DataFile -Schema-> schema type -AttributeForSchema-> TabularColumn."""

    def __init__(self):
        super().__init__()
        self.classes["dc-1"] = {"type": "DataClass", "contentStatus": "ACTIVE"}
        self.columns: list[tuple[str, str]] = []
        self.pages_hidden = self.schema_fails = False
        self.types = {}

    def get_related_metadata_elements(self, guid, rel_type, body, starting_at_end=0, start_from=0, page_size=0):
        if rel_type not in ("Schema", "AttributeForSchema"):
            return super().get_related_metadata_elements(guid, rel_type, body, starting_at_end=starting_at_end, start_from=start_from, page_size=page_size)
        self.calls.append(("related", guid, rel_type, starting_at_end))
        assert starting_at_end == 1
        if self.schema_fails:
            raise RuntimeError("Egeria is down")
        if start_from == 0 and self.pages_hidden and rel_type == "AttributeForSchema":
            return "No elements returned"
        first = page_size if self.pages_hidden and rel_type == "AttributeForSchema" else 0
        far = {"Schema": [("st", "TabularSchemaType", "")] if self.columns else [],
               "AttributeForSchema": [(g, self.types.get(g, "TabularColumn"), n) for g, n in self.columns]}[rel_type]
        if start_from != first or not far or guid != (DF if rel_type == "Schema" else "st"):
            return "No elements found"
        return {"elementList": [{"relationshipGUID": f"r-{g}", "element": {"elementGUID": g, "type": {"typeName": t}, "elementProperties": {
            "propertiesAsStrings": {"displayName": n, "qualifiedName": f"q::{g}"}}}} for g, t, n in far]}

    def get_relationship_by_guid(self, guid):
        got = super().get_relationship_by_guid(guid)
        return {**got, "type": {"typeName": "DataValueAssignment"}} if guid in self.rels and "assignmentStatus" in self.rels[guid]["props"] else got

    def links(self):
        return [(r["end1"], r["end2"], r["props"].get(sa.STATUS) or r["props"].get("assignmentStatus")) for r in self.rels.values()]


class Client:
    def __init__(self, expert):
        self.expert, self.sent, self.refuse = expert, [], None

    def _make(self, column, target, body):
        self.sent.append((column, target, copy.deepcopy(body["properties"])))
        if self.refuse:
            raise self.refuse
        return self.expert.add(column, target, {k: v for k, v in body["properties"].items() if k not in ("class", "typeName")})

    def setup_semantic_assignment(self, term_guid, element_guid, body):
        self._make(element_guid, term_guid, body)

    def link_data_value_assignment(self, element_guid, class_guid, body):
        return self._make(element_guid, class_guid, body)


@pytest.fixture
def world(tmp_path, monkeypatch):
    from resource_explorer.registry import FileSystemEntity, ProjectRegistry
    from resource_explorer.surveyors.filesystem import egeria_filesystem_surveyor as mod

    reg = ProjectRegistry(db_path=str(tmp_path / "files.db"))
    reg.register_filesystem(FileSystemEntity(slug=FS, display_name="Walk me", local_mount_point="/x/walkme",
                                             canonical_mount_point="/x/walkme", egeria_asset_guid="fs-guid"))
    w = SimpleNamespace(reg=reg, fake=install(monkeypatch, FakeEgeria()), expert=Columns(), entries={f"/x/walkme/{FILE}": DF})
    w.client = Client(w.expert)
    find, S = mod.EgeriaFileSystemSurveyor._find_element_guid, mod.EgeriaFileSystemSurveyor

    def lookup(self, name, *a, **k):
        got = w.entries.get(name)
        if isinstance(got, Exception):
            raise got
        return got or find(self, name, *a, **k)
    monkeypatch.setattr(S, "_find_element_guid", lookup)
    monkeypatch.setattr(S, "_metadata_expert_client", lambda self: w.expert)
    monkeypatch.setattr(S, "_link_to_data_files", lambda self, pairs, **k: {})
    monkeypatch.setattr(S, "signed_in_clients", lambda self: SimpleNamespace(of=lambda cls: w.client))

    def files(*names, at="2026-12-20T10:00:00"):
        reg.add_filesystem_file_columns(FS, at, [{"file_path": FILE, "column_name": n, "ordinal": i, "state": "measured"} for i, n in enumerate(names, 1)])

    def press():
        surveyor, fs = mod.EgeriaFileSystemSurveyor(), reg.get_filesystem(FS)
        run, confirmed = fs_review.confirmed_classes(reg, FS)
        if confirmed:
            surveyor.publish_confirmed_data_classes(fs, run, confirmed, reg)
        if gt.waiting(reg, "filesystem", FS):
            gt.publish_files(surveyor, fs, reg)
        return fcl.outcome(fcl.publish(surveyor, fs, reg))

    def verdict(which, choice, by="pat.example"):
        if which == "term":
            say(reg, TERM_KEY, choice, "filesystem", FS) if by == "pat.example" else gt.save_verdict(reg, "filesystem", FS, key=TERM_KEY, verdict=choice, author=by)
        else:
            fs_review.save_verdict(reg, FS, kind=fs_review.KIND_CLASS, key=CLASS_KEY, verdict=choice, author=by)

    def words(which):
        if which == "term":
            return next(i["egeria"] for i in gt.build_review(reg, "filesystem", FS)["items"] if i["key"] == TERM_KEY)
        return next(i["egeria"] for i in fs_review.build_review(reg, FS)["classes"]["items"] if i["key"] == CLASS_KEY)
    w.files, w.press, w.verdict, w.words = files, press, verdict, words
    files("e_mail", "phone")
    suggest(reg, term("Email"), kind="filesystem", slug=FS)
    _class_run(reg, [_match(column="e_mail")], ran_at="2026-12-20T11:00:00")
    return w


BOTH = pytest.mark.parametrize("which, target", [("term", "g-email"), ("class", "dc-1")])


# ── finding the column ──────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("names, repeated", [
    (["id", "name"], set()), (["id", "id"], {"id"}), (["id", "id [2]"], {"id", "id [2]"}), (["id", "id.1"], {"id", "id.1"}),
    (["address.1"], set()), (["\ufeffid", " id "], {"id"}), (["ID", "id"], set())])
def test_a_repeated_name_is_seen_however_it_was_numbered(names, repeated):
    assert fcl.repeated_names(names) == repeated


@pytest.mark.parametrize("listed, name, found", [
    ("e_mail", "e_mail", True), ("\ufeffe_mail", "e_mail", True), (" e_mail ", "\ufeff e_mail", True), ("E_mail", "e_mail", False),
    ("e mail", "e_mail", False)])
def test_a_column_is_found_by_exactly_its_name(listed, name, found):
    expert = Columns()
    expert.columns = [("c1", listed)]
    assert fcl.columns_of(expert, DF).find(name) == (("c1", "") if found else ("", fcl.NOT_LISTED))


def test_only_tabular_columns_count_and_a_hidden_one_is_never_called_missing():
    expert = Columns()
    expert.columns, expert.types = [("c1", "e_mail"), ("n", "phone")], {"n": "SchemaAttribute"}
    assert fcl.columns_of(expert, DF).find("phone") == ("", fcl.NOT_LISTED)
    expert.pages_hidden = True
    got = fcl.columns_of(expert, DF)
    assert got.find("e_mail") == ("c1", "") and got.find("other") == ("", fcl.UNREAD)


# ── publish, survey, publish ────────────────────────────────────────────────────────────────────────────────────

@BOTH
def test_a_column_is_noted_first_and_linked_once_egeria_lists_it(world, which, target):
    world.verdict(which, "confirm")
    assert world.words(which) == "Goes with the next Publish"
    assert world.press() == ("done", "1 noted, waiting until Egeria lists the column")
    assert world.words(which) == "Noted on the file. Egeria doesn't list this column yet" and world.client.sent == []
    assert fcl.not_linked(world.reg, FS) == 1
    world.expert.columns = [("c-mail", "e_mail"), ("c-phone", "phone")]             # Egeria surveyed the file
    assert world.press() == ("done", "1 linked") and world.words(which) == LINKED
    ((column, linked_to, props),) = world.client.sent
    assert (column, linked_to, props["steward"]) == ("c-mail", target, "pat.example")
    held = gt.proof_of(world.reg, "filesystem", FS)[TERM_KEY]["places"][0] if which == "term" else fcl.class_notes(world.reg, FS, "2026-12-20T11:00:00")[CLASS_KEY]
    assert held["report"] and props["source"].endswith(f" · report {held['report']}"), "the link names the report that holds the note"
    assert fcl.not_linked(world.reg, FS) == 0
    assert world.press() == ("skipped", "nothing new"), "a third Publish adds nothing"
    assert len(world.client.sent) == 1 and len(world.fake.annotation_creates) == 1 and world.expert.writes() == []


@BOTH
def test_a_later_reject_withdraws_the_link_and_the_note_stays(world, which, target):
    world.expert.columns = [("c-mail", "e_mail")]
    world.verdict(which, "confirm")
    world.press()
    world.verdict(which, "reject")
    assert world.words(which) == "The link is withdrawn on the next Publish. The earlier note stays in Egeria"
    goes = {"term": gt.waiting(world.reg, "filesystem", FS), "class": fs_review.waiting(world.reg, FS)}
    assert goes == {**dict.fromkeys(goes, 0), which: 1}
    assert world.press() == ("done", "1 withdrawn") and world.expert.links() == [("c-mail", target, "DEPRECATED")]
    assert world.words(which) == "Link withdrawn. The earlier note stays in Egeria"
    assert world.press() == ("skipped", "nothing new")
    world.verdict(which, "confirm", by="sam.example")
    world.press()
    assert world.expert.links() == [("c-mail", target, "VALIDATED")] and len(world.client.sent) == 1
    assert next(iter(world.expert.rels.values()))["props"]["steward"] == "sam.example" and world.words(which) == LINKED


@BOTH
def test_a_column_removed_and_put_back_is_linked_again(world, which, target):
    world.expert.columns = [("c-mail", "e_mail")]
    world.verdict(which, "confirm")
    world.press()
    world.expert.columns, world.expert.rels = [("c-new", "e_mail")], {}
    assert world.press() == ("done", "1 linked") and world.expert.links() == [("c-new", target, "VALIDATED")]


def test_a_renamed_column_is_not_linked_and_a_reject_still_reaches_the_old_link(world):
    world.expert.columns = [("c-mail", "e_mail")]
    world.verdict("term", "confirm")
    world.press()
    world.expert.columns = [("c-mail", "mail address")]
    world.press()
    assert world.words("term") == "Noted on the file. Egeria doesn't list this column yet" and len(world.client.sent) == 1
    world.verdict("term", "reject")
    assert world.press() == ("done", "1 withdrawn") and world.expert.links() == [("c-mail", "g-email", "DEPRECATED")]


@BOTH
def test_a_column_whose_entry_is_gone_has_nothing_to_withdraw(world, which, target):
    world.expert.columns = [("c-mail", "e_mail")]
    world.verdict(which, "confirm")
    world.press()
    world.verdict(which, "reject")
    world.expert.columns, world.expert.rels, world.expert.list_fails = [], {}, True
    assert world.press() == ("done", "1 withdrawn") and not fcl.to_withdraw(world.reg, FS, which)


@BOTH
def test_a_withdrawal_that_was_sent_and_not_read_back_is_still_ours(world, which, target):
    world.expert.columns = [("c-mail", "e_mail")]
    world.verdict(which, "confirm")
    world.press()
    world.verdict(which, "reject")
    read, asked = world.expert.get_relationship_by_guid, []

    def second_read_fails(guid):
        asked.append(guid)
        if len(asked) == 2:
            raise RuntimeError("read timed out")
        return read(guid)
    world.expert.get_relationship_by_guid = second_read_fails
    assert world.press()[0] == single_publish.PARTLY_SENT and world.expert.links()[0][2] == "DEPRECATED"
    world.expert.get_relationship_by_guid = read
    assert world.press() == ("done", "1 withdrawn") and world.words(which) == "Link withdrawn. The earlier note stays in Egeria"
    world.verdict(which, "confirm")
    world.press()
    assert world.expert.links()[0][2] == "VALIDATED"


@BOTH
@pytest.mark.parametrize("restore_fails_first", [False, True])
def test_a_withdrawal_that_was_not_read_back_is_restored_by_a_new_confirm(world, which, target, restore_fails_first):
    world.expert.columns = [("c-mail", "e_mail")]
    world.verdict(which, "confirm")
    world.press()
    world.verdict(which, "reject")
    read, asked = world.expert.get_relationship_by_guid, []

    def second_read_fails(guid):
        asked.append(guid)
        if len(asked) == 2:
            raise RuntimeError("read timed out")
        return read(guid)
    world.expert.get_relationship_by_guid = second_read_fails
    assert world.press()[0] == single_publish.PARTLY_SENT and world.expert.links()[0][2] == "DEPRECATED"
    world.verdict(which, "confirm")
    if restore_fails_first:
        def down(guid):
            raise RuntimeError("down")
        world.expert.get_relationship_by_guid = down
        assert world.press()[0] == single_publish.PARTLY_SENT
    world.expert.get_relationship_by_guid = read
    assert world.press() == ("done", "1 linked") and world.expert.links() == [("c-mail", target, "VALIDATED")] and world.words(which) == LINKED


# ── what is never linked ────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("ours, theirs", [(["e_mail", "phone"], [("a", "e_mail"), ("b", "e_mail")]), (["e_mail", "e_mail [2]"], [("a", "e_mail")]),
                                          (["e_mail", "e_mail.1"], [("a", "e_mail")])])
def test_a_repeated_name_is_only_noted(world, ours, theirs):
    world.files(*ours, at="2026-12-21T10:00:00")
    world.expert.columns = theirs
    world.verdict("term", "confirm")
    assert world.press() == ("done", "1 noted, not linked: the file has more than one column with the name") and world.client.sent == []
    assert world.words("term") == "Noted on the file. More than one column has this name"


def test_a_partial_match_is_noted_and_never_linked(world):
    _class_run(world.reg, [{**_match(column="e_mail"), "verdict": "partial_match"}], ran_at="2026-12-21T11:00:00")
    world.expert.columns = [("c-mail", "e_mail")]
    world.verdict("class", "confirm")
    assert world.press() == ("skipped", "nothing new") and world.client.sent == []
    assert world.words("class") == "Noted on the file. Partial matches aren't linked" and fcl.not_linked(world.reg, FS) == 0


def _refusal(code):
    from pyegeria.core._exceptions import PyegeriaUnauthorizedException
    from trellis_auth.egeria_errors import auth_error_status

    exc = PyegeriaUnauthorizedException(None, {"reason": "no"}, None)
    exc.related_http_code = code
    assert auth_error_status(exc) == code
    return exc


def test_a_sign_in_that_ended_is_not_a_missing_permission(world):
    world.expert.columns = [("c-mail", "e_mail")]
    world.client.refuse = _refusal(401)
    world.verdict("term", "confirm")
    assert world.press() == (single_publish.PARTLY_SENT, "1 not linked or withdrawn: your Egeria sign-in expired; sign in again")
    assert world.words("term") == "Noted on the file. Not linked: your Egeria sign-in expired; sign in again · tried again on the next Publish"
    world.client.refuse = None
    assert world.press() == ("done", "1 linked")


@BOTH
def test_a_link_a_person_deprecated_later_is_no_longer_called_linked(world, which, target):
    world.expert.columns = [("c-mail", "e_mail")]
    world.verdict(which, "confirm")
    world.press()
    props = next(iter(world.expert.rels.values()))["props"]
    props[sa.STATUS if which == "term" else "assignmentStatus"] = "DEPRECATED"
    world.press()
    assert world.expert.links() == [("c-mail", target, "DEPRECATED")]
    assert world.words(which) == "Noted on the file. Someone deprecated this link in Egeria"


@pytest.mark.parametrize("broken", ["list_fails", "schema_fails"])
def test_a_linked_column_that_could_not_be_read_stays_linked_and_the_publish_says_so(world, broken):
    world.expert.columns = [("c-mail", "e_mail")]
    world.verdict("term", "confirm")
    world.press()
    setattr(world.expert, broken, True)
    assert world.press() == (single_publish.PARTLY_SENT, "1 could not be checked") and world.words("term") == LINKED
    setattr(world.expert, broken, False)
    assert world.press() == ("skipped", "nothing new") and world.words("term") == LINKED


@BOTH
def test_a_link_that_was_never_made_is_not_called_withdrawn(world, which, target):
    world.expert.columns = [("c-mail", "e_mail")]
    world.client.refuse = RuntimeError("no room")
    world.verdict(which, "confirm")
    assert world.press()[0] == single_publish.PARTLY_SENT
    world.verdict(which, "reject")
    assert world.press() == ("skipped", "nothing new") and world.words(which) == "The earlier note stays in Egeria"
    assert fcl.to_withdraw(world.reg, FS, which) == 0
    world.client.refuse = None
    world.verdict(which, "confirm")
    assert world.press() == ("done", "1 linked")


def test_someone_who_may_not_link_still_has_the_note_and_is_told(world):
    world.expert.columns = [("c-mail", "e_mail")]
    world.client.refuse = _refusal(403)
    world.verdict("term", "confirm")
    assert world.press() == ("done", "1 noted, not linked: you don't have permission in Egeria") and len(world.fake.annotation_creates) == 1
    assert world.words("term") == "Noted on the file. You don't have permission in Egeria to link to it"
    world.client.refuse = None
    assert world.press() == ("done", "1 linked"), "a person who may link does it on their own Publish"


@pytest.mark.parametrize("break_it", ["schema", "file", "links"])
def test_what_could_not_be_checked_is_said_and_tried_again(world, break_it):
    world.expert.columns = [("c-mail", "e_mail")]
    world.verdict("term", "confirm")
    world.press()
    world.reg.record_step_run(FS, fcl.STEP_KEY, "2099-01-01T00:00:00", entity_type="filesystem", source="egeria-published", executor="local", metrics={"links": {}})
    world.expert.rels, world.client.sent = {}, []
    if break_it == "schema":
        world.expert.schema_fails = True
    elif break_it == "links":
        world.expert.list_fails = True
    else:
        world.entries[f"/x/walkme/{FILE}"] = RuntimeError("down")
    surveyor = __import__("resource_explorer.surveyors.filesystem.egeria_filesystem_surveyor", fromlist=["x"]).EgeriaFileSystemSurveyor()
    results = fcl.publish(surveyor, world.reg.get_filesystem(FS), world.reg)
    assert fcl.outcome(results) == (single_publish.PARTLY_SENT, "1 could not be checked") and world.client.sent == []


def test_a_link_egeria_refused_is_partly_sent_and_tried_again(world):
    world.expert.columns = [("c-mail", "e_mail")]
    world.client.refuse = RuntimeError("no room")
    world.verdict("term", "confirm")
    state, said = world.press()
    assert state == single_publish.PARTLY_SENT and "no room" in said and "tried again on the next Publish" in world.words("term")
    world.client.refuse = None
    assert world.press() == ("done", "1 linked")


@BOTH
@pytest.mark.parametrize("read, trouble", [("list", "down"), ("list", 403), ("link", "down"), ("link", 403)])
def test_a_link_made_and_not_read_back_is_kept_so_a_reject_withdraws_it(world, monkeypatch, which, target, read, trouble):
    world.expert.columns = [("c-mail", "e_mail")]
    name = "get_related_metadata_elements" if read == "list" else "get_relationship_by_guid"
    real = getattr(world.expert, name)

    def fails_once_the_link_is_made(*a, **k):
        if world.client.sent and (read == "link" or a[1] not in ("Schema", "AttributeForSchema")):
            raise RuntimeError("down") if trouble == "down" else _refusal(trouble)
        return real(*a, **k)
    monkeypatch.setattr(world.expert, name, fails_once_the_link_is_made)
    world.verdict(which, "confirm")
    state, _ = world.press()
    assert state == single_publish.PARTLY_SENT and len(world.expert.rels) == 1, "Egeria has the link"
    assert "permission" not in world.words(which) and "tried again on the next Publish" in world.words(which)
    assert "Link not confirmed: " in world.words(which) and "Not linked" not in world.words(which)
    monkeypatch.setattr(world.expert, name, real)
    world.verdict(which, "reject")
    assert fcl.to_withdraw(world.reg, FS, which) == 1
    world.press()
    assert [s for _, _, s in world.expert.links()] == ["DEPRECATED"]


@BOTH
def test_a_link_someone_else_made_is_never_changed(world, which, target):
    props = {"steward": "sam", "source": "by hand", sa.STATUS if which == "term" else "assignmentStatus": "VALIDATED"}
    world.expert.columns = [("c-mail", "e_mail")]
    world.expert.add("c-mail", target, props)
    world.verdict(which, "confirm")
    assert world.press() == ("done", "1 linked") and world.client.sent == [] and world.words(which) == "Already linked in Egeria by someone else"
    world.verdict(which, "reject")
    world.press()
    assert world.expert.writes() == [] and fcl.to_withdraw(world.reg, FS, which) == 0


def test_a_person_who_deprecated_the_link_is_not_overruled(world):
    world.expert.columns = [("c-mail", "e_mail")]
    world.expert.add("c-mail", "dc-1", {"steward": "sam", "source": fcl.CLASS_SOURCE, "assignmentStatus": "DEPRECATED"})
    world.verdict("class", "confirm")
    world.press()
    assert world.words("class") == "Noted on the file. Someone deprecated this link in Egeria" and world.expert.writes() == []


# ── the preview ─────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_preview_says_publish_looks_for_columns_again(world):
    look = lambda: single_publish.goes_out(world.reg, "filesystem", FS, "pat.example")  # noqa: E731
    assert look()["columns"] is None
    world.verdict("term", "confirm")
    world.press()
    got = look()
    assert got["columns"] == {"count": 1, "words": "Publish also checks for columns Egeria has listed since"}
    assert got["count"] == 0, "a check is not a change waiting to be sent"
    world.expert.columns = [("c-mail", "e_mail")]
    world.press()
    assert look()["columns"] is None and json.dumps(fcl.held(world.reg, FS))
