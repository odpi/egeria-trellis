"""Glossary terms suggested for columns (Q-0087): the step, a person's review, and what Publish sends.

* **The step** (`run`) reads the glossary from Egeria once, compares it with the stored columns and their data-class matches
  (`glossary_match`, which has no part in reading or writing) and keeps the suggestions in Resource Explorer. It reads no
  data from the database or the files, and changes nothing in Egeria.
* **The review** (`build_review`, `save_verdict`): each verdict is signed and kept in `resource_scope_events`, as the
  data-class verdicts are. Nothing goes to Egeria on a verdict.
* **Publish** sends what a person confirmed, and nothing else. A database column gets a `SemanticAssignment`
  (`semantic_assignment`). A file's column has no entry of its own that Resource Explorer knows of, so the term is a
  `SemanticAnnotation` on the file's entry, or in the report with the file's relative path.

**The proof** of a Publish holds one entry per suggestion: whether it was published (`state`) apart from where
(`places`, one per link or annotation), so that a column can have both."""
from __future__ import annotations

import logging
from datetime import UTC, datetime

from resource_explorer import glossary_match, semantic_assignment
from resource_explorer.surveyors.database import data_value_assignment as dva

log = logging.getLogger(__name__)

STEP_KEY = "glossary_term_suggestions"
PUBLISH_KEY = "glossary_term_publish"
KINDS = {"database": "db_glossary_term", "filesystem": "fs_glossary_term"}
CONFIRM, REJECT = "confirm", "reject"
SEP = " › "
#: Resource Explorer's own glossaries (docs/dr-egeria/foundations): its questions and funnel stages, not business terms.
OWN_GLOSSARIES = frozenset({"User Questions", "Funnel Stages"})
PAGE_SIZE, MAX_PAGES, MAX_KEPT = 100, 100, 1000
#: Pages in a row that Egeria's filtering emptied, read past before the rest counts as not read.
MAX_FILTERED_RUN = 10
#: How many runs back a whole read of the glossary is looked for.
RUNS_READ = 50

# What the last run can say, each kept apart from the others
NOT_RUN, NO_COLUMNS, UNREAD, NO_TERMS, NO_MATCH, FOUND = "not_run", "no_columns", "unread", "no_terms", "no_match", "found"
# One suggestion's state after a Publish
PUBLISHED, NOT_SENT, FAILED, WITHDRAWN = "published", "not_sent", "failed", "withdrawn"
# Where it was written
LINK, ANNOTATION = "link", "annotation"

STAYS_WORDS = ("Suggestions stay in Resource Explorer. A term you confirm goes to Egeria with the next Publish; one you reject "
               "doesn't.")
GONE_WORDS = "no longer suggested"
ALREADY_WORDS = "Already linked in Egeria"


class ReviewRefused(ValueError):
    """A verdict this review cannot record."""


def _now() -> str:
    return datetime.now(UTC).replace(tzinfo=None).isoformat(timespec="seconds")


def _short(exc: Exception) -> str:
    return f"{type(exc).__name__}: {' '.join(str(exc).split())[:200]}"


# ── reading the glossary ────────────────────────────────────────────────────────────────────────────────────────

def _links(element: dict, name: str, far_type: str) -> list[dict]:
    """The elements of `far_type` at the other end of the term's `name` links, leaving out deprecated links."""
    out = []
    for entry in element.get(name) or []:
        far = (entry.get("relatedElement") or {})
        header = far.get("elementHeader") or {}
        status = str((entry.get("relationshipProperties") or {}).get("termAssignmentStatus") or "")
        if (header.get("type") or {}).get("typeName") == far_type and status not in ("DEPRECATED", "OBSOLETE"):
            out.append({"guid": str(header.get("guid") or ""), "qualified_name": str((far.get("properties") or {}).get("qualifiedName") or "")})
    return out


