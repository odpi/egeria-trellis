"""T71-4 slice a: what the Start page says about each resource, from reads RE already makes.

Start (design TR-71 §2A) opens after sign-in with one card per resource in scope. This module answers it in two
calls, so the page can draw before the slower numbers arrive:

- `cards()` lists the resources in scope with what each one is. It makes one query per kind, plus one batched
  "hidden from my working set" read per kind, and never anything per resource.
- `card()` fills one card: at most 3 numbers, the survey status line, at most 3 "needs you" lines (each a count
  and the place it is done), the one primary button, and whether a run is in flight. Every number comes from one
  existing read (TR-107 P1). A number that would cost more is "not counted yet"; a reader that fails says "could
  not be read" on its own line and never blocks the others.

Absence is never a zero (design C1, TR-107 P1): a number's `state` is one of `counted`, `none_found` (counted, and
it is 0), `not_surveyed` (the step that would count it never ran), `not_counted_yet` (it is not read here, as it
would cost more than one read), `not_reported` (open data: the publisher did not say) or `could_not_read`. Each state has its own words.

No new store and no new tables: every read below is an existing registry or module reader.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime

from resource_explorer import project_moved, repo_read_again

log = logging.getLogger(__name__)

# The UI's kind words (kind-names.js) and the registry's entity_type for each.
KINDS = ("repo", "db", "filesystem", "open_data")
ENTITY_TYPE = {"repo": "repo", "db": "database", "filesystem": "filesystem", "open_data": "open_data"}
UI_KIND = {v: k for k, v in ENTITY_TYPE.items()}
KIND_PLURAL = {"repo": "repositories", "db": "databases", "filesystem": "file systems", "open_data": "open data"}

# Number states and their words.
COUNTED, NONE_FOUND, NOT_SURVEYED, NOT_COUNTED_YET, NOT_MATCHED, COULD_NOT_READ, NOT_REPORTED = (
    "counted", "none_found", "not_surveyed", "not_counted_yet", "not_matched", "could_not_read", "not_reported")
# Each absence says which step has not happened, so it reads as an answer and points at what would fill it:
# not surveyed (no survey at all), not counted yet (surveyed, this number not taken), not matched yet (surveyed,
# data classes not matched), none found (looked, and there were none).
# W2b H-6: a match older than the newest survey answers for an earlier survey, so it is not "none found" (nor a count
# of the survey shown): it is not matched since.
MATCH_OLDER = "match_older"
STATE_WORDS = {NONE_FOUND: "none found", NOT_SURVEYED: "not surveyed yet", NOT_COUNTED_YET: "not counted yet",
               NOT_MATCHED: "data classes not matched yet", COULD_NOT_READ: "could not be read",
               NOT_REPORTED: "not reported by the publisher", MATCH_OLDER: "not matched since the last survey"}


def match_predates_survey(matched_at, surveyed_at) -> bool:
    """W2b H-6: whether the newest data-class match ran before the newest survey, to the second. Both are read by
    parse_time, as _newer reads them: an Egeria survey time can be in Java's date form or carry a zone offset, and
    neither orders as a string. A time that does not parse is not older, so it never hides a match."""
    m, sv = parse_time(matched_at), parse_time(surveyed_at)
    if m is None or sv is None:
        return False
    return m.replace(microsecond=0) < sv.replace(microsecond=0)

# Button states. The overview press uses the same words as the Scouting press (fs-stage-survey.js), by the project
# owner's decision of 2026-12-07.
OVERVIEW, REVIEW, PUBLISH, SURVEY_AGAIN, REIMPORT, UP_TO_DATE = (
    "overview", "review", "publish", "survey_again", "reimport", "up_to_date")
MATCH, UNREAD = "match", "could_not_read"
BUTTON_WORDS = {OVERVIEW: "Get a quick overview", REVIEW: "Review", PUBLISH: "Publish", SURVEY_AGAIN: "Survey again",
                REIMPORT: "Re-import", UP_TO_DATE: "Up to date", MATCH: "Match data classes", UNREAD: "Could not read"}
#: A card part of which could not be read is never "Up to date": it says so, and offers the workbench.
UNREAD_WORDS = "Part of this card could not be read, so it may not be up to date. Open it in the workbench."
#: Surveyed but never matched: the card's "data classes not matched yet" and its button say the same thing. The match is
#: the workbench's own press: a file system's queued "match-classes" press, a database's `data_class_match` analysis.
MATCH_RUNS = {"filesystem": "filesystem_match", "db": "database_match"}
MATCH_STEPS = {"filesystem": [{"kind": "press", "press": "match-classes", "label": "Match data classes"}],
               "db": [{"kind": "analysis", "analysis_id": "data_class_match", "label": "Match data classes"}]}
NO_OVERVIEW_WORDS = "There is no quick overview for this kind yet. Survey it in the workbench."
#: A file system whose Scouting survey Egeria would lead and that has no root folder in Egeria yet: the overview alone is
#: refused (native_survey_run.FS_NEEDS_ROOT_ASSET), so the card's one press attaches the root folder first, then runs
#: the overview, and says so in its label (project owner, 2026-12-10: one labelled combined press). The first press on
#: Start that writes to Egeria.
ATTACH_OVERVIEW_WORDS = "Attach to Egeria, then get a quick overview"
NO_SURVEY_AGAIN_WORDS = "This kind cannot be surveyed again from Resource Explorer Home yet. Survey it in the workbench."
NO_REIMPORT_WORDS = ("This dataset was not imported from a portal, so there is no portal to re-import it from. "
                     "Open it in the workbench.")
#: What a stale card's button runs: the same press as the overview for a repository or file system, and for open data
#: the existing one-dataset re-read from its portal (`external_data_scout`, open_data/queued.py).
REIMPORT_RUN = "open_data_reimport"

# The singular of each number's label, so a count of 1 reads "1 file", not "1 files".
LABEL_ONE = {"files": "file", "data files": "data file", "kinds of data found": "kind of data found",
             "tables": "table", "columns": "column", "files written here": "file written here",
             "formats offered": "format offered"}

# Activity statuses that mean a run is still going (registry ActivityEntry, fs-press-queue.js:47). Not `pending`: the
# only activity rows written with it are a publish waiting for a private investigation's owner (private_publish
# WAITING_STATUS), which is a wait, not a run, and an RFA, which is a request; a card shows a wait as its own line
# (`publish_waits`) and never polls for it. The third (review of #1248): the CLI's database survey (cli/main.py,
# `survey database`) writes `pending` when Egeria's own survey is still working. That IS a real run, but nothing on
# Resource Explorer's side ever settles that row (no follower reads Egeria's result back into it), so counted as live
# the card would say "running" forever. The card shows it as neither running nor failed; its own row in the activity
# log still says it was pending.
LIVE_STATUSES = frozenset({"running", "queued", "claimed", "submitted"})
FAILED_STATUSES = frozenset({"error", "failed"})

#: Dispositions Start hides until asked (slice d): the page lists them, and its disposition chips leave them off by
#: default, as the sidebar's list leaves them out.
HIDDEN_BY_DEFAULT_DISPOSITIONS = ("abandoned", "ignored")
UNDECIDED = "undecided"
#: The dispositions that mean someone has taken the resource on. Only for these does "not published yet" put a card
#: in Needs you (the project owner's walk of 2026-12-08); for the rest it stays a plain line on the card. Review
#: items and a card that could not be read count whatever the disposition.
TAKEN_ON_DISPOSITIONS = ("investigating", "using", "tracking")
#: A head's `disposition_state`: a disposition was read, the read failed, or the kind has none.
DISPOSITION_SET, DISPOSITION_UNREAD, DISPOSITION_NONE = "set", "could_not_read", "none"
SURVEY, IMPORT = "survey", "import"


# ── when it was last imported and surveyed, and whether that is stale ──────────────────────────────────────────

def parse_time(value) -> datetime | None:
    """A stored time as an aware UTC datetime, or None for anything that is not a date ("not_reported", empty, junk).
    A date with no zone is read as UTC."""
    text = str(value or "").strip()
    if not text:
        return None
    if text[0] not in "0123456789":
        return _java_date(text)
    try:
        got = datetime.fromisoformat(text)
    except ValueError:
        return None
    return got if got.tzinfo else got.replace(tzinfo=UTC)


def _java_date(text: str) -> datetime | None:
    """Java's Date.toString() ("Sun Nov 29 15:25:54 GMT 2026"), the form an Egeria report's times can come back in (the
    read-back keeps a string time as given, native_survey_run._iso). Only a UTC zone (GMT/UTC) is read; any other zone
    name is ambiguous, so it is not a date here, never a guess."""
    parts = text.split()
    if len(parts) != 6 or parts[4] not in ("GMT", "UTC"):
        return None
    try:
        return datetime.strptime(" ".join(parts[:4] + parts[5:]) + " +0000", "%a %b %d %H:%M:%S %Y %z")
    except ValueError:
        return None


def _day(t: datetime) -> str:
    return t.strftime("%Y-%m-%d")


def staleness(kind: str, *, surveyed_at=None, imported_at=None, source_modified_at=None, now: datetime | None = None,
              limits=None, import_unread: bool = False, source_changed: dict | None = None) -> dict:
    """Whether a resource's survey or import is out of date, and why, in this order (brief T71-4 walk-2 §5):

    - a Check for changes made since then found the source changed (`source_changed`, change_check.notice): re-import
      for open data, survey again for every other kind;
    - surveyed before the current data arrived (survey older than the import): survey again;
    - imported before the source last changed, where the source reports a modified date: re-import;
    - older than the limit for that fact and kind (`StartSettings`, 30 days by default): survey again or re-import.

    A fact that never happened is never stale (never surveyed is the "not surveyed" state, not a stale one). Where
    the source reports no modified date, `source_words` says so; nothing is guessed.

    For open data, the stored `modified` is refreshed by a look at the portal: the re-import (external_data_scout) and
    the refresh look (external_change), both through `OpenDataStore.update_scouted`. The import time is the import or
    the last re-import (`imported_at`), never the refresh look, so a refresh that finds the source changed since the
    last import makes the dataset stale, with Re-import as the fix.

    `import_unread`: the last re-import could not be read, so `imported_at` is the original import. Only "the source
    changed after it" is said (Re-import stays offered); the import's age is not known, so no age rule applies to it.
    Returns
    `{"stale", "fix" ("survey"|"import"|None), "why", "source_words"}`, and `source_changed` True when a check is why."""
    if limits is None:
        from resource_explorer.config import get_config

        limits = get_config().start
    now = now or datetime.now(UTC)
    surveyed, imported, source = parse_time(surveyed_at), parse_time(imported_at), parse_time(source_modified_at)
    out = {"stale": False, "fix": None, "why": "", "source_words": ""}
    if imported is not None and source is None:
        out["source_words"] = "the source gives no modified date"

    def stale(fix: str, why: str) -> dict:
        return {**out, "stale": True, "fix": fix, "why": why}

    if source_changed and (surveyed is not None or imported is not None):
        at = parse_time(source_changed.get("checked_at"))
        return {**stale(IMPORT if kind == "open_data" else SURVEY,
                        f"checked {_day(at) if at else 'since then'}, {source_changed['words']}"), "source_changed": True}
    if surveyed is not None and imported is not None and surveyed < imported:
        return stale(SURVEY, f"surveyed {_day(surveyed)}, before the data imported {_day(imported)}")
    if imported is not None and source is not None and imported < source:
        if import_unread:
            return stale(IMPORT, f"the source changed {_day(source)}, after the original import {_day(imported)}; "
                                 "the last re-import could not be read")
        return stale(IMPORT, f"the source changed {_day(source)}, after the last import {_day(imported)}")
    for fact, at in ((IMPORT, None if import_unread else imported), (SURVEY, surveyed)):
        limit = limits.stale_days(fact, kind) if at is not None else None
        if limit and (now - at).days > limit:
            verb = "imported" if fact == IMPORT else "surveyed"
            # The limit goes with it for the hover: "46 days ago, more than 30 days" said the same thing twice.
            return {**stale(fact, f"{verb} {(now - at).days} days ago"), "limit_days": limit}
    return out


# ── numbers ─────────────────────────────────────────────────────────────────────────────────────────────────────

def number(label: str, value: int | None = None, state: str = COUNTED) -> dict:
    """One card number. A counted 0 is `none_found`, never a bare 0 standing in for "not looked". `label_one` is the
    label for a count of exactly 1."""
    if state == COUNTED:
        if value is None:
            state = NOT_SURVEYED
        elif int(value) == 0:
            state = NONE_FOUND
    words = f"{int(value):,}" if state == COUNTED else STATE_WORDS[state]
    return {"label": label, "label_one": LABEL_ONE.get(label, label),
            "value": int(value) if state in (COUNTED, NONE_FOUND) else None, "state": state, "words": words}


def _read(label: str, fn, kind: str, slug: str):
    """Run one reader; a failure is said on its own line (state could_not_read), never raised."""
    try:
        return fn()
    except Exception:
        log.warning("Start: %s for %s %s could not be read", label, kind, slug, exc_info=True)
        return COULD_NOT_READ


def _num(label: str, fn, kind: str, slug: str) -> dict:
    got = _read(label, fn, kind, slug)
    if got == COULD_NOT_READ:
        return number(label, state=COULD_NOT_READ)
    if isinstance(got, dict):           # a reader that already chose its state
        return got
    return number(label, got)


# ── the card list ───────────────────────────────────────────────────────────────────────────────────────────────

def _attr(obj, name: str, default=""):
    return (getattr(obj, name, None) if not isinstance(obj, dict) else obj.get(name)) or default


def _head(kind: str, slug: str, name: str, *, owner: str = "", owner_words: str = "", looked_at: str = "",
          description: str | None = "", disposition: str | None = UNDECIDED, disposition_state: str = DISPOSITION_SET,
          surveyed_at: str = "", imported_at: str = "", source_modified_at: str = "", import_unread: bool = False) -> dict:
    return {"kind": kind, "slug": slug, "name": name or slug,
            # The resource's disposition as the sidebar shows it (no row is "undecided"); None when it could not be
            # read (`disposition_state` "could_not_read") or the kind has none ("none").
            "disposition": disposition,
            "disposition_state": disposition_state if disposition is None else DISPOSITION_SET,
            # When it was last surveyed, None for never (Start's "time since last survey" order).
            "surveyed_at": surveyed_at or None,
            # When its data was last imported (open data: imported, or read again from its portal since), None for a
            # kind with no import (Start's "time since last import" order). Never merged with the survey time.
            "imported_at": None if import_unread else (imported_at or None),
            # The last re-import could not be read: the screen says so (IMPORT_UNREAD_WORDS), never "not imported".
            "import_unread": import_unread,
            # When the source says it last changed, where it says (open data portals often do), else None.
            "source_modified_at": source_modified_at if parse_time(source_modified_at) else None,
            # No resource kind records an owner yet; open data records who imported it.
            "owner": owner or None, "owner_words": owner_words or owner or "no owner recorded",
            "last_looked_at": looked_at or None,
            "described": None if description is None else bool((description or "").strip()),
            "workbench": {"type": kind, "resource": slug}}


def cards(registry, *, user_id: str | None = None, members: list[dict] | None = None, open_data_store=None) -> dict:
    """`{"cards": [...], "unread": [...]}`: the resources in scope, what each one is, in kind order then name, and the
    kinds whose list could not be read (each logged, and named so the page says so rather than showing none).
    `members` is the current investigation's working set (`list_investigation_members`), None for everything the
    viewer may see."""
    unread: list[str] = []
    scope = None
    if members is not None:
        scope = {(UI_KIND.get(m.get("entity_type"), ""), m.get("entity_slug")) for m in members}

    def wanted(kind: str, slug: str) -> bool:
        return scope is None or (kind, slug) in scope

    out: list[dict] = []

    def hidden(kind: str, slugs: list[str]) -> dict:
        if scope is not None or not slugs:      # an investigation's own working set is shown whole
            return {}
        return registry.get_working_set_hidden_for_entities(ENTITY_TYPE[kind], slugs, user_id=user_id)

    def dispositions(kind: str, slugs: list[str]) -> dict:
        """slug -> disposition, one read per kind. A read that fails leaves every disposition unknown (None), so
        no resource is filed under a disposition it may not have; the list itself still shows."""
        if not slugs:
            return {}
        try:
            got = registry.get_dispositions_for_entities(ENTITY_TYPE[kind], slugs)
        except Exception:
            log.warning("Start: the %s dispositions could not be read", kind, exc_info=True)
            return {s: None for s in slugs}
        return {s: ((got.get(s) or {}).get("disposition") or UNDECIDED) for s in slugs}

    try:
        repos = [p for p in registry.list_all() if wanted("repo", p.slug)]
        slugs = [p.slug for p in repos]
        disp = dispositions("repo", slugs)
        hide = hidden("repo", slugs)
        for p in repos:
            if hide.get(p.slug):
                continue
            out.append(_head("repo", p.slug, _attr(p, "display_name"), description=_attr(p, "description"),
                             looked_at=_attr(p, "last_surveyed_at") or _attr(p, "last_indexed_at"),
                             disposition=disp.get(p.slug), disposition_state=DISPOSITION_UNREAD,
                             surveyed_at=_attr(p, "last_surveyed_at")))
    except Exception:  # named in `unread`, so the page says it could not be listed
        log.warning("Start: the repositories could not be listed", exc_info=True)
        unread.append("repo")
    for kind, lister in (("db", registry.list_databases), ("filesystem", registry.list_filesystems)):
        try:
            rows = [r for r in lister() if wanted(kind, r.slug)]
            hide = hidden(kind, [r.slug for r in rows])
            disp = dispositions(kind, [r.slug for r in rows])
            for r in rows:
                if not hide.get(r.slug):
                    at = _attr(r, "last_surveyed_at")
                    if kind == "filesystem":
                        # The same newest survey the card shows (an Egeria-led one never moves the row); a failed read
                        # keeps the row's own time, and the card says what could not be read.
                        eg_at = _read("Egeria's Folder Survey", lambda s=r.slug: egeria_folder_survey_at(registry, s),
                                      kind, r.slug)
                        if eg_at != COULD_NOT_READ and _newer(eg_at, at):
                            at = eg_at
                    out.append(_head(kind, r.slug, _attr(r, "display_name"), description=_attr(r, "description"),
                                     looked_at=at, disposition=disp.get(r.slug),
                                     disposition_state=DISPOSITION_UNREAD, surveyed_at=at))
        except Exception:  # named in `unread`
            log.warning("Start: the %s list could not be read", kind, exc_info=True)
            unread.append(kind)
    try:
        if open_data_store is None:
            from resource_explorer.open_data.store import OpenDataStore

            open_data_store = OpenDataStore(registry)
        rows = [d for d in open_data_store.list_datasets() if wanted("open_data", d.get("slug"))]
        # Open data has dispositions like every other kind (project owner, 2026-12-08), in the same store; a dataset
        # nobody has decided on is undecided.
        disp = dispositions("open_data", [d["slug"] for d in rows])
        again = reimported_at(registry, [d["slug"] for d in rows])
        for d in rows:
            # Open data has no description field: `described` is None (not asked), never False.
            by = d.get("imported_by") or ""
            out.append(_head("open_data", d["slug"], d.get("title") or "", owner=by,
                             owner_words=f"imported by {by}" if by else "",
                             looked_at=d.get("imported_at") or "", description=None, disposition=disp.get(d["slug"]),
                             disposition_state=DISPOSITION_UNREAD,
                             # Open data is imported, never surveyed: no survey time (its import is not one).
                             surveyed_at="", import_unread=again is None,
                             imported_at=imported_at(d, None if again is None else again.get(d["slug"], "")),
                             source_modified_at=str(d.get("modified") or "")))
    except Exception:  # named in `unread`
        log.warning("Start: the open data could not be listed", exc_info=True)
        unread.append("open_data")
    order = {k: i for i, k in enumerate(KINDS)}
    out.sort(key=lambda c: (order[c["kind"]], c["name"].lower()))
    return {"cards": nest_children(registry, out, folded=scope is None), "unread": unread}


def nest_children(registry, heads: list[dict], *, folded: bool) -> list[dict]:
    """P1: a sub-resource sits under its parent. Every parent's head carries `children` ([{slug, name}], Start's
    "Resources inside it: N" line) and every child's carries `parent` ({slug, name}). `folded` (the everything view): a child
    whose parent is listed is not a card of its own, so a parent with many parts never fills the first view (the
    SECTION_LIMIT gate); it is reached from the parent's line. An investigation's view shows each member as its own
    card, whether or not its parent is a member. A failed read of the links is logged and nests nothing."""
    try:
        links = registry.list_resource_parent_links("filesystem")
    except Exception:
        log.warning("Start: the sub-resource links could not be read", exc_info=True)
        return heads
    if not links:
        return heads
    by = {(h["kind"], h["slug"]): h for h in heads}
    names = {h["slug"]: h["name"] for h in heads if h["kind"] == "filesystem"}
    folded_out: set[str] = set()
    for link in sorted(links, key=lambda x: x["parent_locator"]):
        child = by.get(("filesystem", link["entity_slug"]))
        parent = by.get((link["parent_kind"], link["parent_slug"]))
        if child is not None:
            child["parent"] = {"slug": link["parent_slug"], "name": names.get(link["parent_slug"]) or link["parent_slug"]}
        if parent is not None:
            parent.setdefault("children", []).append(
                {"slug": link["entity_slug"], "name": names.get(link["entity_slug"]) or link["entity_slug"],
                 "locator": link["parent_locator"]})
            if folded and child is not None:
                folded_out.add(link["entity_slug"])
    return [h for h in heads if not (h["kind"] == "filesystem" and h["slug"] in folded_out)]


#: The re-import's stored result: a successful run of the one-dataset re-read keeps one (a failed one raises).
REIMPORT_STEP = "external_data_scout"


def reimported_at(registry, slugs: list[str]) -> dict | None:
    """slug -> the last re-import's time, one read for all; None when the read fails (`imported_at` then falls back)."""
    try:
        return registry.latest_step_measured_at("open_data", REIMPORT_STEP, slugs)
    except Exception:
        log.warning("Start: open data's last re-imports could not be read", exc_info=True)
        return None


