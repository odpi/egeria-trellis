"""One Publish per page (Brief F, owner 2026-10-11): what the press sends besides the resource's own report.

The project owner, 2026-10-11, verbatim: "I think there should be one publish button, but each section can have a
save or indication that it will be published when the user presses publish - I thought we were going with a single
publish per page."

The press, in order, as the signed-in person (Caller):

1. the resource's own publish (a repository's survey report, a database's catalog, a file system's catalog);
2. its tags and its group's Folio membership (`curation_egeria.sync_curation`, Brief T's kinds and rules);
3. its documentation sources not yet in Egeria, as ExternalReferences (§10: the same call the database and file
   system publishes already make, `publish_local_doc_sources`);
4. the PRESSER's own pending rating and notes (`feedback_egeria.publish_my_feedback`): never anyone else's.

**One source (§5b rule 1).** `goes_out` is what the Publish band lists before the press. Each part of it comes from
the SAME function the write acts on: `curation_plan` (sync_curation enqueues exactly its actions),
`feedback_egeria.feedback_plan` / `to_send` (publish_my_feedback sends exactly those), and
`unpublished_doc_sources` (publish_local_doc_sources publishes exactly those). Nothing here re-derives a list.
"""
from __future__ import annotations

import logging

log = logging.getLogger(__name__)


def unpublished_doc_sources(registry, entity_type: str, slug: str) -> list[dict]:
    """The documentation sources declared in RE that have no ExternalReference in Egeria yet: what a Publish sends
    (and the ONLY list `publish_local_doc_sources` publishes)."""
    return [row for row in registry.list_doc_sources(entity_type, slug) if not row.get("egeria_external_ref_guid")]


#: A database's Publish needs a scope: until one is chosen the press is refused, so nothing saved goes with it.
WILL_PUBLISH = "saved · will publish"
WAITS_FOR_SCOPE = "saved · waits until a scope is chosen"


def waits_for_scope(registry, entity_type: str, slug: str) -> bool:
    """Whether this is a database with no scope declared: the commit answers 409 (`catalogue_commit.start_commit`,
    the same baselines read), so its saved items wait."""
    return entity_type == "database" and not registry.list_catalogue_scope_baselines(slug)


def with_waiting_words(registry, entity_type: str, slug: str, items: list[dict]) -> list[dict]:
    """`items` (each with a `word`) with "will publish" said as what it is while no scope is chosen."""
    if not waits_for_scope(registry, entity_type, slug):
        return items
    return [{**i, "word": WAITS_FOR_SCOPE} if i.get("word") == WILL_PUBLISH else i for i in items]


def goes_out(registry, entity_type: str, slug: str, viewer: str) -> dict:
    """What `viewer`'s next Publish sends besides the resource's own report, each with its state. Read-only."""
    from resource_explorer import curation_egeria as ce
    from resource_explorer import feedback_egeria as fe

    curation = ce.curation_plan(registry, entity_type, slug)
    findable = [{"kind": i.kind, "name": i.name, "label": i.label, "state": i.state, "word": i.word,
                 "action": i.action or ("link" if i.state == ce.NOT_YET else "")}
                for i in curation["items"]
                if i.action or i.cancel_ids or i.state == ce.NOT_YET]
    fplan = fe.feedback_plan(registry, entity_type, slug, viewer=viewer)
    mine = [{"kind": i.kind, "id": i.id, "state": i.state, "word": i.word} for i in fe.to_send(fplan)]
    docs = [{"id": d.get("id"), "label": d.get("label") or d.get("url") or "", "url": d.get("url") or "",
             "word": WILL_PUBLISH} for d in unpublished_doc_sources(registry, entity_type, slug)]
    waiting = sum(1 for i in fplan["ratings"] + fplan["notes"] if i.state == fe.WAITING)
    values = [{"count": _data_values_waiting(registry, entity_type, slug), "word": WILL_PUBLISH}]
    terms = [{"count": _terms_waiting(registry, entity_type, slug), "word": WILL_PUBLISH}]
    findable, mine, docs, values, terms = (with_waiting_words(registry, entity_type, slug, x)
                                           for x in (findable, mine, docs, values, terms))
    return {"viewer": viewer, "in_egeria": bool(curation["element_guid"]),
            "findable": findable, "feedback": mine, "doc_sources": docs,
            "waiting_for_others": waiting,
            # Not in `count`: the verdicts travel only inside the survey report, never on their own.
            "verdicts": stored_verdicts_summary(registry, slug) if entity_type == "database" else None,
            # Data-class matches confirmed (or, on a database, withdrawn) since the last Publish.
            "data_values": values[0],
            # Glossary terms confirmed (or, on a database, withdrawn) since the last Publish.
            "glossary_terms": terms[0],
            # A file system's confirmed columns that are noted and not linked: the press looks for them again ({count, words}).
            "columns": _columns_to_look_for(registry, entity_type, slug),
            # Confirmed matches that do not go with it, and what to do first ({count, words}, or None).
            "match_again": _match_again(registry, entity_type, slug),
            "count": len(findable) + len(mine) + len(docs) + values[0]["count"] + terms[0]["count"]}


