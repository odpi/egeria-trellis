"""The decision trace's one-time backfill: decisions derived from history RE kept before the trace went live (D0).

``resource-explorer decisions backfill [--dry-run]``. Never run by this package's code or tests against a live registry:
running it on an install is a write to that install's registry and needs its owner's word.

**Sources** (each row of each, at most one decision):

- ``investigations``: kind ``define`` / ``create``, the actor its ``created_by``, the root the investigation itself.
- ``work_lists``: kind ``define`` / ``create``, the actor its ``created_by``, the root the work list itself.
- investigation members (``working_set_members`` through ``investigation_resource_lists``) and ``work_list_members``:
  kind ``define`` / ``add_member`` at their ``added_at``; no actor was kept.
- ``repo_disposition_history``: kind ``disposition`` (``set``, ``change``, ``clear``), the actor its ``decided_by``;
  each change's ``outcome_of`` is the backfilled row it replaced. No root was kept: ``unfiled``.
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

UNKNOWN_ACTOR = "unknown"
SOURCE = "backfill"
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

    def lines(self) -> list[str]:
        out = []
        for (src, kind), n in sorted((self.planned + self.present).items()):
            out.append(f"{src:<28} {kind:<12} new {self.planned[(src, kind)]:>6}   already {self.present[(src, kind)]:>6}")
        for reason, n in sorted(self.skipped.items()):
            out.append(f"skipped: {reason}: {n}")
        out.append(f"owners from a recorded creator: {len(self.owners)}")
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
    for r in _rows(registry, "SELECT id, entity_type, entity_slug, disposition, decided_by, decided_at"
                             " FROM repo_disposition_history ORDER BY entity_type, entity_slug, decided_at, id"):
        ent = (r["entity_type"], r["entity_slug"])
        before = previous.get(ent)
        chosen = r.get("disposition") or ""
        was = before.choice["disposition"] if before else ""
        action = "clear" if chosen in ("", "undecided") else ("change" if was and was != "undecided" else "set")
        row = Row("repo_disposition_history", str(r["id"]), _iso(r.get("decided_at")), _actor(r.get("decided_by")),
                  dl.Root(), "disposition", action, r["entity_type"], r["entity_slug"], "scouting",
                  {"disposition": chosen or "undecided"}, outcome_of=before.id if before else "")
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
        "source, source_key) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', '', ?, '', ?, ?, ?, ?) "
        "ON CONFLICT(id) DO NOTHING",
        (row.id, row.ts, row.actor, row.root.root_type, row.root.root_slug, row.entity_type, row.entity_slug, row.stage,
         row.kind, row.action, json.dumps(offer, sort_keys=True), json.dumps(choice, sort_keys=True, default=str),
         row.outcome_of, row.root.visibility, dl.SCHEMA_VERSION, SOURCE, f"{row.source}:{row.key}"),
    ).rowcount or 0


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
    new = [r for r in rows if r.id not in present]
    for r in rows:
        (report.present if r.id in present else report.planned)[(r.source, r.kind)] += 1
    owners = _owner_candidates(registry)
    report.owners = [(slug, owner) for slug, owner, _ in owners]
    if dry_run:
        return report
    now = datetime.now(UTC).isoformat(timespec="microseconds")
    inv_roots = _investigation_roots(registry)
    with registry.ambient_transaction() as conn:
        for row in new:
            report.written += _insert(conn, row)
        for slug, owner, decision_id in owners:
            n = conn.execute("UPDATE investigations SET created_by = ? WHERE slug = ? AND "
                             "(created_by IS NULL OR created_by = '')", (owner, slug)).rowcount
            if n:
                report.written += _insert(conn, Row(
                    "investigation_owner", slug, now, dl.SERVICE_ACTOR,
                    _root_of("investigation", slug, inv_roots, {}), "define", "set_owner", "investigation",
                    slug, "investigation", {"owner": {"old": "", "new": owner}, "from_decision": decision_id}))
    return report