IMPORT_UNREAD_WORDS = "import time could not be read"


def imported_at(d: dict, reimported: str | None = "") -> str:
    """When a dataset's data last came in: its import or its last re-import (project owner, 2026-12-08), whichever is
    later. Not `retrieved_at`: the refresh look (external_change) moves that too, with the stored `modified`, and a
    look is not an import. `reimported` is "" for a dataset never re-imported and None when that could not be read:
    then this is the original import only, and callers say the import time could not be read (IMPORT_UNREAD_WORDS)
    rather than show it, or the last look's time, as the last import."""
    times = [(parse_time(d.get("imported_at")), str(d.get("imported_at")))]
    if reimported:
        times.append((parse_time(reimported), str(reimported)))
    times = [t for t in times if t[0] is not None]
    return max(times)[1] if times else ""


# ── one card's detail ───────────────────────────────────────────────────────────────────────────────────────────

# A database's and a file system's data-class matches are reviewed, confirmed and sent on Curate's Structure tab
# (T71-6 S1), not on Describe: their "needs you" lines and the Review button open that tab (T71-6 S6).
DATA_CLASSES_TAB = "curate_structure"


def _link(kind: str, slug: str, *, stage: str = "curate", tab: str | None = "curate_describe",
          section: str = "") -> dict:
    """Where a "needs you" line is done: the workbench URL parts (`type`, `resource`, `stage`, `tab`) and the section
    on that tab. open_data has no Curate tabs, so its links name the stage only."""
    link = {"type": kind, "resource": slug, "stage": stage}
    if tab and kind != "open_data":
        link["tab"] = tab
    if section:
        link["section"] = section
    return link