def _data_values_waiting(registry, entity_type: str, slug: str) -> int:
    from resource_explorer import db_review, fs_review

    review = {"database": db_review, "filesystem": fs_review}.get(entity_type)
    return review.waiting(registry, slug) if review else 0


def _terms_waiting(registry, entity_type: str, slug: str) -> int:
    from resource_explorer import glossary_terms

    return glossary_terms.waiting(registry, entity_type, slug) if entity_type in glossary_terms.KINDS else 0


def _columns_to_look_for(registry, entity_type: str, slug: str) -> dict | None:
    """Not in `count`: looking again is no change of the person's waiting to be sent."""
    from resource_explorer import file_column_links

    n = file_column_links.not_linked(registry, slug) if entity_type == "filesystem" else 0
    return {"count": n, "words": file_column_links.CHECKS_WORDS} if n else None


def _match_again(registry, entity_type: str, slug: str) -> dict | None:
    from resource_explorer import db_review

    return db_review.match_again(registry, slug) if entity_type == "database" else None


def stored_verdicts_summary(registry, slug: str) -> dict:
    """What the next Publish of a database adds from the stored column-profile verdicts (#759,
    DESIGN-PUBLISHING-COLUMN-VERDICTS.md §1): the latest batch's date and how many columns it covers. Read-only.

    `state` is `stored` or `none_stored`, and `unknown` when the read failed: an unread store is never
    "no verdicts". Columns no longer in the kept inventory are dropped at the press, and the press says how many.
    """
    try:
        rows = registry.query_detail_rows("database_column_matches", slug)
    except Exception as exc:  # noqa: BLE001
        log.warning("Publish: could not read the stored verdicts for %s: %s", slug, exc)
        return {"state": "unknown", "word": "verdicts: could not be read"}
    if not rows:
        return {"state": "none_stored", "word": "none stored · run Data Class Match to have some"}
    batch = rows[0].get("surveyed_at", "")
    columns = len({(r.get("schema_name"), r.get("table_name"), r.get("column_name")) for r in rows})
    return {"state": "stored", "batch": batch, "columns": columns,
            "word": f"{columns} columns · measured {batch[5:10]} · will publish"}


def _waiting_word(item: dict) -> str:
    """A tag or group change still in the queue: why, when access could not be re-checked, else what happens next."""
    from resource_explorer.egeria_outbox import ACCESS_WAIT_WORDS

    why = str(item.get("reason") or "")
    return f"not sent yet · {why if why.startswith(ACCESS_WAIT_WORDS) else 'Resource Explorer will try again'}"