def _term(element: dict) -> dict:
    p = element.get("properties") or {}
    in_glossaries = [str(((m.get("relatedElement") or {}).get("properties") or {}).get("displayName") or "")
                     for m in element.get("memberOfCollections") or []
                     if (((m.get("relatedElement") or {}).get("elementHeader") or {}).get("type") or {}).get("typeName") == "Glossary"]
    classes = (_links(element, "semanticallyAssociatedDefinitions", "DataClass") + _links(element, "meaningForDataElements", "DataClass"))
    return {"guid": str((element.get("elementHeader") or {}).get("guid") or ""), "qualified_name": str(p.get("qualifiedName") or ""),
            "name": str(p.get("displayName") or ""), "aliases": [str(a) for a in p.get("aliases") or []],
            "abbreviation": str(p.get("abbreviation") or ""), "status": str(p.get("contentStatus") or "").upper(),
            "glossaries": [g for g in in_glossaries if g], "class_guids": sorted({c["guid"] for c in classes if c["guid"]}),
            "columns": sorted({c["qualified_name"] for c in _links(element, "meaningForDataElements", "RelationalColumn")} - {""})}


def usable(term: dict) -> bool:
    """A business term to suggest: not Resource Explorer's own, not a draft, not deprecated. No status counts as active."""
    return bool(term["guid"] and term["qualified_name"] and term["status"] in ("", "ACTIVE")
                and not OWN_GLOSSARIES.intersection(term["glossaries"]))


def _manager():
    from pyegeria import GlossaryManager

    from resource_explorer.egeria_clients import current_principal, egeria_client

    return egeria_client(current_principal(), purpose="glossary terms").of(GlossaryManager)


def read_terms(manager=None) -> dict:
    """`{available, partial, reason, terms}`: every term that can be suggested, read as the signed-in person. Never raises: a
    read that failed says why, and one that stopped part way is `partial`."""
    from pyegeria.core._server_client import recording_list_requests

    terms: list[dict] = []
    seen = emptied = 0
    stopped = ""
    try:
        manager = manager or _manager()
        for page in range(MAX_PAGES):
            with recording_list_requests() as sent:
                answer = manager.find_glossary_terms(search_string="*", output_format="JSON", graph_query_depth=1,
                                                     start_from=page * PAGE_SIZE, page_size=PAGE_SIZE)
            # Egeria pages first and filters after: an empty list is a page with nothing this person may see, not the end.
            # pyegeria can answer both with "No elements found", so what Egeria sent is read from its record.
            if answer == [] or sent.get("page") == "empty":
                emptied += 1
                if emptied > MAX_FILTERED_RUN:
                    stopped = f"{emptied} pages in a row held no term you may see, so the rest was not read"
                    break
                continue
            emptied = 0
            if isinstance(answer, str) or not answer:
                return {"available": True, "partial": False, "reason": "", "terms": terms}
            if not isinstance(answer, list):
                raise TypeError("the answer was not a list of terms")
            seen += len(answer)
            terms += [t for t in map(_term, answer) if usable(t)]
        reason = stopped or f"only the first {seen:,} terms were read"
    except Exception as exc:
        log.warning("Egeria's glossary terms could not be read", exc_info=True)
        reason = _short(exc)
    return {"available": bool(seen), "partial": bool(seen), "reason": reason, "terms": terms}


# ── the columns ─────────────────────────────────────────────────────────────────────────────────────────────────

def _database_columns(registry, db) -> list[dict]:
    from resource_explorer.catalogue_gateway import schema_qualified_name, server_name_for
    from resource_explorer.db_review import class_proposals

    classes: dict[tuple, list[tuple[str, str]]] = {}
    for p in class_proposals(registry, db.slug)[1]:                      # full matches only
        classes.setdefault((p["schema"], p["table"], p["column"]), []).append((p["data_class_guid"], p["data_class"]))
    out = []
    for r in registry.query_detail_rows("database_columns", db.slug):
        schema, table, column = (str(r.get(k) or "") for k in ("schema_name", "table_name", "column_name"))
        if table and column:
            qn = f"{schema_qualified_name(server_name_for(db), db.database_name, schema)}::{table}::{column}"
            out.append({"path": f"{schema}.{table}.{column}", "schema": schema, "table": table, "column": column, "column_qn": qn,
                        "classes": classes.get((schema, table, column), [])})
    return out