def _need(count: int, one: str, many: str, link: dict) -> dict:
    return {"count": count, "words": f"{count:,} {one if count == 1 else many}", "link": link}


def _detail_of(row: dict) -> dict:
    detail = row.get("detail")
    if isinstance(detail, str):
        try:
            detail = json.loads(detail)
        except ValueError:
            detail = None
    return detail if isinstance(detail, dict) else {}


def _failure_words(row: dict) -> str:
    """Why one finished activity row failed, in its own words (`detail.error`, else its summary)."""
    from resource_explorer.native_survey_run import current_refusal_words

    why = str(_detail_of(row).get("error") or "").strip()
    return current_refusal_words(why or str(row.get("summary") or "").strip()) or "no reason recorded"


def _overview_failures(rows: list[dict], steps: tuple) -> str:
    """The newest step-by-step overview's failures, when the newest row is one of its steps: "N of M steps failed:
    <step>: <why>; ...", or "" when none failed. The overview is several runs, one per step; reading only the newest
    row lost a failed middle step once a later step succeeded (review of #1205). The newest overview is the run of
    newest rows that are its steps, each step once and in step order read backwards (the steps run in order), so a
    part-finished overview is never joined to an older one's later steps."""
    labels = dict(steps)
    order = {a: i for i, (a, _) in enumerate(steps)}
    batch: list[dict] = []
    last = len(steps)
    for r in rows:
        aid = str(_detail_of(r).get("analysis_id") or "")
        if aid not in labels or order[aid] >= last:
            break
        last = order[aid]
        batch.append(r)
    failed = [r for r in batch if (r.get("status") or "") in FAILED_STATUSES]
    if not failed:
        return ""
    parts = [f"{labels[str(_detail_of(r).get('analysis_id'))]}: {_failure_words(r)}" for r in reversed(failed)]
    return f"{len(failed)} of {len(steps)} steps failed: " + "; ".join(parts)


def _looked(registry, kind: str, slug: str, count: int) -> list[dict]:
    """The newest `count` activity rows that are not refused surveys, reading further back only when some were."""
    ask = count
    while True:
        rows = registry.list_activity(entity_type=ENTITY_TYPE[kind], entity_slug=slug, limit=ask)
        kept = [r for r in rows if not _detail_of(r).get("not_run")]
        if len(kept) >= count or len(rows) < ask:
            return kept[:count]
        ask *= 4


def _activity(registry, kind: str, slug: str) -> dict:
    """One read of the resource's newest activity rows: whether a run is in flight, when it was last looked at, and,
    when nothing is in flight and the newest run failed, why (`last_run_failed`), so a failure stays on the card after
    the run ends instead of the card falling back to how it looked before. A survey refused before any step is not a
    look at the resource: its row neither dates the card nor hides the failure before it."""
    rows = _looked(registry, kind, slug, 10)
    live = [r for r in rows if (r.get("status") or "") in LIVE_STATUSES]
    failed = ""
    label = ""
    stage = ""
    overview = False
    if not live and rows:
        if kind == "db" and str(_detail_of(rows[0]).get("analysis_id") or "") in dict(DATABASE_SCOUTING_STEPS):
            failed = _overview_failures(rows, DATABASE_SCOUTING_STEPS)
            overview = bool(failed)
        elif (rows[0].get("status") or "") in FAILED_STATUSES:
            failed = _failure_words(rows[0])
            label = _run_label(rows[0])
            stage = str(rows[0].get("intent") or "")
            if kind == "filesystem":
                # S8g B2: the stage of the step that failed (T71-3), never the press row's blanket "discovery".
                from resource_explorer.filesystem_stage_surveys import stage_of_run

                stage = stage_of_run(_detail_of(rows[0])) or stage
    return {"in_flight": bool(live), "in_flight_words": (live[0].get("summary") or live[0].get("operation") or "running")
            if live else "", "in_flight_since": (live[0].get("ts") or None) if live else None,
            "last_activity_at": (rows[0].get("ts") if rows else None), "last_run_failed": failed,
            "last_run_label": label, "last_run_overview": overview,
            "last_run_stage": "scouting" if overview else stage}


