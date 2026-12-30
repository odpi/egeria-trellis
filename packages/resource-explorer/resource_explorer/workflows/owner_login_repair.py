"""`resource-explorer repair owner-logins`: add the login to owners that Resource Explorer wrote in Egeria before it
recorded logins. By default it only lists what it would change. What counts as evidence that Resource Explorer wrote an
owner is in `owner_logins`; every other owner is listed as "not changed", with the reason.

It covers what Resource Explorer writes an owner on: repositories, databases and their servers, schemas, survey reports
and architecture elements. Kept out of the CLI module so it can be run and tested without one."""
from __future__ import annotations

import json
import logging
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Optional

log = logging.getLogger(__name__)

OK, FAILED = 0, 1
PAGE = 200
MAX_EMPTY_ROWS = 20_000       # places in a row that Egeria filtered out, before the read gives up

INCOMPLETE = "the list may be incomplete"

#: (what a person calls it, its Egeria type). Subtypes are found with their type.
KINDS = (
    ("repository", "SourceControlLibrary"),
    ("database", "Database"),
    ("server", "SoftwareServer"),
    ("schema", "DeployedDatabaseSchema"),
    ("survey report", "SurveyReport"),
    ("architecture component", "SolutionComponent"),
    ("architecture blueprint", "SolutionBlueprint"),
    ("architecture port", "SolutionPort"),
)

ADD, KEEP, UNKNOWN = "add", "not changed", "could not be checked"


@dataclass(frozen=True)
class Item:
    """One element that has an owner, and what is to be done about its login."""

    kind: str
    guid: str
    name: str
    outcome: str
    found: Any = None            # `owner_logins.Missing`
    why: str = ""
    slug: str = ""               # the database whose record this rests on, when it does

    def words(self) -> str:
        owner = self.found.owner.get("owner", "") if self.found is not None else ""
        shown = f"{self.kind} {self.name} ({self.guid})" + (f", owner {owner}" if owner else "")
        if self.outcome == ADD:
            return f"{shown}: add login {self.found.login} · {self.found.evidence}"
        return f"{shown}: {self.outcome} · {self.why}"


def _owned_elements(client, type_name: str):
    """Every element of this type that has an `Ownership`, as pyegeria's `PageResult`. A short or an empty page is not
    the end: Egeria filters a page after cutting it. `complete` is True only when Egeria confirmed the end."""
    from pyegeria.core.paging import page_all, paging_for

    def fetch(start: int, size: int):
        return client.find_metadata_elements(body={
            "class": "FindRequestBody", "metadataElementTypeName": type_name, "startFrom": start, "pageSize": size,
            "matchClassifications": {"class": "SearchClassifications", "matchCriteria": "ALL",
                                     "conditions": [{"name": "Ownership"}]}})

    return page_all(fetch, fetch_page_size=PAGE, max_empty_rows=MAX_EMPTY_ROWS,
                    **paging_for("find_metadata_elements", client))


def _name_of(element: dict) -> str:
    values = (element.get("elementProperties") or {}).get("propertyValueMap") or {}
    for key in ("displayName", "resourceName", "qualifiedName"):
        value = (values.get(key) or {}).get("primitiveValue") if isinstance(values.get(key), dict) else None
        if value:
            return str(value)
    return "(no name)"


class _Records:
    """What Resource Explorer's own tables say about who wrote and who published."""

    def __init__(self, registry):
        from resource_explorer.catalogue_commit import P_OWNER_WRITTEN
        from resource_explorer.owner_logins import REPORT_ROWS

        self.registry = registry
        self.databases: dict[str, str] = {}              # element guid -> database slug
        self.repositories: dict[str, str] = {}           # element guid -> repository slug; its reports too
        for entity in registry.list_databases():
            for row in registry.list_catalogue_commit_proofs(entity.slug):
                if row["proof"] == P_OWNER_WRITTEN and row.get("element_guid"):
                    self.databases[row["element_guid"]] = entity.slug
        for project in registry.list_all():
            guid = registry.get_egeria_asset_guid(project.slug)
            if guid:
                self.repositories[guid] = project.slug
            for row in registry.list_catalogue_commit_proofs(project.slug):
                if row["proof"] in REPORT_ROWS and row.get("element_guid"):
                    self.repositories[row["element_guid"]] = project.slug

    def evidence(self, guid: str) -> dict:
        from resource_explorer.catalogue_commit import owner_written, owner_written_by
        from resource_explorer.owner_logins import publishers_of

        slug = self.databases.get(guid)
        if slug:
            return {"written": owner_written(self.registry, slug, guid),
                    "written_by": owner_written_by(self.registry, slug, guid)}
        slug = self.repositories.get(guid)
        return {"published_by": publishers_of(self.registry, slug, guid)} if slug else {}


def judge(kind: str, element: dict, records: _Records) -> Item:
    from resource_explorer.owner_logins import missing_login

    guid, name = str(element["elementGUID"]), _name_of(element)
    try:
        found = missing_login(element, **records.evidence(guid))
    except Exception as exc:  # noqa: BLE001 - one element that cannot be judged never stops the others
        return Item(kind, guid, name, UNKNOWN, why=str(exc)[:300])
    if not found.login:
        return Item(kind, guid, name, KEEP, found, found.reason)
    return Item(kind, guid, name, ADD, found, slug=records.databases.get(guid, ""))


def repair_owner_logins(*, apply: bool, say: Callable[[str], None], only: Iterable[str] = (), registry=None,
                        reader=None, writer=None) -> int:
    """List, or with `apply` add, the missing logins. `only`: element GUIDs to look at; none = all. The exit code."""
    from resource_explorer.egeria_clients import Daemon, DaemonReason, acting_as

    with acting_as(Daemon(DaemonReason.OWNER_LOGINS)):
        return _repair(apply, say, {g.strip() for g in only if g and g.strip()}, registry, reader, writer)