def _file_columns(registry, fs) -> list[dict]:
    from resource_explorer.fs_review import class_proposals

    classes: dict[tuple, list[tuple[str, str]]] = {}
    for p in class_proposals(registry, fs.slug)[1]:
        if p["match_verdict"] == "matched":                              # a partial match is no reason
            classes.setdefault((p["file"], p["column"]), []).append((p["data_class_guid"], p["data_class"]))
    runs = registry.list_filesystem_file_column_runs(fs.slug)
    rows = registry.list_filesystem_file_columns(fs.slug, runs[0]) if runs else []
    return [{"path": f"{r['file_path']}{SEP}{r['column_name']}", "file": r["file_path"], "column": r["column_name"],
             "classes": classes.get((r["file_path"], r["column_name"]), [])} for r in rows if r.get("column_name")]


# ── the step ────────────────────────────────────────────────────────────────────────────────────────────────────

def run(entity_type: str, entity, registry, *, reader=None) -> dict:
    """Compare the stored columns with Egeria's glossary and keep the suggestions. Returns what was stored, with `words`."""
    columns = _database_columns(registry, entity) if entity_type == "database" else _file_columns(registry, entity)
    catalog = (reader or read_terms)() if columns else {"available": True, "partial": False, "reason": "", "terms": []}
    terms = {t["qualified_name"]: t for t in catalog["terms"]}
    by_path = {c["path"]: c for c in columns}
    found = glossary_match.suggest(
        (glossary_match.Column(c["path"], c["column"], c.get("table", ""), tuple(c["classes"])) for c in by_path.values()),
        (glossary_match.Term(k, t["name"], tuple(t["aliases"]), t["abbreviation"], frozenset(t["class_guids"])) for k, t in terms.items()))
    rows = []
    for s in found:
        c, t = by_path[s.column], terms[s.term]
        rows.append({"key": f"{s.column}{SEP}{s.term}", **{k: v for k, v in c.items() if k != "classes"}, "term": t["name"],
                     "term_guid": t["guid"], "term_qn": s.term, "glossary": ", ".join(t["glossaries"]),
                     "reasons": [r["words"] for r in s.reasons], "already": bool(c.get("column_qn") and c["column_qn"] in t["columns"])})
    out = {"ran_at": _now(), "columns": len(by_path), "terms": len(terms), "available": catalog["available"],
           "partial": catalog["partial"], "reason": catalog["reason"], "suggestions": rows[:MAX_KEPT], "found": len(rows)}
    registry.record_step_run(entity.slug, STEP_KEY, out["ran_at"], entity_type=entity_type, source="resource-explorer",
                             executor="local", metrics=out)
    return {**out, "words": run_words(out)}


def _runs(registry, entity_type: str, slug: str, step_key: str, limit: int) -> list[dict]:
    """Stored under the resource's own slug, which a caller may have been given with hyphens."""
    return registry.query_step_runs(slug=registry._normalize_slug(slug), step_key=step_key, entity_type=entity_type, limit=limit)


def newest_run(registry, entity_type: str, slug: str) -> dict:
    rows = _runs(registry, entity_type, slug, STEP_KEY, 20)
    return next((m for r in rows if (m := r.get("metrics") or {}).get("ran_at") and "suggestions" in m), {})