def send_with_publish(registry, entity_type: str, slug: str, asset_guid: str, presser: str, *,
                      doc_sources: bool = True) -> dict:
    """Everything after the resource's own publish, as the presser (the request's Caller). Best-effort per part:
    a part that fails says so in its own key and never fails the press; each item's state is read from its rows."""
    out: dict = {}
    if not asset_guid:
        out["skipped"] = "the resource is not in Egeria, so nothing else was sent"
        return out
    from resource_explorer.lab_mode import lab_words_for

    if (lab := lab_words_for(registry, entity_type, slug, "tags, group, feedback and documentation sources")):
        out["skipped"] = lab
        return out
    from resource_explorer import curation_egeria as ce
    from resource_explorer import feedback_egeria as fe

    try:
        # Round 2: the PRESSER sends other people's saved tags and group under their own name, so the presser is
        # checked per item (`per_item_access`, the operations Egeria checks for each change); a refusal is that
        # item's "not permitted" (from its retired row), never the whole press. The inline drain runs as the
        # presser, so Egeria checks again itself.
        res = ce.sync_curation(registry, entity_type, slug, asset_guid=asset_guid, check_access=False,
                               per_item_access=True, by=presser)
        queued = set(res.get("queued") or [])
        items = res.get("items") or []
        # Sent is what the re-read plan says is in Egeria (or taken out of it), never what was queued. A change still
        # waiting is said whichever press queued it: otherwise the next press would say there was nothing to send.
        landed = sum(1 for i in items if i.get("row_id") in queued and i.get("state") in (ce.IN_EGERIA, ce.UNLINKED))
        # The same for one Egeria refused: it is not sent again on its own, so every press names it, with why, until it
        # is retried or removed on Describe.
        failed = [{"kind": i["kind"], "name": i["name"], "word": _waiting_word(i) if i["state"] == ce.PENDING else i["word"]}
                  for i in items if i.get("state") in (ce.PENDING, ce.RETRYING, ce.FAILED)]
        failed += [{"kind": n["kind"], "name": n["name"], "word": f"not permitted · {n['reason']}"}
                   for n in res.get("not_permitted") or []]
        out["findable"] = {"queued": len(queued), "sent": landed, "to_send": res.get("to_send", 0), "failed": failed}
    except Exception as exc:  # noqa: BLE001
        log.warning("Publish: tags/group for %s %s failed: %s", entity_type, slug, exc)
        out["findable"] = {"error": f"{type(exc).__name__}: {exc}"}
    # `doc_sources=False` when the resource's own publish already sent them this press (a repository's
    # EgeriaPublisher does): a source that failed there is not sent a second time in the same press (round 3).
    if doc_sources and unpublished_doc_sources(registry, entity_type, slug):
        try:
            from resource_explorer.web.routes.doc_sources import publish_local_doc_sources

            res = publish_local_doc_sources(entity_type, slug, asset_guid, registry=registry)
            out["doc_sources"] = {"published": sum(1 for r in res if r.get("ok") and not r.get("skipped")),
                                  "failed": [r for r in res if not r.get("ok")]}
        except Exception as exc:  # noqa: BLE001
            log.warning("Publish: documentation sources for %s %s failed: %s", entity_type, slug, exc)
            out["doc_sources"] = {"error": f"{type(exc).__name__}: {exc}"}
    try:
        res = fe.publish_my_feedback(registry, entity_type, slug, asset_guid, presser)
        queued = set(res.get("queued") or [])
        out["feedback"] = {"queued": len(queued), "refused": res.get("refused", ""),
                           "failed": [{"kind": i["kind"], "id": i["id"], "word": i["word"]}
                                      for i in (res.get("ratings") or []) + (res.get("notes") or [])
                                      if i.get("row_id") in queued and i.get("state") in (fe.NOT_SENT, fe.NOT_PERMITTED)],
                           "not_permitted": res.get("not_permitted") or [], "unread": res.get("unread") or [],
                           "to_send": res.get("to_send", 0)}
    except Exception as exc:  # noqa: BLE001
        log.warning("Publish: feedback for %s %s failed: %s", entity_type, slug, exc)
        out["feedback"] = {"error": f"{type(exc).__name__}: {exc}"}
    return out


#: A step or press whose own publish worked while one of these items did not go: never "failed", which would say the
#: publish failed (and stop what follows it).
PARTLY_SENT = "partly sent"


def failures(sent: dict) -> list[dict]:
    """Every item of one `send_with_publish` answer that did not go, as `{"what", "word"}`."""
    out: list[dict] = []
    f, d, m = (sent.get(k) or {} for k in ("findable", "doc_sources", "feedback"))
    if f.get("error"):
        out.append({"what": "tags and group", "word": f"not sent · {f['error']}"})
    out += [{"what": f"{i['kind']} {i['name']}", "word": i["word"]} for i in f.get("failed") or []]
    if d.get("error"):
        out.append({"what": "documentation sources", "word": f"not sent · {d['error']}"})
    out += [{"what": "documentation source", "word": f"not sent · {r.get('error') or 'failed'}"}
            for r in d.get("failed") or []]
    if m.get("error"):
        out.append({"what": "your feedback", "word": f"not sent · {m['error']}"})
    if m.get("refused") and m.get("to_send"):
        out.append({"what": "your feedback", "word": f"not sent · {m['refused']}"})
    name = {"rating": "your rating", "note": "your note"}
    out += [{"what": name.get(i["kind"], i["kind"]), "word": i["word"]} for i in m.get("failed") or []]
    out += [{"what": name.get(i["kind"], i["kind"]), "word": i["reason"]} for i in m.get("not_permitted") or []]
    out += [{"what": name.get(i["kind"], i["kind"]), "word": i["reason"]} for i in m.get("unread") or []]
    return out


def outcome(sent: dict) -> tuple[str, str]:
    """(state, words) of one `send_with_publish` answer: "done", "skipped" (nothing to send) or `PARTLY_SENT`."""
    if sent.get("skipped"):
        return "skipped", sent["skipped"]
    f, d, m = (sent.get(k) or {} for k in ("findable", "doc_sources", "feedback"))
    went = [(f.get("sent", 0), "tags and group"), (d.get("published", 0), "documentation sources"),
            (m.get("queued", 0) - len(m.get("failed") or []), "your rating and notes")]
    words = [f"{what} {n} sent" for n, what in went if n > 0]
    bad = failures(sent)
    if bad:
        return PARTLY_SENT, " · ".join([f"{b['what']}: {b['word']}" for b in bad] + words)
    return ("done", " · ".join(words)) if words else ("skipped", "nothing saved to send")
