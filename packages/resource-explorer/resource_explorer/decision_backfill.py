"""The decision trace's one-time backfill: decisions derived from history RE kept before the trace went live (D0).

``resource-explorer decisions backfill [--dry-run]``. Never run by this package's code or tests against a live registry:
running it on an install is a write to that install's registry and needs its owner's word.

**Sources** (each row of each, at most one decision):

- ``investigations``: kind ``define`` / ``create``, the actor its ``created_by``, the root the investigation itself.
- ``work_lists``: kind ``define`` / ``create``, the actor its ``created_by``, the root the work list itself.
- investigation members (``working_set_members`` through ``investigation_resource_lists``) and ``work_list_members``:
  kind ``define`` / ``add_member`` at their ``added_at``; no actor was kept.
- ``repo_disposition_history``: kind ``disposition`` (``set``, ``change``, ``clear``), the actor its ``decided_by``;
  each change's ``outcome_of`` is the backfilled row it replaced. No root was kept: ``unfiled``. The reason is copied.
- ``activity_log`` publish runs: kind ``publish``; the actor only where the row has one; the root the row's own, else
  the entity's when the entity is an investigation or work list (an investigation's journal publish), else unfiled.
- ``resource_journal``: kind ``feedback`` / ``give`` (a note a person kept), the actor its ``author``; the note itself
  is never copied, only its id and who it was suggested to. A chat-turn entry is filed on its investigation
  (``journal.write_turn_entry``), so it takes that investigation's root and privacy.

**Every backfilled row:** ``source = 'backfill'``; ``offer = {"not_recorded": true}`` (no source kept what was
offered); ``actor`` only where the source recorded one, else ``"unknown"``, never guessed; the root only where recorded,
else ``unfiled``; any row whose entity is an investigation or work list takes that one's root, and one that no longer
exists is creator-only, never shared (its privacy can no longer be read); ``ts`` the source row's own time (a row with none is skipped and counted); visibility the root's, so a
private investigation's history stays its owner's.

**Idempotent.** A row's id is derived from its source key (``bf-`` + a hash of ``<source>:<key>``) and inserted with
``ON CONFLICT DO NOTHING``: a second run adds nothing. Source rows at or after the first live decision are skipped
(the trace recorded them, or they were not a person's choice).

**Reasons**: a disposition's decision row whose reason is blank is given the one its history row holds, only where the
two are certainly the same choice: a backfilled row by the history row it came from, unless a live decision could be that
choice too (a backfilled row has no root, so anyone may read it, and the live one may be private); a live one only when it is the one
decision that could be that row's (same resource and disposition, within two seconds) and that row is the only one that
could be its own. It then keeps the history row's id too. Everything uncertain is counted and left alone. A blank reason
in the history fills nothing: it does not prove that none was given, so the decision still says "not recorded".

**Owners** (the investigation-rights brief, part b2): an investigation with no recorded owner (``created_by`` blank)
gets one only from a recorded creator, which is a live ``define`` / ``create`` decision naming a person. Nothing else
in the registry records who created an investigation; the Egeria project's creator is not read (that needs Egeria,
and a project may have been created by RE's own account, not a person). No recorded creator: it stays ownerless. Each
owner set is itself a backfilled ``define`` / ``set_owner`` decision.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime

from resource_explorer import decision_log as dl
from resource_explorer import disposition_reasons as dr

UNKNOWN_ACTOR = "unknown"
SOURCE = "backfill"
#: Backfilled rows keep the first row version: from version 2 a blank reason says that none was given, and no history can.
ROW_VERSION = 1
NOT_A_PERSON = {"", dl.SERVICE_ACTOR, UNKNOWN_ACTOR}


@dataclass
class Row:
    source: str                 # which history it came from (the report's grouping)
    key: str                    # stable per source row
    ts: str
    actor: str
    root: dl.Root
    kind: str
    action: str
    entity_type: str = ""
    entity_slug: str = ""
    stage: str = ""
    choice: dict = field(default_factory=dict)
    outcome_of: str = ""
    reason: str = ""

    @property
    def id(self) -> str:
        return "bf-" + hashlib.sha256(f"{self.source}:{self.key}".encode()).hexdigest()[:32]


@dataclass
class Report:
    planned: Counter = field(default_factory=Counter)        # (source, kind) -> rows this run would add
    present: Counter = field(default_factory=Counter)        # (source, kind) -> rows already there
    skipped: Counter = field(default_factory=Counter)        # reason -> count
    owners: list = field(default_factory=list)               # (slug, owner) set, or to be set on a dry run
    written: int = 0
    reasons: list = field(default_factory=list)              # (decision id, history id, reason, choice) filled, or to be
    reasons_left: Counter = field(default_factory=Counter)   # why a history row's reason fills no decision -> count

    def lines(self) -> list[str]:
        out = []
        for (src, kind), n in sorted((self.planned + self.present).items()):
            out.append(f"{src:<28} {kind:<12} new {self.planned[(src, kind)]:>6}   already {self.present[(src, kind)]:>6}")
        for reason, n in sorted(self.skipped.items()):
            out.append(f"skipped: {reason}: {n}")
        out.append(f"owners from a recorded creator: {len(self.owners)}")
        out.append(f"reasons for decisions that have none: {len(self.reasons)}")
        for why, n in sorted(self.reasons_left.items()):
            out.append(f"reasons left alone: {why}: {n}")
        return out


# ── reading history ─────────────────────────────────────────────────────────────────────────────────────────────────

def _rows(registry, sql, params=()):
    with registry._conn() as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def _when(value) -> datetime | None:
    """A source time as an aware UTC datetime (a naive one is taken as UTC, as RE writes them); None when absent."""
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        d = value
    else:
        try:
            d = datetime.fromisoformat(str(value))           # 3.11+: accepts a trailing Z
        except ValueError:
            return None
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def _iso(value) -> str:
    d = _when(value)
    return d.isoformat(timespec="microseconds") if d else ""


def _actor(value) -> str:
    v = (value or "").strip()
    return v if v else UNKNOWN_ACTOR


def _investigation_roots(registry) -> dict[str, dl.Root]:
    roots = {}
    for r in _rows(registry, "SELECT slug, visibility, created_by FROM investigations"):
        roots[r["slug"]] = dl.Root("investigation", r["slug"],
                                   dl.CREATOR_ONLY if registry.is_creator_only(r) else dl.SHARED)
    return roots


def _work_list_roots(registry, inv_roots) -> dict[str, dl.Root]:
    roots = {}
    for r in _rows(registry, "SELECT slug, investigation FROM work_lists"):
        inv = (r.get("investigation") or "").strip()
        vis = inv_roots[inv].visibility if inv in inv_roots else dl.SHARED
        roots[r["slug"]] = dl.Root("work_list", r["slug"], vis)
    return roots


def _root_of(kind: str, slug: str, inv_roots, wl_roots) -> dl.Root | None:
    """The root of an investigation or work list, by its slug; None for any other kind. One that no longer exists is
    creator-only, never shared: its privacy can no longer be read, so it is not assumed (the actor still sees it)."""
    slug = (slug or "").strip()
    if kind == "investigation" and slug:
        return inv_roots.get(slug) or dl.Root("investigation", slug, dl.CREATOR_ONLY)
    if kind == "work_list" and slug:
        return wl_roots.get(slug) or dl.Root("work_list", slug, dl.CREATOR_ONLY)
    return None


def plan(registry) -> list[Row]:
    """Every decision the history implies, before the cutoff and dedupe (``run`` applies those)."""
    inv_roots = _investigation_roots(registry)
    wl_roots = _work_list_roots(registry, inv_roots)
    out: list[Row] = []

    for r in _rows(registry, "SELECT slug, display_name, description, project_classification, visibility, created_by,"
                             " created_at FROM investigations"):
        out.append(Row("investigations", f"create:{r['slug']}", _iso(r.get("created_at")), _actor(r.get("created_by")),
                       inv_roots[r["slug"]], "define", "create", "investigation", r["slug"], "investigation",
                       dl.changes({}, {k: r.get(k) for k in ("display_name", "description", "project_classification",
                                                             "visibility") if r.get(k)})))

    for r in _rows(registry, "SELECT slug, display_name, entity_type, investigation, created_by, created_at"
                             " FROM work_lists"):
        out.append(Row("work_lists", f"create:{r['slug']}", _iso(r.get("created_at")), _actor(r.get("created_by")),
                       wl_roots[r["slug"]], "define", "create", "work_list", r["slug"], "scouting",
                       {"display_name": dl._short(r.get("display_name") or ""), "entity_type": r.get("entity_type") or "",
                        "investigation": r.get("investigation") or ""}))

    for r in _rows(registry, "SELECT l.investigation_slug, m.entity_type, m.entity_slug, m.state, m.added_at"
                             " FROM investigation_resource_lists l JOIN working_set_members m"
                             " ON m.working_set_slug = l.working_set_slug"):
        inv = r["investigation_slug"]
        out.append(Row("investigation_members", f"{inv}:{r['entity_type']}:{r['entity_slug']}",
                       _iso(r.get("added_at")), UNKNOWN_ACTOR, _root_of("investigation", inv, inv_roots, wl_roots),
                       "define", "add_member", "investigation", inv, "investigation",
                       {"entity_type": r["entity_type"], "entity_slug": r["entity_slug"], "state": r.get("state") or ""}))

    for r in _rows(registry, "SELECT work_list_slug, entity_type, entity_slug, added_at FROM work_list_members"):
        wl = r["work_list_slug"]
        out.append(Row("work_list_members", f"{wl}:{r.get('entity_type') or ''}:{r['entity_slug']}",
                       _iso(r.get("added_at")), UNKNOWN_ACTOR, _root_of("work_list", wl, inv_roots, wl_roots),
                       "define", "add_member", "work_list", wl, "scouting",
                       {"entity_type": r.get("entity_type") or "", "entity_slug": r["entity_slug"]}))

    previous: dict[tuple, Row] = {}
    for r in _rows(registry, "SELECT id, entity_type, entity_slug, disposition, reason, decided_by, decided_at"
                             " FROM repo_disposition_history ORDER BY entity_type, entity_slug, decided_at, id"):
        ent = (r["entity_type"], r["entity_slug"])
        before = previous.get(ent)
        chosen = r.get("disposition") or ""
        was = before.choice["disposition"] if before else ""
        action = "clear" if chosen in ("", "undecided") else ("change" if was and was != "undecided" else "set")
        row = Row("repo_disposition_history", str(r["id"]), _iso(r.get("decided_at")), _actor(r.get("decided_by")),
                  dl.Root(), "disposition", action, r["entity_type"], r["entity_slug"], "scouting",
                  {"disposition": chosen or "undecided"}, outcome_of=before.id if before else "",
                  reason=_kept(r.get("reason")))
        out.append(row)
        previous[ent] = row

    for r in _rows(registry, "SELECT id, ts, entity_type, entity_slug, status, actor, root_type, root_slug"
                             " FROM activity_log WHERE operation = 'publish'"):
        # the row's own root where it kept one; else the entity's own, when the entity is an investigation or work
        # list (an investigation's journal publish); else unfiled
        root = (_root_of(r.get("root_type") or "", r.get("root_slug") or "", inv_roots, wl_roots)
                or _root_of(r.get("entity_type") or "", r.get("entity_slug") or "", inv_roots, wl_roots) or dl.Root())
        out.append(Row("activity_log", r["id"], _iso(r.get("ts")), _actor(r.get("actor")), root, "publish", "publish",
                       r.get("entity_type") or "", r.get("entity_slug") or "", "",
                       {"activity_id": r["id"], "status": r.get("status") or ""}))

    for r in _rows(registry, "SELECT id, entity_type, entity_slug, author, written_at, suggested_to"
                             " FROM resource_journal"):
        try:
            suggested = json.loads(r.get("suggested_to") or "[]")
        except ValueError:
            suggested = []
        # a chat-turn entry is filed on its investigation (journal.write_turn_entry): it takes that investigation's root
        root = _root_of(r.get("entity_type") or "", r.get("entity_slug") or "", inv_roots, wl_roots) or dl.Root()
        out.append(Row("resource_journal", r["id"], _iso(r.get("written_at")), _actor(r.get("author")), root,
                       "feedback", "give", r.get("entity_type") or "", r.get("entity_slug") or "", "",
                       {"journal_id": r["id"],
                        "suggested_to": [str(s) for s in suggested][:50] if isinstance(suggested, list) else []}))
    return out


def _cutoff(registry) -> datetime | None:
    """When the trace went live: the first live decision. History from then on is the live trace's."""
    rows = _rows(registry, "SELECT MIN(ts) AS first FROM decisions WHERE source = 'live'")
    return _when(rows[0]["first"]) if rows else None