def review_run(registry, entity_type: str, slug: str) -> dict:
    """The run the review and Publish work from: the newest that read the whole glossary, so a later run that could not check
    takes nothing away. With none, the newest that read part of it. A run that had no columns read no glossary, so it does not
    count while an earlier one had some."""
    runs = [m for r in _runs(registry, entity_type, slug, STEP_KEY, RUNS_READ) if (m := r.get("metrics") or {}).get("ran_at") and "suggestions" in m]
    runs = [m for m in runs if m["columns"]] or runs
    return next((m for m in runs if m["available"] and not m["partial"]), next((m for m in runs if m["available"]), runs[0] if runs else {}))


def run_state(m: dict) -> str:
    if not m:
        return NOT_RUN
    if not m["columns"]:
        return NO_COLUMNS
    if not m["available"]:
        return UNREAD
    if m["suggestions"]:
        return FOUND
    return NO_MATCH if m["terms"] or m["partial"] else NO_TERMS


def run_words(m: dict) -> str:
    """The run in words. "Couldn't check" and "checked in part" are never said as "no match"."""
    state = run_state(m)
    if state in (NOT_RUN, NO_COLUMNS, UNREAD, NO_TERMS):
        return {NOT_RUN: "Not run yet", NO_COLUMNS: "No columns to compare yet: survey first, and profile the data files of a file system",
                UNREAD: f"Couldn't check: {m.get('reason') or 'no reason recorded'}",
                NO_TERMS: "Egeria has no glossary terms to compare with"}[state]
    n = m["found"]
    said = f"{n:,} term{'' if n == 1 else 's'} suggested" if state == FOUND else "No term matches these columns"
    if m["partial"]:
        said = f"Checked against part of the glossary: {m['reason']}" + (f" · {said}" if state == FOUND else "")
    if n > len(m["suggestions"]):
        said += f" · the first {len(m['suggestions']):,} are kept"
    return said


def results(registry, entity_type: str, slug: str) -> dict:
    """The newest run for the question's answer. Terms not read are not measured, never 0."""
    m = newest_run(registry, entity_type, slug)
    if not m:
        return {}
    checked = run_state(m) in (FOUND, NO_MATCH)
    out = {"run_at": m["ran_at"], "words": run_words(m), "columns": m["columns"], "terms": m["terms"],
           "suggested": m["found"] if checked else None,
           "suggestions": [{"column": s["path"], "term": s["term"], "why": "; ".join(s["reasons"])} for s in m["suggestions"]]}
    if not checked:
        out["_not_measured"] = {"suggested": run_words(m)}
    return out


def headline(registry, entity_type: str, slug: str) -> dict | None:
    words = results(registry, entity_type, slug).get("words")
    return {"label": words, "status": "measured"} if words else None


# ── the review ──────────────────────────────────────────────────────────────────────────────────────────────────

def verdicts(registry, entity_type: str, slug: str) -> dict[str, dict]:
    return {ev["locator"]: ev for ev in registry.newest_resource_scope_choices(entity_type, slug, kinds=(KINDS[entity_type],),
                                                                                 choices=(CONFIRM, REJECT))}


def proof_of(registry, entity_type: str, slug: str) -> dict[str, dict]:
    """key -> the latest word on it from any Publish. Each Publish carries every earlier key forward."""
    rows = _runs(registry, entity_type, slug, PUBLISH_KEY, 1)
    return ((rows[0].get("metrics") or {}).get("terms") or {}) if rows else {}


def _place(proof: dict | None, kind: str) -> dict | None:
    return next((p for p in (proof or {}).get("places") or [] if p.get("kind") == kind), None)