def _publish_waits(registry, kind: str, slug: str, viewer_id: str, now: datetime | None = None) -> list[dict]:
    """The resource's open publish waits, after closing what is due (`publish_waits.sweep`), as the card says them:
    `yours` for the owner it waits on; else "waiting for <owner> to publish since <date>", and whether this viewer
    is the person it ran as (`withdraw`; the server checks again on the press)."""
    from resource_explorer import publish_waits

    out = []
    for w in publish_waits.sweep(registry, ENTITY_TYPE[kind], slug, now=now):
        yours = bool(viewer_id) and viewer_id == w["owner"]
        words = ("publish: this waits for you to publish its private survey report" if yours
                 else f"waiting for {w['owner'] or 'its owner'} to publish since {_date(w['since'])}")
        if w.get("close_failed"):
            words += " · it is due to close, but could not be closed just now"
        out.append({"id": w["id"], "owner": w["owner"], "since": w["since"], "yours": yours, "words": words,
                    "withdraw": bool(viewer_id) and viewer_id in {w["asked_by"], w["owner"]} - {""}})
    return out


def _run_label(row: dict) -> str:
    """The step a failed row was, by its own summary's first part ("Attach root folder · by ... · refused · ..."), or
    "" when the summary does not start with one (a bare reason)."""
    first = str(row.get("summary") or "").split(" · ", 1)[0].strip()
    if not first or ":" in first or len(first) > 60 or first[:1].islower():
        return ""
    return first


# ── T71-8b: one plain line for a refusal or failure; the full server text behind "Why?" ─────────────────────────

#: The refusal private_publish.PrivateKindNotSupported writes: a database or file system in a creator-only
#: investigation, for which no creator-only publish is built yet.
PRIVATE_KIND_MARK = "creator-only publishing for "
#: The next action that exists for it: take the resource out of the investigation (DELETE its member row), so it
#: publishes as any other resource does. Moving the investigation to shared (reclassify) moves every member's
#: elements, so it is the investigation page's press, not a card's.
TAKE_OUT_WORDS = "Take it out of the investigation"


def _private_kind_problem(registry, kind: str, slug: str, viewer_id: str) -> dict:
    from resource_explorer.private_publish import _KIND_WORDS

    noun = _KIND_WORDS.get(ENTITY_TYPE[kind], kind)
    not_yet = f"isn't supported for {noun}s yet"
    try:
        row = registry.private_investigation_for_entity(ENTITY_TYPE[kind], slug)
    except Exception:
        log.warning("start card %s/%s: could not read its private investigation", kind, slug, exc_info=True)
        return {"line": f"Not published · publishing from a private investigation {not_yet}", "action": None}
    if not row:
        return {"line": "Not published · it is no longer in a private investigation: publish it again", "action": None}
    owner = str(row.get("created_by") or "")
    if owner and (viewer_id or "").strip() == owner:
        name = row.get("display_name") or row.get("slug")
        return {"line": f"Not published · publishing from your private investigation {not_yet}",
                "action": {"kind": "take_out", "words": TAKE_OUT_WORDS, "investigation": row.get("slug"),
                           "entity_type": ENTITY_TYPE[kind], "entity_slug": slug,
                           "confirm": f"Take this {noun} out of your private investigation '{name}'? Its next publish "
                                      f"then goes where any {noun}'s does, readable by everyone who can read those. "
                                      "The investigation itself is not changed otherwise."}}
    return {"line": f"Not published · publishing from a private investigation {not_yet}", "action": None}


#: The refusal mount_source.SourceChanged writes: a local path that now comes from another server or disk.
SOURCE_CHANGED_MARK = " now comes from "
ACCEPT_SOURCE_WORDS = "Accept the new source"


def _source_changed_problem(kind: str, slug: str, why: str) -> dict:
    """"<path> now comes from <new>, not <old>" as the line; the next action accepts the new source (asked first). The
    other way out, remounting the old source, needs no press: the next walk finds it unchanged."""
    said = next((p.strip() for p in why.split(" · ") if SOURCE_CHANGED_MARK in p), why)
    return {"line": f"Not read · {said}",
            "action": {"kind": "accept_source", "words": ACCEPT_SOURCE_WORDS, "entity_slug": slug,
                       "confirm": f"{said}. Accept it as this file system's source from now on? Its file detail and history "
                                  "then continue from the new source. If this is the wrong share or disk, remount the "
                                  "right one instead and detail every file again."}}


#: The stages a run happens on; a failure's link opens the one it ran on (Scouting when the row does not say).
RUN_STAGES = ("scouting", "discovery", "assessment", "analysis")


def failure_link(kind: str, slug: str, stage: str) -> dict:
    """Where a failed run is seen and run again (review of #1242): the stage it ran on, and for a file system the
    survey card on it; never Curate's Describe."""
    link = {"type": kind, "resource": slug, "stage": stage if stage in RUN_STAGES else "scouting"}
    if kind == "filesystem":
        link["section"] = "survey-card"
    return link


def last_run_problem(registry, kind: str, slug: str, act: dict, *, viewer_id: str = "") -> dict | None:
    """The card's last failure as one plain line: what did not happen, and the next action. `why` is the full server
    text, for the "Why?" disclosure. None when the newest run did not fail (or one is in flight)."""
    why = act.get("last_run_failed") or ""
    if not why or act.get("in_flight"):
        return None
    if PRIVATE_KIND_MARK in why and "not built yet" in why:
        got = _private_kind_problem(registry, kind, slug, viewer_id)
    elif kind == "filesystem" and SOURCE_CHANGED_MARK in why and "nothing read" in why:
        got = _source_changed_problem(kind, slug, why)
    elif act.get("last_run_overview"):
        got = {"line": f"{why.split(':', 1)[0].replace(' failed', ' did not finish')} of the overview", "action": None}
    else:
        label = act.get("last_run_label") or ""
        got = {"line": f"{label} did not finish" if label else "The last run did not finish", "action": None}
    if got["action"] is None:
        got["action"] = {"kind": "open", "words": "Open where it ran to see what to do",
                         "link": failure_link(kind, slug, act.get("last_run_stage") or "")}
    return {**got, "why": why}


def _review_counts(proposals: list[dict], verdicts: dict, confirm: str, reject: str) -> tuple[int, list[str]]:
    """(how many proposals have no verdict, the keys a person confirmed)."""
    to_review, confirmed = 0, []
    for p in proposals:
        choice = (verdicts.get(p["key"]) or {}).get("choice")
        if choice == confirm:
            confirmed.append(p["key"])
        elif choice != reject:
            to_review += 1
    return to_review, confirmed


def _glossary_needs(registry, kind: str, slug: str, needs: list[dict], unread: list[str]) -> tuple[int, int]:
    """Adds the glossary terms waiting for a person to `needs`. Returns (to review, to publish)."""
    from resource_explorer import glossary_terms

    entity_type = "database" if kind == "db" else kind
    got = _read("the glossary terms", lambda: (glossary_terms.build_review(registry, entity_type, slug)["to_review"],
                                               glossary_terms.waiting(registry, entity_type, slug)), kind, slug)
    if got == COULD_NOT_READ:
        unread.append("the glossary terms")
        return 0, 0
    if got[0]:
        needs.append(_need(got[0], "glossary term to review", "glossary terms to review",
                           _link(kind, slug, tab=DATA_CLASSES_TAB, section="glossary-terms")))
    if got[1]:
        needs.append(_need(got[1], "glossary term to publish", "glossary terms to publish", _link(kind, slug, section="publish")))
    return got


def _published(registry, kind: str, slug: str, guid: str) -> bool:
    from resource_explorer.egeria_linkage import describe_publish_status

    return bool(describe_publish_status(registry, ENTITY_TYPE[kind], slug, guid or "")["is_published"])


def _date(at) -> str:
    return str(at or "")[:16].replace("T", " ")


def _part(words: str, at=None) -> dict:
    """One piece of the survey line. `at` is the stored time, so the page can say "2d ago" as it is read; the
    plain `status_words` carries the date instead."""
    return {"words": words, "at": str(at) if at else None}


#: Reach states in which Egeria's Folder Survey would lead, or nobody has checked yet (a new file system): there the
#: overview needs the root folder in Egeria. Where Resource Explorer leads (re_only, mounts unknown, Egeria cannot read,
#: remote, lab) it needs none, and where nobody can read the path attaching would not help.
_ATTACH_HELPS = ("egeria", "expected", "connection_broken", "not_checked", "undecided")


def _is_lab(registry, fs) -> bool:
    from resource_explorer.lab_mode import is_lab

    return is_lab(fs, registry)


