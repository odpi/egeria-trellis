"""Links in Egeria for the columns of data files: a confirmed glossary term is a `SemanticAssignment`, a confirmed data class
a `DataValueAssignment`, from the column to the term or class.

Egeria lists a file's columns only once it has surveyed the file:
DataFile -Schema-> TabularSchemaType -AttributeForSchema-> TabularColumn. So the annotation written on the file is the
evidence and always goes first (`EgeriaFileSystemSurveyor.publish_confirmed_*`); this adds the link when the column is there.
Every Publish looks again, even with nothing else to send, because Egeria may have listed a column since.

* A column is found by its name and nothing else: exactly the same name, once a leading byte-order mark and outer spaces are
  taken off both. A name that occurs twice, on either side, is never linked: which one was meant is not known.
* Only a full data-class match is linked, never a partial one.
* Only links Resource Explorer made are changed, and only to DEPRECATED (`semantic_assignment`).
"""
from __future__ import annotations

import logging
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime

from resource_explorer import fs_review, glossary_terms, semantic_assignment
from resource_explorer.surveyors.database import data_value_assignment as dva

log = logging.getLogger(__name__)

STEP_KEY = "file_column_links"
TERM, CLASS = "term", "class"
CLASS_SOURCE = "Resource Explorer data-class matches"
CLASS_LINK = semantic_assignment.Kind(dva.RELATIONSHIP_TYPE, "assignmentStatus", dva.STATUS_ENUM_TYPE, "data classes",
                                      ("steward", "source"), CLASS_SOURCE, "link_data_value_assignment", target_first=False)

# What the last look at a column gave
LINKED, NOT_LISTED, REPEATED, REFUSED, UNREAD, NOT_READY, OTHERS_DEPRECATED, FAILED, WITHDRAWN = (
    "linked", "not listed", "repeated", "refused", "unread", "not ready", "deprecated by someone else", "failed", "withdrawn")
WORDS = {NOT_LISTED: "Egeria doesn't list this column yet", REPEATED: "More than one column has this name",
         REFUSED: "You don't have permission in Egeria to link to it", UNREAD: "Couldn't check for the column",
         OTHERS_DEPRECATED: "Someone deprecated this link in Egeria"}
NO_PERMISSION = "you don't have permission in Egeria"
PARTIAL_WORDS = "Partial matches aren't linked"
CHECKS_WORDS = "Publish also checks for columns Egeria has listed since"

#: How Resource Explorer ("id [2]") and pandas ("id.1") name a repeated column.
_REPEAT = re.compile(r"^(.*?)(?: \[\d+\]|\.\d+)$")


# ── finding the column ──────────────────────────────────────────────────────────────────────────────────────────

def clean(name) -> str:
    """The name as it is compared: without a leading byte-order mark or outer spaces. Case and the rest are kept."""
    return str(name or "").strip().removeprefix("\ufeff").strip()


def repeated_names(names) -> set[str]:
    """The names, cleaned, that a file's columns hold more than once, with the numbered names made from them."""
    cleaned = [clean(n) for n in names]
    out = {n for n, times in Counter(cleaned).items() if times > 1}
    for n in cleaned:
        if (m := _REPEAT.match(n)) and clean(m[1]) in cleaned:
            out |= {n, clean(m[1])}
    return out


@dataclass(frozen=True)
class Listed:
    """The columns Egeria lists for one file: cleaned name -> GUIDs. `whole` is False when some were hidden from this person."""
    names: dict
    whole: bool = True

    def find(self, name: str) -> tuple[str, str]:
        """(the column's GUID, "") or ("", why not)."""
        got = self.names.get(clean(name)) or []
        if len(got) == 1:
            return got[0], ""
        return "", REPEATED if got else NOT_LISTED if self.whole else UNREAD


def columns_of(expert, data_file_guid: str) -> Listed:
    """The file's top-level columns, read to the end. A column inside another (nested Parquet) is not one of them.
    Raises `egeria_link_once.Unreadable`."""
    from resource_explorer.catalogue_gateway import _strings_of, _type_of
    from resource_explorer.egeria_link_once import _entry_element_guid, related_entries

    hidden: list[int] = []
    seen = lambda: hidden.append(1)  # noqa: E731
    names: dict[str, list[str]] = {}
    for schema in related_entries(expert, "Schema", data_file_guid, 1, on_filtered=seen):
        for entry in related_entries(expert, "AttributeForSchema", _entry_element_guid(schema), 1, on_filtered=seen):
            far = entry.get("element") or entry.get("relatedElement") or {}
            guid, name = _entry_element_guid(entry), clean(_strings_of(far).get("displayName"))
            if guid and name and _type_of(far) == "TabularColumn" and guid not in names.setdefault(name, []):
                names[name].append(guid)
    return Listed({n: g for n, g in names.items() if g}, not hidden)