def row_words(choice: str, proof: dict | None, already: bool = False) -> str:
    """The one place a row's words about Egeria come from."""
    proof = proof or {}
    state, why = proof.get("state") or "", proof.get("why") or "no reason recorded"
    link, note = _place(proof, LINK), _place(proof, ANNOTATION)
    if choice == REJECT:
        if state == FAILED and link:
            return f"The link could not be withdrawn: {why} · tried again on the next Publish"
        said = [] if not link else ["The link was already deprecated in Egeria" if link.get("elsewhere") else "Link withdrawn" if link.get("withdrawn") else "The link is withdrawn on the next Publish" if link.get("mine")
                                    else "Someone else linked it in Egeria, so it is left alone"]
        return ". ".join(said + (["The earlier note stays in Egeria"] if note else []))
    if choice == CONFIRM:
        if state == PUBLISHED:
            if link:
                return "Linked to the column in Egeria" if link.get("mine") else f"{ALREADY_WORDS} by someone else"
            return "Noted on the file" if (note or {}).get("on") == "file" else "Noted in the report, with the file's path"
        if state == NOT_SENT:
            return "Waits until Egeria lists the column" if proof.get("waiting") else f"Not published: {why}"
        if state == FAILED:
            return f"Not published: {why} · tried again on the next Publish"
        return "Goes with the next Publish"
    return ALREADY_WORDS if already else ""


def _verdict_view(ev: dict | None) -> dict | None:
    return {"verdict": ev["choice"], "by": ev["author"], "at": ev["changed_at"]} if ev else None


def _words(registry, entity_type: str, slug: str):
    """(key, choice, proof, already) -> the row's words about Egeria. A file's column has its note, and perhaps a link too."""
    if entity_type != "filesystem":
        return lambda key, choice, proof, already=False: row_words(choice, proof, already)
    from resource_explorer import file_column_links

    links = file_column_links.held(registry, slug)

    def said(key: str, choice: str, proof: dict | None, already: bool = False) -> str:
        entry, note = links.get(f"{file_column_links.TERM}|{key}"), _place(proof, ANNOTATION)
        if (entry and entry["places"]) or (note and (choice == REJECT or (proof or {}).get("state") == PUBLISHED)):
            return file_column_links.row_words(entry, choice, note)
        return row_words(choice, proof, already)
    return said


def _items(m: dict, held: dict, proof: dict, words) -> list[dict]:
    out = []
    for s in m.get("suggestions") or []:
        ev = held.get(s["key"])
        choice = (ev or {}).get("choice") or ""
        already = bool(s["already"] and not ev and not proof.get(s["key"]))
        out.append({**s, "already": already, "verdict": _verdict_view(ev), "egeria": words(s["key"], choice, proof.get(s["key"]), already)})
    return out


def _counts(items: list[dict]) -> dict:
    n = {c: sum(1 for i in items if (i["verdict"] or {}).get("verdict") == c) for c in (CONFIRM, REJECT)}
    linked = sum(1 for i in items if i["already"])
    return {"proposed": len(items), "confirmed": n[CONFIRM], "rejected": n[REJECT], "already": linked,
            "to_review": len(items) - n[CONFIRM] - n[REJECT] - linked}


def build_review(registry, entity_type: str, slug: str) -> dict:
    """The newest run's suggestions with each one's verdict and Egeria words. RE's own rows: no Egeria call."""
    m, held, proof = review_run(registry, entity_type, slug), verdicts(registry, entity_type, slug), proof_of(registry, entity_type, slug)
    latest = newest_run(registry, entity_type, slug)
    said, words = _words(registry, entity_type, slug), run_words(latest)
    if latest and latest["ran_at"] != m["ran_at"]:
        words += f" · showing the terms suggested on {m['ran_at'][:10]}: {run_words(m)}"
    items = _items(m, held, proof, said)
    here = {i["key"] for i in items}
    gone = [{"key": k, "path": k.rpartition(SEP)[0], "term": k.rpartition(SEP)[2], "words": GONE_WORDS, "verdict": _verdict_view(ev),
             "egeria": "" if ev["choice"] == CONFIRM and not proof.get(k) else said(k, ev["choice"], proof.get(k))}
            for k, ev in held.items() if k not in here]
    return {"kind": KINDS[entity_type], "state": run_state(latest), "words": words, "run": m.get("ran_at") or "", "items": items,
            "gone": gone, "stays": STAYS_WORDS, **_counts(items)}