def needs_root_attach(registry, fs) -> bool:
    """Would the overview be refused for want of a root folder in Egeria (native_survey_run's FOLDER_SURVEY check)? True
    for a file system with no Egeria asset, not Lab, whose stored reach is not Resource-Explorer-led. Registry only."""
    from resource_explorer import file_reach
    from resource_explorer.lab_mode import is_lab

    if (_attr(fs, "egeria_asset_guid") or "").strip() or is_lab(fs, registry):
        return False
    return file_reach.fork_for(registry, fs).state in _ATTACH_HELPS


#: Who measured a file system's numbers when Egeria's Folder Survey did, the workbench's own words (file_reach).
EGERIA_SURVEYED_WORDS = "surveyed by Egeria's Folder Survey"
#: A data-file count an Egeria-led survey does not take: Egeria counts files by type, not data files apart.
NOT_COUNTED_BY_EGERIA = "not counted by Egeria's survey"
#: The card's words while Egeria's Folder Survey of this file system is in flight.
EGERIA_SURVEYING_WORDS = "Egeria is surveying this folder"


def _newer(a, b) -> bool:
    """Is stored time `a` later than `b`? Any survey is newer than none, even one whose time does not parse; between two,
    a time that does not parse is not newer."""
    if not b:
        return bool(a)
    ta, tb = parse_time(a), parse_time(b)
    if ta is None:
        return False
    return tb is None or ta > tb


def egeria_folder_survey(registry, slug: str) -> dict | None:
    """The newest completed Egeria Folder Survey RE has read back for this file system, as the workbench reads it:
    {at, file_count, counted}, or None when there is none. The time is folder_survey_view.newest_egeria_report's (the
    stage header's); the counts are the Files line's (_egeria_led_inventory), so Start and the workbench say the same
    thing. `counted` is False when the report's counts could not be taken (the fork no longer says Egeria leads): the
    survey is still said, its numbers "not counted yet", never 0. Read-only; raises on a failed read (the caller says it)."""
    from resource_explorer.folder_survey_view import newest_egeria_report
    from resource_explorer.surveyors.filesystem.survey_definition_adapter import (
        _egeria_led_inventory,
    )

    report = newest_egeria_report(registry, slug)
    if not report or not report.get("at"):
        return None
    inventory = _egeria_led_inventory(registry, slug) or {}
    return {"at": report["at"], "file_count": inventory.get("file_count"), "counted": bool(inventory)}


def egeria_folder_survey_at(registry, slug: str) -> str:
    """Only the time of the newest completed Egeria Folder Survey, for the list: newest_egeria_report counts annotations
    and never loads them, so a Start load does not read every surveyed file system's report (review of #1221). The card
    reads the counts (egeria_folder_survey). "" when there is none; raises on a failed read."""
    from resource_explorer.folder_survey_view import newest_egeria_report

    report = newest_egeria_report(registry, slug)
    return (report or {}).get("at") or ""


def egeria_folder_survey_in_flight(registry, slug: str) -> dict | None:
    """Egeria's Folder Survey of this file system while it is in flight, as the workbench derives it
    (native_survey_rows: a state in IN_FLIGHT_STATES that has not given up its read-back): {since}, else None. RE's
    activity log has no live row for it, so without this Start said only "2 steps run" while Egeria surveyed."""
    from resource_explorer import native_survey_run as nsr

    runs = registry.list_native_survey_runs("filesystem", slug, nsr.FOLDER_SURVEY_QN)
    if not runs:
        return None
    latest = runs[0]
    report = latest.get("survey_report_guid") or ""
    stored = registry.count_native_survey_annotations(report) if report else None
    derived = nsr.derive_native_state(latest, stored_annotation_count=stored)
    if derived.get("state") not in nsr.IN_FLIGHT_STATES or derived.get("read_gave_up"):
        return None
    return {"since": derived.get("started_at") or derived.get("submitted_at") or ""}


def _from_parent(registry, slug: str, surveyed_at: str) -> str:
    from resource_explorer.sub_resources import from_parent_words

    return from_parent_words(registry, slug, surveyed_at)


def _filesystem(registry, slug: str) -> dict:
    from resource_explorer import file_column_links, fs_review
    from resource_explorer.surveyors.filesystem import file_class_match as fcm

    fs = registry.get_filesystem(slug)
    if fs is None:
        return {}
    unread: list[str] = []
    # The newest survey whichever engine ran it (W3 re-walk, 2026-12-10): an Egeria-led Folder Survey never moves the
    # file system's own row (only RE's walk does), so Start said "not surveyed" beside the workbench's 151 files.
    egeria = _read("Egeria's Folder Survey", lambda: egeria_folder_survey(registry, slug), "filesystem", slug)
    if egeria == COULD_NOT_READ:
        unread.append("Egeria's Folder Survey")
        egeria = None
    by_egeria = bool(egeria) and _newer(egeria["at"], _attr(fs, "last_surveyed_at"))
    surveyed_at = egeria["at"] if by_egeria else _attr(fs, "last_surveyed_at")
    surveyed = bool(surveyed_at)

    counted: dict = {}

    def egeria_number(field: str):
        if field == "data_file_count":
            return {**number("", state=NOT_COUNTED_YET), "words": NOT_COUNTED_BY_EGERIA}
        v = egeria.get(field) if egeria["counted"] else None
        return number("", state=NOT_COUNTED_YET) if v is None else number("", v)

    def row_number(field: str):
        if by_egeria:
            return egeria_number(field)
        v = getattr(fs, field, None)
        if not surveyed and not v:          # a stored 0 before any survey is "not looked", not "none found"
            return number("", state=NOT_SURVEYED)
        if v is None:                       # surveyed, but this number was not taken
            return number("", state=NOT_COUNTED_YET)
        # A count the newest survey did not take is kept from an older one: it says when (`as_of`), never reading as
        # current (review of #1204). One query for both counts.
        if not counted:
            counted.update(registry.filesystem_counted_at(slug) or {"_": ""})
        n = number("", v)
        at = counted.get(field) or ""
        if at and at[:19] != str(fs.last_surveyed_at or "")[:19]:
            n["as_of"] = at
        return n

    # One read of the newest match run, for the number, the status line and the review (it used to be decoded up to
    # three times a card, every 10 s while a run was in flight).
    match = _read("the data-class matches", lambda: fs_review.class_proposals(registry, slug), "filesystem", slug)
    if match == COULD_NOT_READ:
        unread.append("the data-class matches")
    ran_at = "" if match == COULD_NOT_READ else match[0]
    match_older = surveyed and match_predates_survey(ran_at, surveyed_at)

    def kinds_found():
        # The same thing a database's card counts: the data classes proposed by the newest match, confirmed or not.
        if match == COULD_NOT_READ:
            return number("kinds of data found", state=COULD_NOT_READ)
        if not ran_at:
            return number("kinds of data found", state=NOT_MATCHED if surveyed else NOT_SURVEYED)
        if match_older:
            return number("kinds of data found", state=MATCH_OLDER)
        return len({p.get("data_class_guid") or p.get("data_class") for p in match[1]} - {None, ""})

    numbers = [_num("files", lambda: row_number("file_count"), "filesystem", slug),
               _num("data files", lambda: row_number("data_file_count"), "filesystem", slug),
               _num("kinds of data found", kinds_found, "filesystem", slug)]
    for n, label in zip(numbers, ("files", "data files")):
        n["label"], n["label_one"] = label, LABEL_ONE[label]     # the reader built them unlabelled: "1 file", never "1 files"

    # P1: a sub-resource's first counts are its parent's walk, copied once; it says so until its own walk replaces them.
    copied = "" if by_egeria or not surveyed else _read(
        "the parent link", lambda: _from_parent(registry, slug, surveyed_at), "filesystem", slug)
    copied = "" if copied == COULD_NOT_READ else copied
    status = [_part(EGERIA_SURVEYED_WORDS if by_egeria else (copied or "surveyed"), surveyed_at) if surveyed
              else _part("not surveyed yet")]
    if ran_at:
        status.append(_part("data classes matched", ran_at))
    from resource_explorer import mount_source

    if (where := mount_source.describe(fs)):
        status.append(_part(where))       # where the path comes from: "on fileserver · SMB", or "local disk"

    needs: list[dict] = []
    to_review = to_send = 0

    def review():
        verdicts = fs_review.current_verdicts(registry, slug, (fs_review.KIND_CLASS,))[fs_review.KIND_CLASS]
        return _review_counts(match[1], verdicts, fs_review.CONFIRM, fs_review.REJECT)

    got = _read("the data-class review", review, "filesystem", slug) if match != COULD_NOT_READ and match[1] else (0, [])
    if got == COULD_NOT_READ:
        unread.append("the data-class review")
    else:
        to_review, confirmed = got
        if to_review:
            needs.append(_need(to_review, "data class to review", "data classes to review",
                               _link("filesystem", slug, tab=DATA_CLASSES_TAB, section="data-classes")))
        # a link of a match rejected since goes with the next Publish too
        withdraw = _read("the column links", lambda: file_column_links.to_withdraw(registry, slug, file_column_links.CLASS), "filesystem", slug)
        if withdraw == COULD_NOT_READ:
            unread.append("the column links")
        elif withdraw:
            to_send = withdraw
            needs.append(_need(withdraw, "rejected data class to withdraw", "rejected data classes to withdraw", _link("filesystem", slug, section="publish")))
        if confirmed:
            sent = _read("the data-class publish", lambda: registry.query_step_runs(
                slug=slug, step_key="file_data_class_match_publish", entity_type="filesystem", limit=1),
                "filesystem", slug)
            if sent == COULD_NOT_READ:
                unread.append("what has been published")
            else:
                held = {a.get("key") for a in ((sent[0].get("metrics") or {}).get("annotations") or [])
                        if a.get("guid")} if sent else set()
                new = sum(1 for k in confirmed if k not in held)
                to_send += new
                if new:
                    needs.append(_need(new, "confirmed data class to publish",
                                       "confirmed data classes to publish",
                                       _link("filesystem", slug, section="publish")))
    # S8e: columns with a pattern no data class has are a need: a person may make a new data class for them. The link is
    # their list, in the data-class match on Analysis: Curate's review only counts them.
    patterned_link = _link("filesystem", slug, stage="analysis", tab="survey", section="patterned-columns")
    patterned = int((match[2] or {}).get("patterned") or 0) if match != COULD_NOT_READ and len(match) > 2 else 0
    if patterned:
        # W2b K-7: the count and the columns no data class has are one statement, never "none found" beside "4 columns
        # may need a new data class".
        kinds = numbers[2]
        if kinds.get("state") in (COUNTED, NONE_FOUND):
            found = int(kinds.get("value") or 0)
            cols = f"{patterned:,} {'column looks' if patterned == 1 else 'columns look'}"
            said = (f"no known data class matched; {cols} like {'it needs' if patterned == 1 else 'they need'} a new one"
                    if not found else
                    f"{found:,} {'kind' if found == 1 else 'kinds'} of data found; {patterned:,} more "
                    f"{'column looks' if patterned == 1 else 'columns look'} like {'it needs' if patterned == 1 else 'they need'} a new one")
            if not found:
                kinds["words"] = "no known data class matched"
            needs.append({"count": patterned, "words": said, "press": "Look at the columns", "link": patterned_link})
        else:
            needs.append({**_need(patterned, "column may need a new data class", "columns may need a new data class",
                                  patterned_link), "press": "Look at the columns"})
    terms = _glossary_needs(registry, "filesystem", slug, needs, unread)
    attach = _read("the reach check", lambda: needs_root_attach(registry, fs), "filesystem", slug)
    # T71-8a: Match's own input (data-file profiles) may be missing: then the button runs the missing step first.
    prereq = None
    if surveyed and match != COULD_NOT_READ and not ran_at:
        from resource_explorer.filesystem_stage_surveys import match_prerequisite

        prereq = match_prerequisite(registry, slug, getattr(fs, "file_count", None))
    return {"match_prerequisite": prereq, "surveyed": surveyed, "numbers": numbers, "status": status, "needs": needs, "to_review": to_review + terms[0],
            "only_terms": bool(terms[0]) and not to_review,
            "attach_first": attach is True, "lab": _read("the lab flag", lambda: _is_lab(registry, fs), "filesystem", slug) is True,
            "to_send": to_send + terms[1], "guid": _attr(fs, "egeria_asset_guid"), "description": _attr(fs, "description"),
            "surveyed_at": surveyed_at, "surveyed_by": "egeria" if by_egeria else ("re" if surveyed else ""),
            "unread": unread,
            "matched": None if match == COULD_NOT_READ else bool(ran_at) and not match_older}