# ── what is confirmed, and what is linked ───────────────────────────────────────────────────────────────────────

def _rows(registry, slug: str, step_key: str) -> list[dict]:
    return registry.query_step_runs(slug=registry._normalize_slug(slug), step_key=step_key, entity_type="filesystem", limit=1)


def held(registry, slug: str) -> dict[str, dict]:
    """"term|<key>" or "class|<key>" -> the newest word on its link. Each Publish carries every earlier key forward."""
    rows = _rows(registry, slug, STEP_KEY)
    return ((rows[0].get("metrics") or {}).get("links") or {}) if rows else {}


def class_notes(registry, slug: str, run: str) -> dict[str, dict]:
    """key -> the data-class annotation the newest Publish of this match run says Egeria holds."""
    rows = _rows(registry, slug, "file_data_class_match_publish")
    if not rows or rows[0].get("surveyed_at") != run:
        return {}
    m = rows[0].get("metrics") or {}
    # An older Publish did not record where the note went ("on" is then "").
    on = lambda a: "" if "data_file" not in a else "file" if a["data_file"] and a.get("guid") else "report"  # noqa: E731
    return {a["key"]: {**a, "on": on(a), "report": m.get("report_guid") or ""} for a in m.get("annotations") or [] if a.get("guid") or a.get("why")}


def _wanted(registry, slug: str) -> list[dict]:
    """The confirmed terms and full class matches whose annotation Egeria holds."""
    run, classes = fs_review.confirmed_classes(registry, slug)
    notes = class_notes(registry, slug, run)
    out = [{"id": f"{CLASS}|{c['key']}", "what": CLASS, "file": c["file"], "column": c["column"], "target": c["data_class_guid"],
            "by": (c["verdict"] or {}).get("by") or "", "confidence": c.get("confidence"), "report": notes[c["key"]]["report"]}
           for c in classes if c["key"] in notes and c["match_verdict"] == "matched" and c["data_class_guid"]]
    confirmed, _ = glossary_terms.send_plan(registry, "filesystem", slug)
    proof = glossary_terms.proof_of(registry, "filesystem", slug)
    for c in confirmed:
        entry = proof.get(c["key"]) or {}
        note = glossary_terms._place(entry, glossary_terms.ANNOTATION)
        if entry.get("state") == glossary_terms.PUBLISHED and note:
            out.append({"id": f"{TERM}|{c['key']}", "what": TERM, "file": c["file"], "column": c["column"], "target": c["term_guid"],
                        "by": (c["verdict"] or {}).get("by") or "", "reasons": c["reasons"], "report": note.get("report") or ""})
    return out


def _live(entry: dict | None) -> list[dict]:
    """The links Resource Explorer made and has not withdrawn."""
    return [p for p in (entry or {}).get("places") or [] if p.get("mine") and not p.get("withdrawn")]


def _unwanted(registry, slug: str, what: str) -> list[str]:
    """The rejected terms, or data classes, whose link Resource Explorer made and has not withdrawn. Reads that kind's verdicts only."""
    said = (glossary_terms.verdicts(registry, "filesystem", slug) if what == TERM
            else fs_review.current_verdicts(registry, slug, (fs_review.KIND_CLASS,))[fs_review.KIND_CLASS])
    rejected = {f"{what}|{k}" for k, ev in said.items() if ev["choice"] == fs_review.REJECT}
    return [i for i, entry in held(registry, slug).items() if i in rejected and _live(entry)]


def to_withdraw(registry, slug: str, what: str) -> int:
    return len(_unwanted(registry, slug, what))


def not_linked(registry, slug: str) -> int:
    """How many confirmed columns are noted in Egeria and not linked: the next Publish looks for them."""
    links = held(registry, slug)
    return sum(1 for w in _wanted(registry, slug) if (links.get(w["id"]) or {}).get("state") != LINKED)