def _present(registry, ids: list[str]) -> set[str]:
    found: set[str] = set()
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        found |= {r["id"] for r in _rows(registry, f"SELECT id FROM decisions WHERE id IN ({','.join('?' * len(chunk))})",
                                         tuple(chunk))}
    return found


def _owner_candidates(registry) -> list[tuple[str, str, str]]:
    """(slug, owner, decision id) for each ownerless investigation whose creation a live decision names a person for."""
    out = []
    for r in _rows(registry, "SELECT slug FROM investigations WHERE created_by IS NULL OR created_by = ''"):
        hits = _rows(registry, "SELECT id, actor FROM decisions WHERE source = 'live' AND kind = 'define'"
                               " AND action = 'create' AND entity_type = 'investigation' AND entity_slug = ?"
                               " ORDER BY ts LIMIT 1", (r["slug"],))
        if hits and (hits[0]["actor"] or "").strip() not in NOT_A_PERSON:
            out.append((r["slug"], hits[0]["actor"].strip(), hits[0]["id"]))
    return out


def _insert(conn, row: Row) -> int:
    offer, choice = dl.NOT_RECORDED, row.choice or {"recorded": True}
    dl._check_values(choice, "choice")
    return conn.execute(
        "INSERT INTO decisions (id, ts, actor, root_type, root_slug, entity_type, entity_slug, stage, kind, action, "
        "offer_json, choice_json, reason_code, reason_text, outcome_of, request_id, visibility, schema_version, "
        "source, source_key) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, '', ?, ?, ?, ?) "
        "ON CONFLICT(id) DO NOTHING",
        (row.id, row.ts, row.actor, row.root.root_type, row.root.root_slug, row.entity_type, row.entity_slug, row.stage,
         row.kind, row.action, json.dumps(offer, sort_keys=True), json.dumps(choice, sort_keys=True, default=str),
         row.reason, row.outcome_of, row.root.visibility, ROW_VERSION, SOURCE, f"{row.source}:{row.key}"),
    ).rowcount or 0