def _database(registry, slug: str) -> dict:
    from resource_explorer import db_review

    db = registry.get_database(slug)
    if db is None:
        return {}
    surveyed = bool(_attr(db, "last_surveyed_at"))
    survey = _read("the latest survey", lambda: registry.get_latest_database_survey(slug), "db", slug)

    def from_survey(field: str):
        if survey == COULD_NOT_READ:
            return number("", state=COULD_NOT_READ)
        if not survey:
            return number("", state=NOT_SURVEYED)
        return survey.get(field)

    proposals = _read("the data-class matches", lambda: db_review.class_proposals(registry, slug), "db", slug)
    unread: list[str] = ["the data-class matches"] if proposals == COULD_NOT_READ else []
    db_match_older = surveyed and proposals != COULD_NOT_READ and match_predates_survey(proposals[0], db.last_surveyed_at)

    def kinds_found():
        if proposals == COULD_NOT_READ:
            return number("", state=COULD_NOT_READ)
        batch, items = proposals
        if not batch:
            return number("", state=NOT_MATCHED if surveyed else NOT_SURVEYED)
        if db_match_older:
            return number("", state=MATCH_OLDER)
        return len({p["data_class_qn"] for p in items})

    numbers = []
    for label, fn in (("tables", lambda: from_survey("table_count")), ("columns", lambda: from_survey("column_count")),
                      ("kinds of data found", kinds_found)):
        n = _num(label, fn, "db", slug)
        n["label"] = label
        numbers.append(n)

    status = [_part("surveyed", db.last_surveyed_at) if surveyed else _part("not surveyed yet")]
    if proposals not in (COULD_NOT_READ,) and proposals[0]:
        status.append(_part("data classes matched", proposals[0]))

    needs: list[dict] = []
    to_review = to_send = 0
    if proposals != COULD_NOT_READ and proposals[1]:
        got = _read("the data-class verdicts", lambda: _review_counts(
            proposals[1], db_review.current_verdicts(registry, slug), db_review.CONFIRM, db_review.REJECT), "db", slug)
        if got == COULD_NOT_READ:
            unread.append("the data-class review")
        else:
            to_review, confirmed = got
            if to_review:
                needs.append(_need(to_review, "data class to review", "data classes to review",
                                   _link("db", slug, tab=DATA_CLASSES_TAB, section="data-classes")))
            if confirmed:
                sent = _read("what Egeria holds", lambda: db_review.sent_state(registry, slug), "db", slug)
                if sent == COULD_NOT_READ:
                    unread.append("what has been published")
                else:
                    to_send = sum(1 for k in confirmed
                                  if (sent.get(k) or {}).get("state") != db_review.SENT_VALIDATED)
                    if to_send:
                        needs.append(_need(to_send, "confirmed data class to publish", "confirmed data classes to publish",
                                           _link("db", slug, section="publish")))
    terms = _glossary_needs(registry, "db", slug, needs, unread)
    return {"surveyed": surveyed, "numbers": numbers, "status": status, "needs": needs, "to_review": to_review + terms[0],
            "only_terms": bool(terms[0]) and not to_review,
            "to_send": to_send + terms[1], "guid": _attr(db, "egeria_asset_guid"), "description": _attr(db, "description"),
            "surveyed_at": _attr(db, "last_surveyed_at"), "unread": unread,
            "matched": None if proposals == COULD_NOT_READ else bool(proposals[0]) and not db_match_older}


def _repo(registry, slug: str) -> dict:
    p = registry.get(slug)
    if p is None:
        return {}
    surveyed = bool(_attr(p, "last_surveyed_at") or _attr(p, "last_indexed_at"))
    inv = _read("the file inventory", lambda: registry.file_inventory_summary(slug), "repo", slug)

    def from_inv(field: str):
        if inv == COULD_NOT_READ:
            return number("", state=COULD_NOT_READ)
        if not inv or not inv.get("indexed_at"):
            return number("", state=NOT_SURVEYED)
        return inv.get(field)

    numbers = []
    for label, field in (("files", "total"), ("files written here", "own")):
        n = _num(label, lambda f=field: from_inv(f), "repo", slug)
        n["label"] = label
        numbers.append(n)
    when = _attr(p, "last_surveyed_at")
    # One meaning of "surveyed" for the button and the line: a repository read for search has its file counts, so it
    # is surveyed, and its line says what was done in plain words ("made searchable", W2b H-11), never "not surveyed
    # yet" beside the counts.
    status = [_part("surveyed", when)] if when else ([] if surveyed else [_part("not surveyed yet")])
    if _attr(p, "last_indexed_at"):
        status.append(_part("made searchable", p.last_indexed_at))
    moved = _read("whether the project points to another one", lambda: project_moved.notice(registry, p), "repo", slug)
    return {"surveyed": surveyed, "numbers": numbers, "status": status, "needs": [], "to_review": 0, "to_send": 0,
            "guid": _attr(p, "egeria_asset_guid"), "description": _attr(p, "description"), "surveyed_at": when,
            "moved": None if moved == COULD_NOT_READ else moved,
            "unread": ["whether the project points to another one"] if moved == COULD_NOT_READ else []}


def _open_data(registry, slug: str, store=None) -> dict:
    from resource_explorer.open_data import publish

    if store is None:
        from resource_explorer.open_data.store import OpenDataStore

        store = OpenDataStore(registry)
    d = store.get_dataset(slug)
    if not d:
        return {}
    formats = d.get("formats")
    n = (number("formats offered", len(formats)) if isinstance(formats, list)
         else number("formats offered", state=NOT_REPORTED))
    proof = _read("the publish proof", lambda: publish.latest_proof(registry, slug), "open_data", slug)
    again = reimported_at(registry, [slug])
    unread = again is None
    when = imported_at(d, None if unread else again.get(slug, ""))
    status = [_part(IMPORT_UNREAD_WORDS) if unread else _part("imported", when), _part("not surveyed")]
    return {"surveyed": True, "numbers": [n], "status": status, "needs": [], "to_review": 0, "to_send": 0,
            "published": None if proof == COULD_NOT_READ else bool(proof), "description": None,
            "unread": ["the publish state"] if proof == COULD_NOT_READ else [],
            "imported_at": when, "import_unread": unread, "source_modified_at": str(d.get("modified") or ""),
            # Re-import reads the dataset again from its portal; a dataset with no portal has nothing to read from.
            "can_reimport": bool(d.get("portals"))}