# ── the words of a row ──────────────────────────────────────────────────────────────────────────────────────────

def row_words(entry: dict | None, choice: str, note: dict | None, *, partial: bool = False) -> str:
    """A file column's words about Egeria. `note` is its annotation (`on` "file", "report" or ""), or None when Egeria has none."""
    entry = entry or {}
    places, state, why = entry.get("places") or [], entry.get("state") or "", entry.get("why") or "no reason recorded"
    if choice == fs_review.REJECT:
        if not places:
            return "The earlier note stays in Egeria" if note else ""
        if live := _live(entry):
            said = (f"The link could not be withdrawn: {why} · tried again on the next Publish" if state == FAILED
                    else "The link is withdrawn on the next Publish")
        else:
            last = places[-1]
            said = ("Someone else linked it in Egeria, so it is left alone" if not last.get("mine") else
                    "The link was already deprecated in Egeria" if last.get("elsewhere") else "Link withdrawn")
        return said if live and state == FAILED else f"{said}. The earlier note stays in Egeria"
    if choice != fs_review.CONFIRM:
        return ""
    if state == LINKED:
        return "Linked to the column in Egeria" if places[-1].get("mine") else f"{glossary_terms.ALREADY_WORDS} by someone else"
    if note is None:
        return "Goes with the next Publish"
    noted = {"file": "Noted on the file", "report": "Noted in the report, with the file's path"}.get(note.get("on") or "", "Noted in Egeria")
    if partial:
        return f"{noted}. {PARTIAL_WORDS}"
    if state == FAILED:
        return f"{noted}. {'Link not confirmed' if entry.get('unconfirmed') else 'Not linked'}: {why} · tried again on the next Publish"
    if state == NOT_READY:
        return f"{noted}. Not linked: {why}"
    return f"{noted}. {WORDS[state]}" if state in WORDS else noted


# ── the Publish ─────────────────────────────────────────────────────────────────────────────────────────────────

class _Look:
    """One Publish's reads of Egeria, each made once."""

    def __init__(self, surveyor, expert, fs, registry) -> None:
        self.surveyor, self.expert, self.registry, self.slug = surveyor, expert, registry, fs.slug
        self.mount = (fs.canonical_mount_point or fs.local_mount_point).rstrip("/")
        self.files: dict[str, Listed | str] = {}
        self.targets: dict[tuple, tuple[str, str]] = {}
        self._repeated: dict[str, set[str]] | None = None

    def repeated(self, file: str) -> set[str]:
        if self._repeated is None:
            runs = self.registry.list_filesystem_file_column_runs(self.slug)
            by_file: dict[str, list[str]] = {}
            for r in self.registry.list_filesystem_file_columns(self.slug, runs[0]) if runs else []:
                by_file.setdefault(r["file_path"], []).append(r["column_name"])
            self._repeated = {f: repeated_names(names) for f, names in by_file.items()}
        return self._repeated.get(file, set())

    def column(self, file: str, name: str) -> tuple[str, str]:
        """(the column's GUID, "") or ("", why not)."""
        from resource_explorer.egeria_link_once import Unreadable

        if clean(name) in self.repeated(file):
            return "", REPEATED
        if file not in self.files:
            try:
                guid = self.surveyor._find_element_guid(f"{self.mount}/{file}", type_name=self.surveyor.DATA_FILE_TYPE)
                self.files[file] = columns_of(self.expert, guid) if guid else NOT_LISTED
            except Unreadable:
                log.warning("The columns Egeria lists for a data file could not be read", exc_info=True)
                self.files[file] = UNREAD
            except Exception:  # noqa: BLE001 -- said on the row
                log.warning("A data file could not be looked up in Egeria", exc_info=True)
                self.files[file] = UNREAD
        got = self.files[file]
        return ("", got) if isinstance(got, str) else got.find(name)

    def target(self, what: str, guid: str) -> tuple[str, str]:
        """("", "") when the term or class can be linked now, else (state, why)."""
        if (what, guid) not in self.targets:
            type_name, words = ("GlossaryTerm", "glossary term") if what == TERM else ("DataClass", "data class")
            try:
                state, detail = dva.class_state(self.expert, guid, type_name=type_name, what=words)
            except dva.CouldNotCheck as exc:
                got = (NOT_READY, f"couldn't check the {words}: {exc}")
            else:
                got = ("", "") if state == "ok" else (NOT_READY, {
                    "absent": f"the {words} is no longer in Egeria", "not_a_class": f"it is no longer a {words}",
                    "not_active": f"the {words} is {'a draft' if detail == 'DRAFT' else detail.lower()} in Egeria"}[state])
            self.targets[(what, guid)] = got
        return self.targets[(what, guid)]