LIVE_TWIN = "a live decision could be the same choice, and may be private"


def _kept(reason) -> str:
    """A history row's reason as a decision may keep it: '' when it is longer than one may be (never cut short)."""
    try:
        return dr.check(reason)
    except dr.ReasonRefused:
        return ""


def _has_live_twin(h: dict, by_entity: dict, rooted: list) -> bool:
    """Whether a live decision could be this history row's choice: of this resource, or made inside something (which may
    be private) for a resource of this kind, whose slug may have changed since. The wide window: a doubt leaves it."""
    return any(dr.could_be(h, d, c, dr.HIDE_SECONDS)
               for d, c in [*by_entity.get((h["entity_type"], h["entity_slug"]), []), *rooted])


def _plan_reasons(registry, report: Report) -> tuple[set[str], set[str]]:
    """Which blank decision rows take which history row's reason (the module doc's rule), into the report. Returns the
    history rows a live decision already records, or could: a history row is written just before its decision, so the
    first one of the trace is older than the trace's own start, and must not be derived a second time. Also returns the
    ones a live decision might be (``_has_live_twin``): a row derived from one of those takes no reason."""
    history = _rows(registry, "SELECT id, entity_type, entity_slug, disposition, reason, decided_at"
                              " FROM repo_disposition_history ORDER BY id")
    made_from, linked, loose, rooted = {}, set(), [], []
    for d in _rows(registry, "SELECT id, ts, root_type, entity_type, entity_slug, choice_json, reason_text, source, source_key"
                             " FROM decisions WHERE kind = 'disposition' AND stage <> 'investigation'"):
        choice = dr.choice_of(d)
        if d["source"] == SOURCE:
            made_from[d["source_key"]] = d
            continue
        if d["root_type"] != dl.UNFILED:
            rooted.append((d, choice))
        if choice.get("history_id") is not None:
            linked.add(str(choice["history_id"]))
        else:
            loose.append((d, choice))
    by_entity: dict[tuple, list] = {}
    for d, choice in loose:
        by_entity.setdefault((d["entity_type"], d["entity_slug"]), []).append((d, choice))
    twins: set[str] = set()
    could: dict[str, list] = {}                     # history id -> the live decisions that could be its own
    claims: Counter = Counter()                     # decision id -> how many history rows it could belong to
    for h in history:
        if str(h["id"]) in linked or f"repo_disposition_history:{h['id']}" in made_from:
            continue
        near = [(d, c) for d, c in by_entity.get((h["entity_type"], h["entity_slug"]), []) if dr.could_be(h, d, c)]
        could[str(h["id"])] = near
        claims.update(d["id"] for d, _ in near)
    for h in history:
        hid = str(h["id"])
        if not (h["reason"] or "").strip() or hid in linked:
            continue
        own = made_from.get(f"repo_disposition_history:{hid}")
        if own is not None and own["reason_text"]:
            continue
        reason = _kept(h["reason"])
        if (own is not None or not could[hid]) and _has_live_twin(h, by_entity, rooted):
            report.reasons_left[LIVE_TWIN] += 1
            twins.add(hid)
        elif not reason:
            report.reasons_left["longer than a decision keeps"] += 1
        elif own is not None:
            report.reasons.append((own["id"], None, reason, None))
        elif not could[hid]:
            report.reasons_left["no decision recorded for it"] += 1
        elif len(could[hid]) > 1 or claims[could[hid][0][0]["id"]] > 1:
            report.reasons_left["more than one could match"] += 1
        else:
            d, choice = could[hid][0]
            report.reasons.append((d["id"], h["id"], reason, choice))
    return linked | {hid for hid, near in could.items() if near}, twins