def _repair(apply: bool, say: Callable[[str], None], only: set[str], registry, reader, writer) -> int:
    from resource_explorer.egeria_identity import _metadata_client, classification_client

    if registry is None:
        from resource_explorer.registry import ProjectRegistry

        registry = ProjectRegistry()
    try:
        reader = reader or _metadata_client()
        records = _Records(registry)
    except Exception as exc:  # noqa: BLE001 - nothing has been written
        say(f"Could not start: {exc}. Nothing was changed.")
        return FAILED

    items: list[Item] = []
    unread = 0
    for kind, type_name in KINDS:
        try:
            read = _owned_elements(reader, type_name)
            items += [judge(kind, e, records) for e in read.items if not only or e["elementGUID"] in only]
            if not read.complete:
                unread += 1
                say(f"{kind}: {INCOMPLETE}: {read.note}")
        except Exception as exc:  # noqa: BLE001 - one kind that cannot be read does not stop the others
            unread += 1
            say(f"{kind}: Egeria could not be read: {exc}")
    for guid in sorted(only - {i.guid for i in items}):
        say(f"{guid}: not found among the elements this covers that have an owner"
            + (f"; {INCOMPLETE}" if unread else ""))
    for item in items:
        say(item.words())
    to_add = [i for i in items if i.outcome == ADD]
    say(_counts(items, complete=not unread))
    if not apply or not to_add:
        if to_add:
            say("Nothing was changed. To add these logins, run this again with --apply")
        return FAILED if unread else OK

    try:
        writer = writer or classification_client()
    except Exception as exc:  # noqa: BLE001 - nothing has been written
        say(f"Could not write to Egeria: {exc}. Nothing was changed.")
        return FAILED
    done = [(item, _add(item, reader, writer, registry, records)) for item in to_add]
    for item, words in done:
        say(f"{item.kind} {item.name} ({item.guid}): {words or 'login added'}")
    failed = sum(bool(w) for _, w in done)
    summary = (f"{len(done) - failed} of {len(done)} owners given their login in Egeria"
               + (f" · {INCOMPLETE}" if unread else ""))
    _record(registry, "error" if failed or unread else "ok", summary,
            [{"kind": i.kind, "guid": i.guid, "name": i.name, "login": i.found.login, "evidence": i.found.evidence,
              "words": w or "login added"} for i, w in done])
    say(summary + (f" · {failed} not done" if failed else ""))
    return FAILED if failed or unread else OK


def _add(item: Item, reader, writer, registry, records: _Records) -> str:
    """Add one login. '' when Egeria shows it afterwards, else what went wrong. The element is read again first: an
    owner somebody changed since the list was made is left alone."""
    from resource_explorer.owner_logins import BY_RECORD, owned_by

    try:
        now = judge(item.kind, reader.get_metadata_element_by_guid(item.guid), records)
        if now.outcome != ADD or now.found != item.found:
            return "left alone: it changed while this ran"
        body = item.found.body()
        writer.add_ownership_to_element(item.guid, body)
        if item.found.evidence == BY_RECORD:
            _record_written(registry, item, body)
        after = owned_by(reader.get_metadata_element_by_guid(item.guid))
    except Exception as exc:  # noqa: BLE001 - said for this element; the next is still tried
        return f"not added: {type(exc).__name__}: {str(exc)[:300]}"
    if after is None or after.user_ids != [item.found.login] or after.text != item.found.owner:
        return "Egeria does not show the login afterwards"
    return ""


def _record_written(registry, item: Item, body: dict) -> None:
    """Keep the record in step with Egeria, so that an owner signed on Context can still replace this one."""
    from resource_explorer.catalogue_commit import _record_owner_written, owner_written_by
    from resource_explorer.catalogue_gateway import OWNERSHIP_WRITTEN

    by = owner_written_by(registry, item.slug, item.guid)
    _record_owner_written(registry, item.slug, item.guid, "", by)({k: body["properties"][k] for k in OWNERSHIP_WRITTEN})


def _counts(items: list[Item], *, complete: bool) -> str:
    """The totals, by kind and by reason. A list that was not read to its end has no totals: it says "at least"."""
    lines = [f"{'' if complete else 'At least '}{len(items)} element{'' if len(items) == 1 else 's'} with an owner"
             + ("" if complete else f" · {INCOMPLETE}, so these are not totals")]
    tally = Counter((i.kind, i.outcome, i.found.evidence if i.outcome == ADD else i.why) for i in items)
    for kind, _type in KINDS:
        rows = [(outcome, why, n) for (k, outcome, why), n in tally.items() if k == kind]
        for outcome, why, n in sorted(rows, key=lambda r: ((ADD, KEEP, UNKNOWN).index(r[0]), r[1])):
            lines.append(f"  {kind}: {n} {'to add a login to' if outcome == ADD else outcome} · {why}")
    return "\n".join(lines)


def _record(registry, status: str, summary: str, done: list[dict]) -> Optional[str]:
    """One activity row for a run that wrote. Its loss never hides what the run did."""
    from resource_explorer.registry import ActivityEntry

    try:
        registry.write_activity(ActivityEntry(
            id=str(uuid.uuid4()), ts=datetime.now(timezone.utc).isoformat(), operation="publish", intent="curate",
            entity_type="egeria", entity_slug="owners", entity_name="Owners in Egeria", entity_location="",
            status=status, summary=summary, detail=json.dumps({"owners": done}), items=[]))
    except Exception:  # noqa: BLE001 - said in the log; the owners are what they are
        log.warning("the owner login repair could not be written to the activity log", exc_info=True)