def _properties(w: dict, at: str) -> dict:
    report = f"report {w['report']}" if w["report"] else f"published {at}"
    if w["what"] == TERM:
        return semantic_assignment.link_properties(steward=w["by"], source=f"{semantic_assignment.SOURCE} · {report}", notes="; ".join(w["reasons"]))
    return dva.link_properties(confidence=int(w["confidence"] or 0), evidence="", steward=w["by"], source=f"{CLASS_SOURCE} · {report}")


def _why(exc: BaseException) -> str:
    """Why one write failed. A 403 is about this person's permission; a 401 only means the sign-in ended, so trying again fixes it."""
    from trellis_auth.egeria_errors import NOT_PERMITTED, SIGN_IN_AGAIN, auth_error_status

    from resource_explorer.egeria_clients import EXPIRED_SENTENCE

    return {NOT_PERMITTED: NO_PERMISSION, SIGN_IN_AGAIN: EXPIRED_SENTENCE}.get(auth_error_status(exc)) or str(exc)[:400]


def _still_linked(expert, place: dict, kind) -> bool:
    """Whether Egeria still holds a live link from this column, ours or someone else's. Raises `CouldNotCheck`."""
    found = semantic_assignment.existing(expert, place["element"], place["target"], kind)
    return any(dva.properties_of(e).get(kind.status) not in (semantic_assignment.DEPRECATED, "OBSOLETE") for e in found)


def _link(look: _Look, clients, w: dict, entry: dict, at: str) -> dict | None:
    """The entry after one try at the link, or None when the column is linked already. The places of earlier links are kept: a later reject withdraws every one."""
    places = list(entry.get("places") or [])
    column, state = look.column(w["file"], w["column"])
    if state == UNREAD and entry.get("state") == LINKED:
        return {**entry, "unread": True}
    if state:
        return {"state": state, "places": places, "at": at}
    here = next((p for p in places if p["element"] == column), None)
    kind = semantic_assignment.TERM_LINK if w["what"] == TERM else CLASS_LINK
    if here and here.get("guid") and entry.get("state") == LINKED and not here.get("withdrawn"):
        try:
            if _still_linked(look.expert, here, kind):
                return None
        except semantic_assignment.CouldNotCheck:
            log.warning("A linked column's links could not be read", exc_info=True)
            return {**entry, "unread": True}
    state, why = look.target(w["what"], w["target"])
    if state:
        return {"state": state, "why": why, "places": places, "at": at}
    ours = glossary_terms._withdrawn_here(here)
    others = [p for p in places if p is not here]
    place = {"element": column, "target": w["target"]}
    try:
        done = semantic_assignment.link(clients(w["what"]), look.expert, column_guid=column, term_guid=w["target"], properties=_properties(w, at),
                                        withdrawn_here=ours, kind=kind)
    except semantic_assignment.CouldNotCheck:
        log.warning("A column's links could not be read", exc_info=True)
        return {"state": UNREAD, "places": places, "at": at}
    except semantic_assignment.AssignmentFailed as exc:
        if (why := _why(exc)) == NO_PERMISSION:
            if not isinstance(exc, semantic_assignment.NotReadBack):
                return {"state": REFUSED, "places": places, "at": at}
            why = str(exc)[:400]                         # the link was allowed; only reading it back was not
        # It may have landed, so where it would be is kept: a later reject looks for it there. One we withdrew stays ours to restore.
        return {"state": FAILED, "why": why, "places": others + [{**place, "guid": "", "mine": True, **({"sent": True} if ours else {})}], "at": at,
                **({"unconfirmed": True} if isinstance(exc, semantic_assignment.NotReadBack) else {})}
    if done["outcome"] == semantic_assignment.OTHERS_DEPRECATED:
        return {"state": OTHERS_DEPRECATED, "places": places, "at": at}
    return {"state": LINKED, "places": others + [{**place, "guid": done["relationship_guid"], "mine": done["mine"]}], "at": at}