def save_verdict(registry, entity_type: str, slug: str, *, key: str, verdict: str, author: str) -> dict:
    """Record one signed verdict, in Resource Explorer only."""
    if verdict not in (CONFIRM, REJECT):
        raise ReviewRefused("a verdict is confirm or reject")
    m = review_run(registry, entity_type, slug)
    before = next((i for i in _items(m, verdicts(registry, entity_type, slug), proof_of(registry, entity_type, slug),
                                          _words(registry, entity_type, slug)) if i["key"] == key), None)
    if before is None:
        raise ReviewRefused(f"'{key}' is not suggested now")
    if before["already"]:
        raise ReviewRefused("Egeria already links this column to this term")
    registry.append_resource_scope_event(entity_type, slug, locator=key, kind=KINDS[entity_type], choice=verdict, source="proposal",
                                         proposal_rule=m["ran_at"], author=author)
    items = _items(m, verdicts(registry, entity_type, slug), proof_of(registry, entity_type, slug), _words(registry, entity_type, slug))
    return {"kind": KINDS[entity_type], "item": next(i for i in items if i["key"] == key), **_counts(items)}


# ── what the next Publish sends ─────────────────────────────────────────────────────────────────────────────────

def send_plan(registry, entity_type: str, slug: str) -> tuple[list[dict], list[dict]]:
    """(the confirmed suggestions, the rejected ones whose link Resource Explorer made and has not withdrawn)."""
    m, held, proof = review_run(registry, entity_type, slug), verdicts(registry, entity_type, slug), proof_of(registry, entity_type, slug)
    confirmed = [{**s, "verdict": _verdict_view(held[s["key"]])} for s in m.get("suggestions") or []
                 if (held.get(s["key"]) or {}).get("choice") == CONFIRM]
    withdraw = []
    for k, ev in held.items():
        place = _place(proof.get(k), LINK)
        if ev["choice"] == REJECT and place and place.get("mine") and not place.get("withdrawn"):
            withdraw.append({"key": k, "column_guid": place["element"], "term_guid": place["term"]})
    return confirmed, withdraw


def has_work(registry, entity_type: str, slug: str) -> bool:
    return any(send_plan(registry, entity_type, slug))


def waiting(registry, entity_type: str, slug: str) -> int:
    """How many terms the next Publish would send or withdraw."""
    from resource_explorer import file_column_links

    confirmed, withdraw = send_plan(registry, entity_type, slug)
    proof = proof_of(registry, entity_type, slug)
    n = sum(1 for c in confirmed if (proof.get(c["key"]) or {}).get("state") != PUBLISHED) + len(withdraw)
    return n + (file_column_links.to_withdraw(registry, slug, file_column_links.TERM) if entity_type == "filesystem" else 0)


def to_note(registry, slug: str) -> bool:
    """Whether a file system has a confirmed term that no Publish has noted yet."""
    confirmed, _ = send_plan(registry, "filesystem", slug)
    proof = proof_of(registry, "filesystem", slug)
    return any((proof.get(c["key"]) or {}).get("state") != PUBLISHED for c in confirmed)


def _term_refused(expert, term_guid: str) -> str:
    """Why this term can't be sent now, or "": it is read again just before the write."""
    try:
        state, detail = dva.class_state(expert, term_guid, type_name="GlossaryTerm", what="glossary term")
    except dva.CouldNotCheck as exc:
        return f"couldn't check the term: {exc}"
    return {"ok": "", "absent": "the term is no longer in Egeria", "not_a_class": f"it is now a {detail or 'different element'}, not a glossary term",
            "not_active": f"the term is {'a draft' if detail == 'DRAFT' else detail.lower()} in Egeria"}[state]