def _fill_reasons(conn, report: Report) -> int:
    n = 0
    for decision_id, history_id, reason, choice in report.reasons:
        if history_id is None:
            n += conn.execute("UPDATE decisions SET reason_text = ? WHERE id = ? AND reason_text = ''",
                              (reason, decision_id)).rowcount or 0
        else:
            n += conn.execute("UPDATE decisions SET reason_text = ?, choice_json = ? WHERE id = ? AND reason_text = ''",
                              (reason, json.dumps({**choice, "history_id": history_id}, sort_keys=True, default=str),
                               decision_id)).rowcount or 0
    return n


#: Said when one source key came from more than one history row (a resource in two lists of one investigation).
SAME_KEY = "{source}: the same {what} more than once (one decision kept, the earliest)"


def _one_per_key(rows: list[Row], report: Report) -> list[Row]:
    """One row per decision id, as the write keeps them: a resource in two lists of one investigation is ONE membership
    (`investigation:type:slug`), so the dry run counts what the real run writes. The earliest is kept (a row without a
    time sorts last); each fold is counted in the report, never dropped silently."""
    best: dict[str, Row] = {}
    order: list[str] = []
    for row in rows:
        have = best.get(row.id)
        if have is None:
            best[row.id] = row
            order.append(row.id)
            continue
        report.skipped[SAME_KEY.format(source=row.source, what="member" if "members" in row.source else "row")] += 1
        t_new, t_have = _when(row.ts), _when(have.ts)
        if t_new is not None and (t_have is None or t_new < t_have):
            best[row.id] = row
    return [best[i] for i in order]