def _withdraw(expert, item: str, entry: dict, at: str) -> dict:
    kind = semantic_assignment.TERM_LINK if item.startswith(f"{TERM}|") else CLASS_LINK
    places, why = [], ""
    for p in entry["places"]:
        if p.get("mine") and not p.get("withdrawn"):
            try:
                done = semantic_assignment.withdraw(expert, column_guid=p["element"], term_guid=p["target"], kind=kind)
            except (semantic_assignment.CouldNotCheck, semantic_assignment.AssignmentFailed) as exc:
                p = {**p, "sent": True} if isinstance(exc, semantic_assignment.NotReadBack) else p
                why = _why(exc)
            else:
                if semantic_assignment.never_landed(p, done["outcome"]):
                    continue
                p = semantic_assignment.withdrawn_place(p, done["outcome"])
        places.append(p)
    return {"state": FAILED if why else WITHDRAWN, "places": places, "at": at, **({"why": why} if why else {})}


def publish(surveyor, fs, registry) -> list[dict]:
    """Link every confirmed column Egeria lists now, and withdraw the links rejected since. One row per change or miss:
    `{id, state, why?}`. A column still linked is read once, is not a row, and gets no write. One failure stops no other."""
    from pyegeria import ClassificationExplorer, DataDesigner

    from resource_explorer.egeria_linkage import guard_linkage
    from resource_explorer.private_publish import refuse_unsupported_private

    name = fs.display_name or fs.slug
    refuse_unsupported_private(registry, "filesystem", fs.slug, name=name)
    wanted, unwanted = _wanted(registry, fs.slug), [i for what in (TERM, CLASS) for i in _unwanted(registry, fs.slug, what)]
    if not wanted and not unwanted:
        return []
    at = datetime.utcnow().isoformat(timespec="seconds")
    links, results = dict(held(registry, fs.slug)), []
    with guard_linkage(registry, "filesystem", fs.slug, name, fs.egeria_asset_guid or ""):
        surveyor.connect()
        expert = surveyor._metadata_expert_client()
        look = _Look(surveyor, expert, fs, registry)
        clients = lambda what: surveyor.signed_in_clients().of(ClassificationExplorer if what == TERM else DataDesigner)  # noqa: E731
        for w in wanted:
            after = _link(look, clients, w, links.get(w["id"]) or {}, at)
            if after and after.pop("unread", False):         # still what it was, as far as anyone knows
                results.append({"id": w["id"], "state": UNREAD})
            elif after:
                links[w["id"]] = after
                results.append({"id": w["id"], "state": after["state"], **({"why": after["why"]} if after.get("why") else {})})
        for i in unwanted:
            links[i] = _withdraw(expert, i, links[i], at)
            if links[i]["places"]:                              # with none, no link was ever made: nothing changed
                results.append({"id": i, "state": links[i]["state"], "withdraw": True, **({"why": links[i]["why"]} if links[i].get("why") else {})})
    registry.record_step_run(fs.slug, STEP_KEY, at, entity_type="filesystem", source="egeria-published", executor="local",
                             metrics={"at": at, "links": links, "results": results})
    return results


def outcome(results: list[dict]) -> tuple[str, str]:
    """(state, words) of one Publish's links, for its step. "Partly sent" is for what trying again can fix; a column Egeria
    does not list yet waits, and one this person may not link to stays noted: both are said."""
    from resource_explorer.single_publish import PARTLY_SENT

    n = Counter(r["state"] for r in results)
    bad = [r for r in results if r["state"] in (FAILED, UNREAD)]
    failed = [r for r in bad if r["state"] == FAILED]
    said = [f"{len(failed)} not linked or withdrawn: {failed[0].get('why') or 'no reason recorded'}"] if failed else []
    said += [f"{n[s]:,} {words}" for s, words in (
        (LINKED, "linked"), (WITHDRAWN, "withdrawn"), (UNREAD, "could not be checked"),
        (NOT_LISTED, "noted, waiting until Egeria lists the column"), (REPEATED, "noted, not linked: the file has more than one column with the name"),
        (REFUSED, "noted, not linked: you don't have permission in Egeria"), (NOT_READY, "noted, not linked: the term or data class can't be used now"),
        (OTHERS_DEPRECATED, "noted, not linked: someone deprecated the link in Egeria")) if n[s]]
    return (PARTLY_SENT if bad else "done" if results else "skipped"), " · ".join(said) or "nothing new"