class _Proof:
    """The Publish's record: this press's results, and every earlier key carried forward."""

    def __init__(self, registry, entity_type: str, slug: str) -> None:
        self.registry, self.entity_type, self.slug, self.at = registry, entity_type, slug, _now()
        self.terms, self.results = dict(proof_of(registry, entity_type, slug)), []

    def note(self, key: str, state: str, places: list[dict] | None = None, **extra) -> None:
        """`places` None keeps what an earlier Publish wrote: a write that did not happen removes nothing from Egeria."""
        kept = (self.terms.get(key) or {}).get("places") or [] if places is None else places
        self.terms[key] = {"state": state, "places": kept, "at": self.at, **extra}
        self.results.append({"key": key, "state": state, **extra})

    def save(self, **extra) -> dict:
        out = {"at": self.at, "terms": self.terms, "results": self.results, **extra}
        self.registry.record_step_run(self.slug, PUBLISH_KEY, self.at, entity_type=self.entity_type, source="egeria-published",
                                      executor="local", metrics=out)
        return out


def publish_database(surveyor, db, registry) -> dict:
    """Link each confirmed column to its term, and withdraw the links that were rejected since. One failure stops no other."""
    from resource_explorer.egeria_linkage import guard_linkage
    from resource_explorer.private_publish import refuse_unsupported_private

    name = db.display_name or db.slug
    refuse_unsupported_private(registry, "database", db.slug, name=name)
    confirmed, withdraw = send_plan(registry, "database", db.slug)
    proof = _Proof(registry, "database", db.slug)
    with guard_linkage(registry, "database", db.slug, name, db.egeria_asset_guid or ""):
        expert = surveyor._metadata_expert_client()
        for c in confirmed:
            try:
                column = surveyor._find_element_guid(c["column_qn"])
            except Exception as exc:  # noqa: BLE001 -- said on the row
                proof.note(c["key"], NOT_SENT, why=f"couldn't check whether Egeria lists the column ({type(exc).__name__})")
                continue
            if not column:
                proof.note(c["key"], NOT_SENT, waiting=True, why="Egeria does not list the column yet")
                continue
            if why := _term_refused(expert, c["term_guid"]):
                proof.note(c["key"], NOT_SENT, why=why)
                continue
            _link(proof, surveyor, expert, c, column, f"{semantic_assignment.SOURCE} · {review_run(registry, 'database', db.slug)['ran_at']}")
        for w in withdraw:
            _withdraw(proof, expert, w)
    return proof.save()


def _link(proof: _Proof, surveyor, expert, c: dict, column_guid: str, source: str) -> None:
    from pyegeria import ClassificationExplorer

    props = semantic_assignment.link_properties(steward=str((c["verdict"] or {}).get("by") or ""), source=source, notes="; ".join(c["reasons"]))
    ours = _withdrawn_here(_place(proof.terms.get(c["key"]), LINK))
    try:
        done = semantic_assignment.link(surveyor._clients().of(ClassificationExplorer), expert, column_guid=column_guid,
                                        term_guid=c["term_guid"], properties=props, withdrawn_here=ours)
    except semantic_assignment.CouldNotCheck as exc:
        proof.note(c["key"], NOT_SENT, why=f"couldn't check: {exc}")
    except semantic_assignment.AssignmentFailed as exc:
        # It may have landed, so where it would be is kept: a later reject looks for it there. One we withdrew stays ours to restore.
        proof.note(c["key"], FAILED, [{"kind": LINK, "element": column_guid, "term": c["term_guid"], "guid": "", "mine": True,
                                       **({"sent": True} if ours else {})}], why=str(exc)[:400])
    else:
        if done["outcome"] == semantic_assignment.OTHERS_DEPRECATED:
            proof.note(c["key"], NOT_SENT, why="someone deprecated this link in Egeria")
        else:
            proof.note(c["key"], PUBLISHED, [{"kind": LINK, "element": column_guid, "term": c["term_guid"], "guid": done["relationship_guid"],
                                              "mine": done["mine"]}], outcome=done["outcome"])