READERS = {"filesystem": _filesystem, "db": _database, "repo": _repo, "open_data": _open_data}

# What the overview button runs per kind. A file system has the Scouting survey (fs-stage-survey.js); a repository
# has the queued scouting scan (POST /api/projects/{slug}/scouting-scan); a database has no Scouting survey yet, so
# its never-surveyed card offers the workbench instead (open question 3 of the T71-4 brief).
OVERVIEW_RUNS = {"filesystem": "filesystem_scouting_survey", "repo": "repo_scouting_scan", "db": "database_scouting_survey"}
#: A database's quick overview: its Scouting-stage analyses, each its own queued run, in turn, with the registered
#: connection (project owner, 2026-12-08, Start Part 5: "Scouting analyses"). The same route as the workbench's per-card
#: Run (`POST /api/databases/{slug}/analyses/{id}/run`); no Survey Definition is chosen and no credential is asked for.
DATABASE_SCOUTING_STEPS = (("db_server_profile", "Engine and version"),
                           ("schema_inventory", "Schema inventory"), ("row_count_snapshot", "Row counts"),
                           ("db_activity_signals", "Activity signals"),
                           ("credential_capability", "What the credential can do"), ("db_resilience", "Resilience"))


def button(kind: str, *, surveyed: bool, to_review: int, to_send: int, published: bool | None,
           in_flight: bool, taken_on: bool = True, stale: dict | None = None, can_reimport: bool = True,
           matched: bool | None = None, unread: bool = False, attach_first: bool = False, lab: bool = False,
           match_prerequisite: dict | None = None, read_again: str = "") -> dict:
    """The card's one primary button, from its state, in the design's order: never surveyed → Get a quick overview,
    proposals waiting → Review, stale → Survey again or Re-import (before any Publish: stale results are never what
    is published first, W2b H-5), confirmed but not sent → Publish, the resource itself not published and taken on
    (`taken_on`: investigating, using or tracking) → Publish, else Up to date. A
    run in flight keeps the state and says so (`in_flight`); the button is not offered twice. A button that cannot
    run here carries its reason (`why`): the screen says it as text and offers the workbench instead, never a silent
    disabled button. A database's overview carries its `steps` (DATABASE_SCOUTING_STEPS).

    Two more states, from the read-back review: surveyed but never matched (`matched` False) → Match data classes,
    before Survey again; and a card part of which could not be read (`unread`) is never Up to date → Could not read,
    with its reason and the workbench.

    `attach_first` (a file system only, needs_root_attach): the overview says it attaches the root folder to Egeria
    first (ATTACH_OVERVIEW_WORDS) and carries `attach_first`, so the one press does both. `lab`: a Lab file system's
    overview is unchanged and carries `lab`, so its hover says nothing is sent to Egeria.

    `read_again` (a repository whose code a check found changed): Survey again reads the code (repo_read_again), since
    the quick overview reads none, and these words say its cost before it starts (`reads`)."""
    stale = stale or {}
    if not surveyed:
        state = OVERVIEW
    elif to_review:
        state = REVIEW
    elif stale.get("stale"):
        # W2b H-5: stale results are brought up to date before anything is published or matched from them.
        state = REIMPORT if stale.get("fix") == IMPORT else SURVEY_AGAIN
    elif to_send or (published is False and taken_on):
        state = PUBLISH
    elif matched is False and kind in MATCH_RUNS:
        state = MATCH
    elif unread:
        state = UNREAD
    else:
        state = UP_TO_DATE
    out = {"state": state, "words": BUTTON_WORDS[state], "in_flight": in_flight,
           "enabled": state not in (UP_TO_DATE, UNREAD) and not in_flight}
    if state == UNREAD:
        out["why"] = UNREAD_WORDS
    if state == MATCH:
        out["run"] = MATCH_RUNS[kind]
        out["steps"] = MATCH_STEPS[kind]
        if kind == "filesystem" and match_prerequisite and match_prerequisite.get("cannot"):
            # S8g B1: no step can walk this file system here, so any chain would refuse at its first step: say why.
            out["enabled"] = False
            out["why"] = match_prerequisite["cannot"]
        elif kind == "filesystem" and match_prerequisite:
            # T71-8a: never offer a Match the server would refuse for a missing input: name the step actually needed
            # first, run both as one chain, and say what the prerequisite reads before it starts.
            out["words"] = match_prerequisite["words"]
            out["steps"] = match_prerequisite["steps"]
            out["prerequisites"] = True
            out["reads"] = match_prerequisite.get("reads") or ""
    if state in (OVERVIEW, SURVEY_AGAIN):
        out["run"] = OVERVIEW_RUNS.get(kind)
        if state == OVERVIEW and kind == "filesystem" and attach_first:
            out["words"] = ATTACH_OVERVIEW_WORDS
            out["attach_first"] = True
        elif kind == "filesystem" and lab:
            out["lab"] = True
        if state == SURVEY_AGAIN and kind == "repo" and read_again:
            out["run"] = repo_read_again.RUN
            out["reads"] = read_again
        if kind == "db":
            out["steps"] = [{"kind": "analysis", "analysis_id": a, "label": label} for a, label in DATABASE_SCOUTING_STEPS]
        if out["run"] is None:
            out["enabled"] = False
            out["why"] = NO_OVERVIEW_WORDS if state == OVERVIEW else NO_SURVEY_AGAIN_WORDS
    elif state == REIMPORT:
        out["run"] = REIMPORT_RUN if can_reimport else None
        if not can_reimport:
            out["enabled"] = False
            out["why"] = NO_REIMPORT_WORDS
    elif state == REVIEW:
        out["link"] = _link(kind, "", tab=DATA_CLASSES_TAB, section="data-classes")
    elif state == PUBLISH:
        out["link"] = _link(kind, "", section="publish")
    return out


#: W2c H1: a card with something waiting is never "Up to date". What its button says when the only thing left is a need no
#: other button answers: each need's own press, else OPEN_NEED_WORDS; the last run's failure has its own words.
ATTEND = "attend"
OPEN_NEED_WORDS = "Open it"
READ_AGAIN_WORDS = "Open where it can be read again"


def _attend(b: dict, needs: list[dict], problem: dict | None) -> dict:
    """The up-to-date button of a card that is in Needs you, turned into the first waiting thing's own link."""
    action = (problem or {}).get("action") or {}
    if action.get("link"):
        return {**b, "state": ATTEND, "words": action["words"], "link": action["link"], "enabled": not b["in_flight"],
                "from_problem": True}
    first = next((n for n in needs if n["counts"] and n.get("link")), None)
    if first is None:
        return b
    words = first.get("press") or (READ_AGAIN_WORDS if first.get("could_not_read") else OPEN_NEED_WORDS)
    return {**b, "state": ATTEND, "words": words, "link": dict(first["link"]), "enabled": not b["in_flight"]}


def _answered_first(b: dict, needs: list[dict]) -> list[dict]:
    """`needs` with the one the button answers first and marked `for_button`, so the reason beside a button is always the
    reason for that button, and the card's cut to three lines never drops it. Unchanged when the button answers none of
    them (a survey, an import and a match have reasons of their own)."""
    link = b.get("link") or {}
    if b["state"] == UNREAD:
        mine = [n for n in needs if n.get("could_not_read")]
    elif b["state"] in (REVIEW, PUBLISH):
        mine = [n for n in needs if (n.get("link") or {}).get("section") == link.get("section")
                and not n.get("could_not_read")]
        # Its own classes to send come before "not published yet": the same press, the nearer reason.
        mine.sort(key=lambda n: bool(n.get("not_published")))
    elif b["state"] == ATTEND and not b.get("from_problem"):
        mine = [n for n in needs if n["counts"] and n.get("link") == link]
    else:
        mine = []
    if not mine:
        return needs
    return [{**mine[0], "for_button": True}] + [n for n in needs if n is not mine[0]]


def _disposition(registry, kind: str, slug: str) -> str | None:
    """The resource's current disposition (undecided when nobody has decided), None when it could not be read."""
    got = _read("the disposition", lambda: registry.get_disposition_for_entity(ENTITY_TYPE[kind], slug), kind, slug)
    if got == COULD_NOT_READ:
        return None
    return (got or {}).get("disposition") or UNDECIDED