def run(registry, *, dry_run: bool = True) -> Report:
    """Plan, report, and (unless ``dry_run``) write: all of it in one transaction, so a failure writes nothing."""
    report = Report()
    cutoff = _cutoff(registry)
    rows = []
    for row in _one_per_key(plan(registry), report):
        when = _when(row.ts)
        if when is None:
            report.skipped[f"{row.source}: no time recorded"] += 1
            continue
        if cutoff is not None and when >= cutoff:
            report.skipped[f"{row.source}: at or after the trace went live"] += 1
            continue
        rows.append(row)
    present = _present(registry, [r.id for r in rows])
    live, twins = _plan_reasons(registry, report)
    for r in rows:
        if r.source == "repo_disposition_history" and r.key in twins:
            r.reason = ""
    recorded = {r.id for r in rows if r.source == "repo_disposition_history" and r.key in live and r.id not in present}
    if recorded:
        report.skipped["repo_disposition_history: a live decision already records it"] += len(recorded)
        rows = [r for r in rows if r.id not in recorded]
    new = [r for r in rows if r.id not in present]
    for r in rows:
        (report.present if r.id in present else report.planned)[(r.source, r.kind)] += 1
    owners = _owner_candidates(registry)
    report.owners = [(slug, owner) for slug, owner, _ in owners]
    # a row this run adds brings its own reason: not one left without a decision
    arriving = sum(1 for r in new if r.reason)
    if arriving:
        report.reasons_left["no decision recorded for it"] -= arriving
        report.reasons_left += Counter()
    if dry_run:
        return report
    now = datetime.now(UTC).isoformat(timespec="microseconds")
    inv_roots = _investigation_roots(registry)
    with registry.ambient_transaction() as conn:
        for row in new:
            report.written += _insert(conn, row)
        _fill_reasons(conn, report)
        for slug, owner, decision_id in owners:
            n = conn.execute("UPDATE investigations SET created_by = ? WHERE slug = ? AND "
                             "(created_by IS NULL OR created_by = '')", (owner, slug)).rowcount
            if n:
                report.written += _insert(conn, Row(
                    "investigation_owner", slug, now, dl.SERVICE_ACTOR,
                    _root_of("investigation", slug, inv_roots, {}), "define", "set_owner", "investigation",
                    slug, "investigation", {"owner": {"old": "", "new": owner}, "from_decision": decision_id}))
    return report