def _withdrawn_here(place: dict | None) -> bool:
    """Whether Resource Explorer withdrew this link itself, or sent a withdrawal it could not read back. One a person deprecated
    first is theirs to restore."""
    return bool(place and (place.get("sent") or (place.get("withdrawn") and not place.get("elsewhere"))))


def _withdraw(proof: _Proof, expert, w: dict) -> None:
    try:
        done = semantic_assignment.withdraw(expert, column_guid=w["column_guid"], term_guid=w["term_guid"])
    except (semantic_assignment.CouldNotCheck, semantic_assignment.AssignmentFailed) as exc:
        sent = {"sent": True} if isinstance(exc, semantic_assignment.NotReadBack) else {}
        proof.note(w["key"], FAILED, [({**p, **sent} if p["kind"] == LINK else p) for p in proof.terms[w["key"]]["places"]], why=str(exc)[:400])
        return
    if semantic_assignment.never_landed(_place(proof.terms[w["key"]], LINK), done["outcome"]):       # nothing changed: not a result
        kept = [p for p in proof.terms[w["key"]]["places"] if p["kind"] != LINK]
        proof.terms[w["key"]] = {"state": WITHDRAWN, "places": kept, "at": proof.at}
        return
    places = [(semantic_assignment.withdrawn_place(p, done["outcome"]) if p["kind"] == LINK else p) for p in proof.terms[w["key"]]["places"]]
    proof.note(w["key"], WITHDRAWN, places, outcome=done["outcome"])


def publish_files(surveyor, fs, registry) -> dict:
    """One `SemanticAnnotation` for each confirmed term of a file's column that no earlier Publish wrote. The link to the column
    itself is `file_column_links'."""
    confirmed, _ = send_plan(registry, "filesystem", fs.slug)
    proof = _Proof(registry, "filesystem", fs.slug)
    todo, report = [], {}
    surveyor.connect()
    expert = surveyor._metadata_expert_client()
    for c in confirmed:
        if (proof.terms.get(c["key"]) or {}).get("state") == PUBLISHED:
            continue
        if why := _term_refused(expert, c["term_guid"]):
            proof.note(c["key"], NOT_SENT, why=why)
        else:
            todo.append(c)
    if todo:
        report = surveyor.publish_confirmed_terms(fs, review_run(registry, "filesystem", fs.slug)["ran_at"], todo, registry)
        for bad in report["not_sent"]:
            proof.note(bad["key"], NOT_SENT, why=bad["why"])
        for a in report["annotations"]:
            if a["guid"] or a.get("why"):
                proof.note(a["key"], PUBLISHED, [{"kind": ANNOTATION, "guid": a["guid"], "on": "file" if a.get("data_file") and a["guid"] else "report",
                                                  "element": a.get("data_file") or "", "report": report["report_guid"]}])
            else:
                proof.note(a["key"], FAILED, why="Egeria returned no annotation")
    return proof.save(report_guid=report.get("report_guid") or "")


def publish_outcome(proof: dict) -> tuple[str, str]:
    """(state, words) of one Publish's terms, for its step: "done", "skipped" or partly sent."""
    from resource_explorer.single_publish import PARTLY_SENT

    rows = proof["results"]
    later = [r for r in rows if r.get("waiting")]
    bad = [r for r in rows if r["state"] in (FAILED, NOT_SENT) and not r.get("waiting")]
    words = [f"{len(bad)} glossary term{'' if len(bad) == 1 else 's'} not published: {bad[0]['why']}"] if bad else []
    for state, said in ((PUBLISHED, "in Egeria"), (WITHDRAWN, "withdrawn")):
        if n := sum(1 for r in rows if r["state"] == state):
            words.append(f"{n} glossary term{'' if n == 1 else 's'} {said}")
    if later:
        words.append(f"{len(later)} glossary term{'' if len(later) == 1 else 's'} waiting until Egeria lists the column")
    went = len(rows) - len(later) - len(bad)
    return PARTLY_SENT if bad else "done" if went else "skipped", " · ".join(words) or "nothing new"