def card(registry, kind: str, slug: str, *, open_data_store=None, now: datetime | None = None,
         limits=None, viewer_id: str = "", start_refusal=None) -> dict | None:
    """One card's numbers, status line, needs-you lines, button and in-flight state. None when the resource is not
    there. Every reader is guarded: a failure shows on its own line.

    `needs_attention` is whether the card belongs in Needs you: a needs line that counts (each line says, `counts`),
    or the button asking for a review or a publish. "Not published yet" counts only for a resource someone has taken
    on (TAKEN_ON_DISPOSITIONS), or whose disposition could not be read: unknown is not "not taken on", so a failed
    read never drops a card out of Needs you, and the line says why it counts (`taken_on` is then None, not False).
    `not_published` says it whatever the disposition, for the "Not published" chip.
    `start_refusal(entity_type, slug)` answers why the person looking may not start a survey of it, or "". It is asked only
    for a repository whose button would start one (the check may read Egeria): refused, the button is disabled with that
    reason (`refused`), never refused after the press.
    `stale` says whether the last survey or import is out of date (`staleness`). `now` and `limits` are for tests."""
    if kind not in READERS:
        raise ValueError(f"unknown kind {kind!r}")
    reader = READERS[kind]
    got = reader(registry, slug, open_data_store) if kind == "open_data" else reader(registry, slug)
    if not got:
        return None
    act = _read("the activity log", lambda: _activity(registry, kind, slug), kind, slug)
    if act == COULD_NOT_READ:
        act = {"in_flight": False, "in_flight_words": "", "last_activity_at": None, "last_run_failed": "",
               "activity": COULD_NOT_READ}
    if kind == "filesystem" and not act["in_flight"]:
        # Egeria's Folder Survey leaves no live activity row: its own run says it is in flight.
        running = _read("Egeria's Folder Survey run", lambda: egeria_folder_survey_in_flight(registry, slug), kind, slug)
        if running == COULD_NOT_READ:
            got.setdefault("unread", []).append("Egeria's Folder Survey run")
        elif running:
            act = {**act, "in_flight": True, "in_flight_words": EGERIA_SURVEYING_WORDS,
                   "in_flight_since": running["since"] or None}
    disposition = _disposition(registry, kind, slug)
    unread = disposition is None
    taken_on = None if unread else disposition in TAKEN_ON_DISPOSITIONS
    counts_unpublished = unread or bool(taken_on)

    published = got.get("published")
    unread_parts = list(got.get("unread") or [])
    if kind != "open_data":
        pub = _read("the publish state", lambda: _published(registry, kind, slug, got.get("guid")), kind, slug)
        published = None if pub == COULD_NOT_READ else pub
        if pub == COULD_NOT_READ and got["surveyed"]:
            unread_parts.append("the publish state")
    # A failed read is said first, as a line that counts: a card never says "Nothing needs you" over a gap.
    needs = [{"count": None, "words": f"{w} could not be read", "counts": True, "could_not_read": True,
              "link": _link(kind, slug)} for w in unread_parts]
    # T71-8a: a card that shows a failure never also says "Nothing needs you": the resource counts in Needs you.
    # T71-8b (review of #1242): counted, but not one of the card's three needs lines, so it never pushes a real need
    # out of view; the failure shows as its own line above them (`last_run_problem`), with its own next action.
    failed_counts = bool(act.get("last_run_failed") and not act["in_flight"])
    # A publish waiting for a private investigation's owner: for the owner, a needs line (publish); for anyone else a
    # plain line, withdrawable by the person it ran as. Closes that are due are written as the card is read.
    waits = [] if kind == "open_data" else _read(
        "the publish waits", lambda: _publish_waits(registry, kind, slug, viewer_id, now), kind, slug)
    if waits == COULD_NOT_READ:
        unread_parts.append("the publish waits")
        needs.append({"count": None, "words": "the publish waits could not be read", "counts": True,
                      "could_not_read": True, "link": _link(kind, slug)})
        waits = []
    needs += [{"count": None, "words": w["words"], "counts": True, "waits_for_you": True,
               "press": "Open Publish", "link": _link(kind, slug, section="publish")} for w in waits if w["yours"]]
    needs += [{**n, "counts": True} for n in got["needs"]]
    if kind != "open_data":
        if got.get("description") is not None and not (got.get("description") or "").strip():
            needs.append({"count": None, "words": "no description yet", "counts": True, "press": "Add a description",
                          "link": _link(kind, slug, section="description")})
    if published is False and got["surveyed"]:
        needs.append({"count": None, "counts": counts_unpublished, "not_published": True,
                      "words": "not published yet" + (" (disposition could not be read)" if unread else ""),
                      "link": _link(kind, slug, section="publish") if kind != "open_data"
                      else _link(kind, slug, stage="curate", tab=None, section="publish")})

    # What the checks made since the last survey or import say. One that could not be read is said as a line of its own
    # (`change_check.words`); it never makes the card fresh or stale.
    from resource_explorer import change_check

    since = max((t for t in (parse_time(got.get("surveyed_at")), parse_time(got.get("imported_at"))) if t),
                default=None)
    checks = {"latest": None, "changed": None} if since is None else _read(
        "the checks for changes", lambda: change_check.notice(registry, ENTITY_TYPE[kind], slug, since.isoformat()),
        kind, slug)
    if checks == COULD_NOT_READ:
        checks = {"latest": {"result": COULD_NOT_READ, "words": "the checks for changes could not be read"},
                  "changed": None}
    stale = staleness(kind, source_changed=checks["changed"],
                      surveyed_at=got.get("surveyed_at"), imported_at=got.get("imported_at"),
                      source_modified_at=got.get("source_modified_at"), now=now, limits=limits,
                      import_unread=bool(got.get("import_unread")))
    read_again = ""
    if kind == "repo" and stale.get("source_changed"):
        read_again = _read("what reading the code again takes", lambda: repo_read_again.plan(registry, slug)["words"], kind, slug)
        if read_again == COULD_NOT_READ:
            read_again = "Downloads the code again. How long it takes could not be read."
    b = button(kind, surveyed=got["surveyed"], to_review=got["to_review"], to_send=got["to_send"],
               published=published, in_flight=act["in_flight"], taken_on=counts_unpublished, stale=stale,
               can_reimport=got.get("can_reimport", True), matched=got.get("matched"), unread=bool(unread_parts),
               attach_first=bool(got.get("attach_first")), lab=bool(got.get("lab")),
               match_prerequisite=got.get("match_prerequisite"), read_again=read_again)
    if "link" in b:
        b["link"]["resource"] = slug
        if b["state"] == REVIEW and got.get("only_terms"):
            b["link"]["section"] = "glossary-terms"            # nothing else waits, so Review opens on them
    if start_refusal is not None and kind == "repo" and b["enabled"] and b["state"] in (OVERVIEW, SURVEY_AGAIN):
        refused = _read("who may start a survey", lambda: start_refusal(ENTITY_TYPE[kind], slug), kind, slug)
        if refused:
            b.update(enabled=False, refused=True,
                     why="Whether you may start a survey could not be checked." if refused == COULD_NOT_READ else refused)
    parts = got["status"]
    # Decision (project owner, 2026-12-21): out-of-date results need you only for a resource taken on.
    stale["counts"] = bool(stale["stale"] and counts_unpublished)
    attention = failed_counts or stale["counts"] or any(n["counts"] for n in needs) or b["state"] in (REVIEW, PUBLISH)
    problem = _read("the last run", lambda: last_run_problem(registry, kind, slug, act, viewer_id=viewer_id), kind, slug)
    if problem == COULD_NOT_READ:       # the raw reason still shows, as before (last_run_failed)
        problem = None
    if attention and b["state"] == UP_TO_DATE:
        b = _attend(b, needs, problem)
    elif (b["state"] in (SURVEY_AGAIN, REIMPORT) and not stale["counts"] and not failed_counts and not got["to_send"]
          and any(n["counts"] for n in needs)):
        # Listed for something other than its age: the press is that thing's, not Survey again (W2c H2). One with
        # confirmed classes to send keeps Survey again: old results are never what is published.
        b = _attend({k: v for k, v in b.items() if k not in ("run", "steps", "reads", "why", "refused", "lab")}, needs, problem)
    return {"kind": kind, "slug": slug, "numbers": got["numbers"][:3], "status": parts,
            "status_words": " · ".join(f"{x['words']} {_date(x['at'])}" if x["at"] else x["words"] for x in parts), "needs_you": _answered_first(b, needs)[:3], "button": b,
            "in_flight": act["in_flight"], "in_flight_words": act["in_flight_words"],
            "in_flight_since": act.get("in_flight_since"),
            "last_activity_at": act["last_activity_at"], "last_run_failed": act.get("last_run_failed", ""),
            "last_run_problem": problem,
            "publish_waits": [w for w in waits if not w["yours"]],
            "published": published,
            "disposition": disposition, "taken_on": taken_on,
            "needs_attention": attention, **({"moved": got["moved"]} if got.get("moved") else {}),
            "not_published": published is False, "stale": stale, "change_check": checks["latest"],
            # Offered once there is something to compare with: a survey or an import.
            "can_check": since is not None, "could_not_read": unread_parts,
            "surveyed_at": got.get("surveyed_at") or None, "surveyed_by": got.get("surveyed_by") or None,
            "imported_at": None if got.get("import_unread") else (got.get("imported_at") or None),
            "import_unread": bool(got.get("import_unread")),
            "source_modified_at": got.get("source_modified_at") if parse_time(got.get("source_modified_at")) else None}
