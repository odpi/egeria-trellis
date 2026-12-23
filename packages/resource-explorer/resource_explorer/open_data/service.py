"""Registration, search, directory run and import for open data (slice OD1).

Nothing here surveys, profiles or publishes, and nothing writes to Egeria.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

from resource_explorer.open_data import match as match_mod
from resource_explorer.open_data.absence import NOT_REPORTED
from resource_explorer.open_data.ckan import NotCkan
from resource_explorer.open_data.adapters import (
    Adapter, Price, adapter_for_api_kind, discover_adapters, price)
from resource_explorer.open_data.store import OpenDataStore, is_reserved_portal, normalise_url, now, slugify

log = logging.getLogger(__name__)

DEFAULT_IMPORT_CAP = 25
IMPORT_CAP_SETTING = "open_data.import_cap"
DEFAULT_SEARCH_PAGES = 2
MAX_SEARCH_PAGES = 20


class OpenDataError(ValueError):
    """A request RE refuses, with the words to show. The web maps it to 422 (or 404 via `NotFound`)."""


class NotFound(OpenDataError):
    pass


def import_cap(registry) -> int:
    """25 by default; Admin changes it through `app_settings` (`open_data.import_cap`)."""
    try:
        raw = registry.get_setting(IMPORT_CAP_SETTING)
        return max(1, int(raw)) if raw else DEFAULT_IMPORT_CAP
    except Exception:
        return DEFAULT_IMPORT_CAP


# ── registration ─────────────────────────────────────────────────────────────

def _check_url(url: str) -> str:
    u = (url or "").strip()
    if not u.lower().startswith(("http://", "https://")):
        raise OpenDataError("The base URL must start with http:// or https://")
    return u.rstrip("/")


def unique_slug(exists, base: str) -> str:
    slug, n = slugify(base), 2
    while exists(slug):
        slug, n = f"{slugify(base)}_{n}", n + 1
    return slug


def host_slug(url: str) -> str:
    """A portal's slug from its feed's host ("https://healthdata.gov/data.json" -> "healthdata_gov"), the way a hand
    registration names one (W60): a seed's display name ("healthdata.gov (U.S. Department of Health and Human Services)")
    made "healthdata.gov_u.s._department_of_health_and_human_services"."""
    from urllib.parse import urlparse

    host = (urlparse(url or "").hostname or "").lower()
    host = host[4:] if host.startswith("www.") else host
    return slugify(host.replace(".", "_")) if host else ""


def portal_secret_ref(slug: str) -> str:
    return f"{slug}::Open Data Portal Key"


def store_api_key(slug: str, api_key: str) -> str:
    """The key goes to the secrets store (`.omsecrets` projection), never a registry column. Returns the secret
    reference. Refuses when no store is configured: a key that is silently dropped is a portal that fails later."""
    from resource_explorer import omsecrets_store

    ref = portal_secret_ref(slug)
    try:
        held = omsecrets_store.write_credential(ref, "api_key", api_key)
    except omsecrets_store.SecretsFileUnreadable as exc:
        raise OpenDataError(f"The portal was not registered, because its key can't be stored: {exc}. Repair that file on "
                            "the server, then try again.") from None
    if not held:
        raise OpenDataError("No secrets store is configured on this server, so an API key cannot be held. "
                            "Register the portal without a key, or configure EGERIA_SECRETS_STORE_LOCAL_PATH.")
    return ref


def read_api_key(secret_ref: str) -> str:
    if not secret_ref:
        return ""
    from resource_explorer import omsecrets_store

    path = omsecrets_store.local_path()
    if not path:
        return ""
    entry = omsecrets_store._load(path)["secretsCollections"].get(secret_ref) or {}
    return str((entry.get("secrets") or {}).get("clearPassword") or "")


def register_portal(store: OpenDataStore, *, display_name: str, api_kind: str, base_url: str, api_key: str = "",
                    origin: str = "hand", registered_by: str = "", slug: str = "", transport=None) -> dict:
    cls = adapter_for_api_kind(api_kind, "portal")
    if cls is None:
        known = sorted(c.manifest.api_kind for c in discover_adapters().values() if c.manifest.role == "portal")
        raise OpenDataError(f"No adapter speaks {api_kind!r}; the adapters here speak {known}. "
                            f"A portal RE cannot search yet is kept through a directory import, not by hand.")
    typed, page_size = _check_url(base_url), None
    held = store.portal_by_url(typed)
    if held:
        raise OpenDataError(f"Already registered as '{held['display_name']}' ({held['slug']}).")
    base_url = typed
    try:
        probed = _probe(cls, typed, transport)
    except NotCkan as not_ckan:
        # TR-54 E1: a portal typed as CKAN whose /api/3/action is not there may still be a DCAT feed (DKAN 2, ArcGIS Hub ...)
        dcat = adapter_for_api_kind("DCAT-AP", "portal")
        try:
            probed = {**(_probe(dcat, typed, transport) or {}), "typed_as": api_kind}
        except OpenDataError as exc:
            raise OpenDataError(f"{not_ckan}; and it is not a DCAT catalog either: {exc}") from exc
        cls = dcat
    if probed:
        base_url = _check_url(probed["feed_url"])
        page_size = probed["page_size"] if isinstance(probed.get("page_size"), int) else None
    portal = _insert_portal(store, cls, display_name=display_name, api_kind=cls.manifest.api_kind,
                            base_url=base_url, api_key=api_key, origin=origin,
                            registered_by=registered_by, slug=slug, page_size=page_size)
    _log_registration(store, portal, typed, probed)
    return portal


def _log_registration(store, portal: dict, typed: str, probed: dict | None) -> None:
    """The activity entry of a registration. The row's `base_url` is the feed the probe found, so what the person
    typed is kept here. Best effort: the portal is registered whether or not the entry could be written."""
    import uuid
    from datetime import datetime, timezone

    from resource_explorer.registry import ActivityEntry

    try:
        store.registry.write_activity(ActivityEntry(
            id=str(uuid.uuid4()), ts=datetime.now(timezone.utc).isoformat(), operation="register_portal",
            intent="discovery", entity_type="open_data_portal", entity_slug=portal["slug"],
            entity_name=portal["display_name"], entity_location=portal["base_url"],
            summary=f"registered {portal['display_name']} ({portal['api_kind']})"
                    + (f"; the feed is {portal['base_url']}" if typed != portal["base_url"] else ""),
            annotations=[{"typed_url": typed, "feed_url": portal["base_url"], "probe": probed or {},
                          "registered_by": portal.get("registered_by", "")}]))
    except Exception:  # noqa: BLE001 - registered; only the note of the typed URL is lost
        log.warning("Could not record the registration of portal %s", portal.get("slug"), exc_info=True)


def _probe(cls, base_url: str, transport) -> dict | None:
    """What the adapter learns from the URL at registration (1 to 3 read-only calls for DCAT-AP), or None when the
    adapter has nothing to probe. A URL it cannot read is refused here, in the adapter's one sentence."""
    if cls.probe.__func__ is Adapter.probe.__func__:
        return None
    from resource_explorer.open_data.transport import TransportError

    if transport is None:
        if getattr(cls, "PROBE_OPTIONAL", False):
            return None
        raise ValueError("registering a portal whose adapter probes needs a transport")
    try:
        return cls.probe(base_url, transport)
    except NotCkan:
        raise
    except TransportError as exc:
        raise OpenDataError(str(exc)) from exc


def _insert_portal(store, cls, *, display_name, api_kind, base_url, api_key="", origin, registered_by, slug="",
                   page_size=None):
    if not display_name.strip():
        raise OpenDataError("A portal needs a name.")
    held = store.portal_by_url(base_url)
    if held:
        raise OpenDataError(f"Already registered as '{held['display_name']}' ({held['slug']}).")
    chosen = unique_slug(store.portal_exists, slug or display_name)
    ref = store_api_key(chosen, api_key) if api_key else ""
    m = cls.manifest if cls else None
    store.add_portal(slug=chosen, display_name=display_name.strip(), api_kind=api_kind, base_url=base_url,
                     secret_ref=ref, origin=origin, registered_by=registered_by, adapter=m.name if m else "",
                     calls_per_page=m.calls_per_page if m else None,
                     # a CKAN row keeps the manifest's size; a probed feed's own size wins
                     page_size=page_size if page_size else (m.page_size if m else None))
    return store.get_portal(chosen)


def register_directory(store: OpenDataStore, *, display_name: str, api_kind: str, base_url: str,
                       registered_by: str = "") -> dict:
    cls = adapter_for_api_kind(api_kind, "directory")
    if cls is None:
        known = sorted(c.manifest.api_kind for c in discover_adapters().values() if c.manifest.role == "directory")
        raise OpenDataError(f"No directory adapter speaks {api_kind!r}; the directory adapters here speak {known}.")
    if not display_name.strip():
        raise OpenDataError("A directory needs a name.")
    slug = unique_slug(store.get_directory, display_name)
    store.add_directory(slug=slug, display_name=display_name.strip(), api_kind=cls.manifest.api_kind,
                        base_url=_check_url(base_url), registered_by=registered_by)
    return store.get_directory(slug)


RESERVED_PORTAL_WORDS = ("'{name}' is not a portal: it is where datasets imported from a registered repository are "
                         "filed. There is nothing to search or re-read from it.")


def portal_adapter(portal: dict, transport) -> Adapter:
    if is_reserved_portal(portal):
        raise OpenDataError(RESERVED_PORTAL_WORDS.format(name=portal["display_name"]))
    cls = adapter_for_api_kind(portal["api_kind"], "portal")
    if cls is None:
        raise OpenDataError(f"No adapter for {portal['api_kind']} yet.")
    adapter = cls(portal["base_url"], transport, read_api_key(portal.get("secret_ref", "")))
    if portal.get("page_size"):
        adapter.page_size = portal["page_size"]
    return adapter


def directory_adapter(directory: dict, transport) -> Adapter:
    cls = adapter_for_api_kind(directory["api_kind"], "directory")
    if cls is None:
        raise OpenDataError(f"No directory adapter for {directory['api_kind']} yet.")
    return cls(directory["base_url"], transport)


def portal_cost(portal: dict) -> dict:
    cls = adapter_for_api_kind(portal["api_kind"], "portal")
    if cls is None:
        return {}
    m = cls.manifest
    return {"calls_per_page": portal.get("calls_per_page") or m.calls_per_page,
            "page_size": portal.get("page_size") or m.page_size, "needs_key": m.needs_key,
            "cost_note": m.cost_note.format(pages="the pages you choose") if m.cost_note else ""}


# ── search ───────────────────────────────────────────────────────────────────

def search_price(portal: dict, pages: int) -> dict:
    if is_reserved_portal(portal):
        raise OpenDataError(RESERVED_PORTAL_WORDS.format(name=portal["display_name"]))
    cls = adapter_for_api_kind(portal["api_kind"], "portal")
    if cls is None:
        raise OpenDataError(f"No adapter for {portal['api_kind']} yet: this portal cannot be searched.")
    if not 1 <= pages <= MAX_SEARCH_PAGES:
        raise OpenDataError(f"A search is 1 to {MAX_SEARCH_PAGES} pages.")
    p = price(cls.manifest, pages)
    p = Price(pages=p.pages, calls_per_page=portal.get("calls_per_page") or p.calls_per_page,
              page_size=portal.get("page_size") or p.page_size)
    note = cls.manifest.cost_note.format(pages=f"{pages} page{'s' if pages != 1 else ''}") if cls.manifest.cost_note else ""
    return {"pages": p.pages, "calls_per_page": p.calls_per_page, "calls": p.calls, "page_size": p.page_size,
            "line": p.line + (f" · {note}" if note else ""), "rows_at_most": p.pages * p.page_size}


def _licence_verdict(row: dict, need: dict) -> str:
    """"keep" | "drop" | "unknown". `need` maps a flag to the value the request requires (e.g. share_alike False)."""
    unknown = False
    for flag, wanted in (need or {}).items():
        have = row["licence"].get(flag, NOT_REPORTED)
        if have == NOT_REPORTED:
            unknown = True
        elif have != wanted:
            return "drop"
    return "unknown" if unknown else "keep"


def run_search(store: OpenDataStore, portal_slug: str, *, terms: str, filters: dict | None = None,
               pages: int = DEFAULT_SEARCH_PAGES, transport) -> dict:
    """Runs the paged search. Candidate rows carry the portal; a row a licence need rules out is dropped and
    counted; a row whose licence flag is not reported is kept and marked `licence_check: could not check`."""
    portal = store.get_portal(portal_slug)
    if not portal:
        raise NotFound(f"No portal '{portal_slug}'.")
    priced = search_price(portal, pages)
    filters = dict(filters or {})
    need = filters.pop("licence", None) or {}
    adapter = portal_adapter(portal, transport)
    rows, dropped, total, calls = [], 0, NOT_REPORTED, 0
    read, pages_read, filters_locally = 0, 0, False
    for page in range(1, pages + 1):
        got = adapter.search(terms, filters, page)
        pages_read = page
        if "read" in got:     # a feed: no search of its own, so the adapter read whole pages and kept what matched
            filters_locally, read = True, read + int(got["read"] or 0)
        # an adapter that knows what it spent says so (a one-document feed costs one call over many pages)
        calls += got["calls"] if "calls" in got else adapter.manifest.calls_per_page
        total = got["total"]
        for row in got["rows"]:
            verdict = _licence_verdict(row, need)
            if verdict == "drop":
                dropped += 1
                continue
            row = dict(row, portal_slug=portal["slug"], portal_name=portal["display_name"],
                       licence_check="could not check" if verdict == "unknown" else "")
            if row["identifier_kind"] == "portal_id" and row["dataset_id"] != NOT_REPORTED:
                row["identifier"] = f"{portal['slug']}:{row['dataset_id']}"
            rows.append(row)
        # `read` (when the adapter filters locally) counts the entries the page held: a page that filters to nothing was read
        if not got.get("read", len(got["rows"])) or (isinstance(total, int) and page * got["page_size"] >= total):
            break
    return {"portal": portal["slug"], "price": priced, "calls_made": calls, "total": total, "rows": rows,
            "licence_dropped": dropped, "retrieved_at": now(),
            **({"read": read, "pages_read": pages_read,
                "words": feed_search_words(len(rows) + dropped, read, pages_read, total, terms)} if filters_locally else {})}


def feed_search_words(matched: int, read: int, pages_read: int, total, terms: str) -> str:
    """What a feed search did (W62): a feed has no search, so 0 rows is "none of the 100 datasets on page 1 match",
    never a bare 0 beside the feed's total. A portal that searched (CKAN, Zenodo) keeps its own count."""
    pages = "page 1" if pages_read == 1 else f"pages 1–{pages_read}"
    what = f"'{terms}'" if (terms or "").strip() else "the filters"
    head = (f"none of the {read:,} datasets on {pages} match {what}" if not matched
            else f"{matched:,} of the {read:,} datasets on {pages} match {what}")
    more = total - read if isinstance(total, int) and total > read else 0
    return head + (f" · {more:,} more on later pages (a feed has no search)" if more else " · a feed has no search")


# ── import ───────────────────────────────────────────────────────────────────

#: Long enough for "could not read from <portal>: <url>: <what happened; what to do> [<library detail>]" to keep
#: its what-to-do part; the library detail at the end is what gets cut.
REFUSAL_WORDS_MAX = 400


@dataclass
class Chosen:
    portal_slug: str
    dataset_id: str


def _add_investigation_member(registry, investigation: str, dataset_slug: str, rationale: str) -> bool:
    """Put an imported dataset in the investigation's scope (its Folio) as an `open_data` member.

    Until TR-54 A1 an import only tagged the work list with `investigation=`, so the dataset never entered the
    investigation's scope. `keep_existing` so a repeat import never overwrites a rationale a person wrote. False when
    there is no such investigation: the caller says so rather than dropping it silently."""
    folio = registry.get_or_create_working_set(investigation) if investigation else None
    if not folio:
        return False
    registry.add_working_set_member(folio["slug"], "open_data", dataset_slug, membership_rationale=rationale,
                                    keep_existing=True)
    return True


def _existing_list(registry, work_list_slug: str) -> set[str] | None:
    """The datasets already on the named work list, or None when no list was named (the import makes a new one). Raises `NotFound`
    for a list that is not there: asked BEFORE any portal is read, so a wrong name costs no call."""
    from resource_explorer.work_lists import WorkLists

    if not work_list_slug:
        return None
    wl = WorkLists(registry).get(work_list_slug)
    if not wl:
        raise NotFound(f"No work list '{work_list_slug}'.")
    return {m["entity_slug"] for m in wl["members"] if m["entity_type"] == "open_data"}


def _join_list(registry, work_list_slug: str, members: set[str], dataset_slug: str) -> str:
    """Put a dataset RE already holds on the named list; the words for its row. One already there keeps its rationale."""
    from resource_explorer.work_lists import WorkLists

    if dataset_slug in members:
        return "already on this work list"
    WorkLists(registry).set_member(work_list_slug, dataset_slug, entity_type="open_data",
                                   rationale="already in RE's catalog; chosen again for this work list")
    members.add(dataset_slug)
    return "added to this work list"


def _investigation_outcome(registry, investigation: str, added: int) -> dict:
    """What the import says about the investigation: its name, how many members it added, and a note when it named one
    that does not exist (the datasets are then on the work list only). Rows say their own reason (`investigation`)."""
    out = {"investigation": investigation, "investigation_members": added}
    if investigation and not registry.get_investigation(investigation):
        out["investigation_note"] = f"no investigation '{investigation}': datasets kept on the work list only"
    return out


def import_datasets(store: OpenDataStore, chosen: list[Chosen], *, work_list_name: str, transport,
                    egeria_lookup, imported_by: str = "", investigation: str = "",
                    work_list_slug: str = "", registry=None) -> dict:
    """Import the chosen rows as `open_data` registrations into a work list. Re-reads each dataset from its portal
    (`describe`, one call each) so the stored record is the publisher's, retrieved now, not whatever a client sent.

    `work_list_slug` names an existing list to add to; without it a new list is made. A chosen dataset RE already holds is
    not imported again, and joins the existing list (each such row says so in `work_list_words`)."""
    from resource_explorer.work_lists import WorkLists

    registry = registry or store.registry
    cap = import_cap(registry)
    if len(chosen) > cap:
        raise OpenDataError(f"{len(chosen)} rows chosen; one import takes at most {cap} (Admin can change the cap).")
    if not chosen:
        raise OpenDataError("Nothing chosen.")
    if not work_list_name.strip() and not work_list_slug:
        raise OpenDataError("The work list needs a name.")
    on_list = _existing_list(registry, work_list_slug)
    joined_list = 0

    # 1. describe each, collapse equal identifiers to one dataset listing every portal
    datasets: dict[str, dict] = {}
    errors: list[dict] = []
    # One adapter per portal for the whole import, as `scout_dataset`'s callers do: a one-document feed (a Project Open
    # Data `data.json`; healthdata.gov's is 31 MB) is then read once, not once per chosen row. Reading it per row
    # tripled the time spent on the slowest source and gave a busy portal three chances to time out (2026-11-09).
    adapters_by_portal: dict[str, Adapter] = {}
    for c in dict.fromkeys((c.portal_slug, c.dataset_id) for c in chosen):
        portal_slug, dataset_id = c
        portal = store.get_portal(portal_slug)
        if not portal:
            errors.append({"portal": portal_slug, "dataset_id": dataset_id, "outcome": "refused",
                           "words": f"no portal '{portal_slug}'"})
            continue
        try:
            if portal_slug not in adapters_by_portal:
                adapters_by_portal[portal_slug] = portal_adapter(portal, transport)
            row = adapters_by_portal[portal_slug].describe(dataset_id)
        except Exception as exc:                       # the source did not answer: not imported, said so
            errors.append({"portal": portal_slug, "dataset_id": dataset_id, "outcome": "refused",
                           "words": f"could not read from {portal['display_name']}: {exc}"[:REFUSAL_WORDS_MAX]})
            continue
        retrieved = now()
        if row["identifier_kind"] == "portal_id":
            row["identifier"] = f"{portal_slug}:{row['dataset_id']}"
        entry = datasets.setdefault(row["identifier"], {"row": row, "portals": [], "retrieved_at": retrieved})
        if portal_slug not in entry["portals"]:
            entry["portals"].append(portal_slug)

    # 2. the read-first match, then DataCite for DOI rows
    from resource_explorer.open_data.datacite import DataCiteResolver

    resolver = DataCiteResolver(transport=transport).resolve
    outcomes, to_import = list(errors), []
    members_added = 0
    for identifier, entry in datasets.items():
        row = entry["row"]
        doi = row["doi"] if row["doi"] != NOT_REPORTED else None
        m = match_mod.match_identifier(store, identifier, egeria_lookup=egeria_lookup, row=row, doi=doi, resolver=resolver)
        base = {"identifier": identifier, "title": row["title"], "portals": entry["portals"],
                "check": m.as_dict(), "doi": row["doi"], "datacite": m.datacite_status or "no DOI reported"}
        if m.status == match_mod.ALREADY:
            row_out = {**base, "outcome": "already_in_catalog", "words": m.as_dict()["words"]}
            if on_list is not None:
                known = store.dataset_by_identifier(identifier)
                if known:
                    row_out["slug"] = known["slug"]
                    row_out["work_list_words"] = _join_list(registry, work_list_slug, on_list, known["slug"])
                    joined_list += int(row_out["work_list_words"].startswith("added"))
                else:
                    row_out["work_list_words"] = "not added to this work list: Egeria holds it and RE has no record of it to add"
            if investigation:                                    # TR-54 N1: never a silent drop
                held = store.dataset_by_identifier(identifier)
                if held:                                         # RE has a slug for it: it joins like an imported one
                    row_out["slug"] = held["slug"]
                    joined = _add_investigation_member(registry, investigation, held["slug"],
                                                       "already in RE's catalog; chosen again for this investigation")
                    members_added += int(joined)
                    row_out["investigation"] = (f"added to {investigation}" if joined
                                                else f"not added to {investigation}: there is no such investigation")
                else:                                            # only Egeria holds it: nothing of RE's to add
                    row_out["investigation"] = (f"not added to {investigation}: Egeria holds it and RE has no record "
                                                "of it to add")
            outcomes.append(row_out)
            continue
        to_import.append((identifier, entry, m, base))

    # 3. the work list and the registrations
    wl_slug = work_list_slug
    if to_import:
        wls = WorkLists(registry)
        if not wl_slug:
            wl_slug = wls.create(work_list_name.strip(), [], entity_type="open_data",
                                 investigation=investigation, created_by=imported_by)["slug"]
        for identifier, entry, m, base in to_import:
            row = entry["row"]
            slug = unique_slug(lambda s: store.get_dataset(s) is not None,
                               f"doi {identifier}" if row["identifier_kind"] == "doi" else identifier)
            store.add_dataset(slug=slug, row=row, portals=entry["portals"], retrieved_at=entry["retrieved_at"],
                              imported_by=imported_by, work_list_slug=wl_slug, datacite=m.datacite)
            rationale = f"imported from {', '.join(entry['portals'])}"
            wls.set_member(wl_slug, slug, entity_type="open_data", rationale=rationale)
            joined = _add_investigation_member(registry, investigation, slug, rationale)
            members_added += int(joined)
            outcomes.append({**base, "outcome": "imported", "slug": slug,
                             **({"investigation": f"added to {investigation}"} if joined else {}),
                             "words": "imported" + (" · could not check Egeria" if m.status == match_mod.COULD_NOT_CHECK else "")})
    used = bool(to_import) or any("work_list_words" in o for o in outcomes)
    return {"work_list": wl_slug if used else "", "cap": cap, "added_to_list": joined_list,
            "imported": sum(1 for o in outcomes if o["outcome"] == "imported"),
            "already_in_catalog": sum(1 for o in outcomes if o["outcome"] == "already_in_catalog"),
            "refused": sum(1 for o in outcomes if o["outcome"] == "refused"), "rows": outcomes,
            **_investigation_outcome(registry, investigation, members_added)}


# ── import from a registered repository ─────────────────────────────────────

REPOSITORY_PORTAL = "repository"


def _declared_size(cc: dict, descriptor: dict, inventory: dict[str, int]):
    """Bytes of the declared data files: the descriptor's own figures when it states one for every local file, else the
    tree's sizes when every local file is present, else `NOT_REPORTED` (a partial sum is not a size)."""
    from resource_explorer.surveyors.sub_surveyors.dataset_descriptor import is_remote

    local = [f for f in descriptor.get("data_files") or [] if not is_remote(f["path"])]
    if not local or cc["remote"]:
        return NOT_REPORTED
    if all(isinstance(f.get("bytes"), int) for f in local):
        return sum(f["bytes"] for f in local)
    base = descriptor["path"].rsplit("/", 1)[0] + "/" if "/" in descriptor["path"] else ""
    sizes = [inventory.get(base + f["path"].lstrip("./"), inventory.get(f["path"])) for f in local]
    return sum(sizes) if all(isinstance(n, int) for n in sizes) else NOT_REPORTED


def repository_descriptors(registry, repo_slug: str) -> list[dict]:
    """The dataset descriptors stored for a repository (from its last ingestion), as rows; [] = none stored."""
    from resource_explorer.surveyors.sub_surveyors.dataset_descriptor import FINDINGS_KIND, descriptors_from

    return descriptors_from(registry.query_findings(repo_slug, FINDINGS_KIND))


def _repo_owner_repo(project) -> str:
    url = (getattr(project, "github_url", "") or "").rstrip("/").removesuffix(".git")
    return url.split("github.com/")[-1] if "github.com/" in url else (project.slug if project else "")


def repository_import_state(store: OpenDataStore, repo_slug: str) -> dict:
    """What an import from this repository would do, before the press: the identity it would register, the price in
    words, the descriptors found, and the refusal sentence when no descriptor carries an identifier."""
    from resource_explorer.surveyors.sub_surveyors import dataset_descriptor as dd

    registry = store.registry
    project = registry.get(repo_slug)
    if project is None:
        raise NotFound(f"No repository '{repo_slug}' is registered.")
    descriptors, read_at = dd.stored_descriptors(registry, repo_slug)
    ident = dd.chosen_identity(descriptors, _repo_owner_repo(project))
    held = store.dataset_by_identifier(ident["identifier"]) if ident else None
    return {
        "repo_slug": repo_slug, "descriptors": [{k: d[k] for k in ("kind", "path", "identifier", "identifier_kind", "doi")}
                                                for d in descriptors],
        "identifier": ident["identifier"] if ident else None, "identifier_kind": ident["identifier_kind"] if ident else None,
        "from": ident["from"] if ident else None,
        "price": dd.IMPORT_PRICE_WORDS, "help": dd.IMPORT_HOVER_HELP,
        "can_import": bool(ident) and held is None,
        "already_imported": held["slug"] if held else "",
        "descriptors_read_at": read_at,
        "words": (dd.NOT_READ_YET_SENTENCE if not ident and not read_at
                  else dd.NO_IDENTIFIER_SENTENCE if not ident
                  else f"already imported as {held['slug']}" if held else ""),
    }


def import_from_repository(store: OpenDataStore, *, repo_slug: str, descriptor_path: str = "", transport,
                           imported_by: str = "", work_list_name: str = "", work_list_slug: str = "",
                           investigation: str = "") -> dict:
    """Register ONE `open_data` row from a registered repository's stored dataset descriptor.

    identifier = the DOI when any descriptor holds one, else the datapackage/Croissant name qualified by the repository
    ("<owner>/<repo>:<name>"); refused, with one sentence, when none carries an identifier. portal_slug is the reserved
    pseudo-portal; record_json is the descriptor verbatim plus the DataCite record; formats and size come from the
    declared data files, cross-checked against the tier-1 inventory. The cost is the descriptor already on disk and
    one DataCite call when there is a DOI: no Egeria call (this does not read the catalog first) and no write to Egeria.
    A DataCite that does not answer does not stop the import: the row says it could not be checked."""
    from resource_explorer.open_data.datacite import DataCiteResolver
    from resource_explorer.surveyors.sub_surveyors import dataset_descriptor as dd
    from resource_explorer.work_lists import WorkLists

    registry = store.registry
    project = registry.get(repo_slug)
    if project is None:
        raise NotFound(f"No repository '{repo_slug}' is registered.")
    on_list = _existing_list(registry, work_list_slug)
    descriptors = repository_descriptors(registry, repo_slug)
    if not descriptors:
        raise OpenDataError(dd.NO_IDENTIFIER_SENTENCE)
    if descriptor_path:
        chosen = next((d for d in descriptors if d["path"] == descriptor_path), None)
        if chosen is None:
            raise NotFound(f"Repository '{repo_slug}' has no stored descriptor at '{descriptor_path}'.")
    else:
        chosen = None
    owner_repo = _repo_owner_repo(project)
    # a DOI held by any descriptor names the dataset (the chosen descriptor's first); else a name, the chosen one's first
    ordered = ([chosen] + [d for d in descriptors if d is not chosen]) if chosen else descriptors
    ident = dd.chosen_identity(ordered, owner_repo)
    if ident is None:
        raise OpenDataError(dd.NO_IDENTIFIER_SENTENCE)
    descriptor = chosen or ident["descriptor"]
    identifier = ident["identifier"]
    held = store.dataset_by_identifier(identifier)
    if held:
        said = _join_list(registry, work_list_slug, on_list, held["slug"]) if on_list is not None else ""
        return {"outcome": "already_imported", "identifier": identifier, "slug": held["slug"], "work_list": work_list_slug,
                "words": f"already imported as {held['slug']}" + (f" · {said}" if said else "")}

    datacite, dc_status, dc_detail = None, "no DOI", ""
    doi = ident["identifier"] if ident["identifier_kind"] == dd.ID_DOI else NOT_REPORTED
    if doi != NOT_REPORTED:
        try:
            datacite, dc_status = DataCiteResolver(transport=transport).resolve(doi), "resolved"
        except Exception as exc:
            dc_status, dc_detail = "could not check", f"{type(exc).__name__}: {exc}"[:200]
            log.info("open data: DataCite could not resolve %s: %s", doi, exc)

    inventory = {r["file_path"]: r["file_size_bytes"] for r in registry.get_file_inventory_with_sizes(repo_slug)}
    cc = dd.cross_check(descriptor, list(inventory))
    formats = sorted({f["format"] for f in descriptor.get("data_files") or [] if f["format"] != NOT_REPORTED})
    row = {
        "identifier": identifier, "identifier_kind": ident["identifier_kind"],
        "title": descriptor["title"] if descriptor["title"] != NOT_REPORTED else project.display_name or NOT_REPORTED,
        "publisher": descriptor["publisher"], "licence_id": descriptor["licence_id"], "licence": descriptor["licence"],
        "modified": NOT_REPORTED, "formats": formats or NOT_REPORTED, "size": _declared_size(cc, descriptor, inventory),
        "record": {"descriptor": descriptor, "datacite": datacite, "cross_check": cc, "repo_slug": repo_slug,
                   "identity_from": ident["from"]},
    }

    wls = WorkLists(registry)
    wl_slug = work_list_slug
    if not wl_slug:
        wl_slug = wls.create(work_list_name.strip() or f"Datasets from {project.display_name or repo_slug}", [],
                             entity_type="open_data", investigation=investigation, created_by=imported_by)["slug"]
    slug = unique_slug(lambda x: store.get_dataset(x) is not None,
                       f"doi {identifier}" if ident["identifier_kind"] == dd.ID_DOI else identifier)
    store.add_dataset(slug=slug, row=row, portals=[REPOSITORY_PORTAL], retrieved_at=now(), imported_by=imported_by,
                      work_list_slug=wl_slug, datacite=datacite, repo_slug=repo_slug)
    rationale = f"imported from repository {repo_slug}"
    wls.set_member(wl_slug, slug, entity_type="open_data", rationale=rationale)
    added = int(_add_investigation_member(registry, investigation, slug, rationale))
    return {**_investigation_outcome(registry, investigation, added), "outcome": "imported", "identifier": identifier, "identifier_kind": ident["identifier_kind"], "slug": slug,
            "work_list": wl_slug, "datacite": dc_status, "datacite_detail": dc_detail, "check": cc["words"],
            "words": "imported" + (f" · {cc['words']}" if cc["words"] != NOT_REPORTED else "")
                     + (" · DataCite could not be checked" if dc_status == "could not check" else "")}


# ── directory ────────────────────────────────────────────────────────────────

def _directory_row_state(store: OpenDataStore, row: dict) -> dict:
    api_kind = row["api_kind"]
    held = store.portal_by_url(row["url"]) if row["url"] != NOT_REPORTED else None
    cls = adapter_for_api_kind(api_kind, "portal") if api_kind != NOT_REPORTED else None
    if held:
        status = f"already registered · {held['display_name']}"
    elif cls:
        status = f"adapter: {cls.manifest.name}"
    else:
        stated = "(api kind not reported)" if api_kind == NOT_REPORTED else api_kind
        status = f"no adapter for {stated} yet · registered for later"
    return {**row, "already_registered": bool(held), "adapter": cls.manifest.name if cls else "", "status": status}


def directory_price(store: OpenDataStore, directory_slug: str, pages: int) -> dict:
    """The price line of a directory run, from the adapter's manifest (the same `price` the run uses)."""
    d = store.get_directory(directory_slug)
    if not d:
        raise NotFound(f"No directory '{directory_slug}'.")
    cls = adapter_for_api_kind(d["api_kind"], "directory")
    if cls is None:
        raise OpenDataError(f"No directory adapter for {d['api_kind']} yet.")
    if not 1 <= pages <= MAX_SEARCH_PAGES:
        raise OpenDataError(f"A directory run is 1 to {MAX_SEARCH_PAGES} pages.")
    priced = price(cls.manifest, pages)
    return {"pages": pages, "calls": priced.calls, "line": priced.line}


def run_directory(store: OpenDataStore, directory_slug: str, *, pages: int = 1, terms: str = "", transport) -> dict:
    d = store.get_directory(directory_slug)
    if not d:
        raise NotFound(f"No directory '{directory_slug}'.")
    cls = adapter_for_api_kind(d["api_kind"], "directory")
    if cls is None:
        raise OpenDataError(f"No directory adapter for {d['api_kind']} yet.")
    if not 1 <= pages <= MAX_SEARCH_PAGES:
        raise OpenDataError(f"A directory run is 1 to {MAX_SEARCH_PAGES} pages.")
    priced = price(cls.manifest, pages)
    adapter = directory_adapter(d, transport)
    rows, total = [], NOT_REPORTED
    for page in range(1, pages + 1):
        got = adapter.list_portals(page)
        total = got["total"]
        rows.extend(got["rows"])
        if not got["rows"] or (isinstance(total, int) and page * got["page_size"] >= total):
            break
    needle = terms.strip().lower()
    if needle:
        rows = [r for r in rows if needle in " ".join(str(r[k]) for k in ("name", "country", "url", "api_kind")).lower()]
    store.touch_directory_run(d["slug"])
    return {"directory": d["slug"], "price": {"pages": pages, "calls": priced.calls, "line": priced.line},
            "total": total, "rows": [_directory_row_state(store, r) for r in rows], "retrieved_at": now()}


def import_portals(store: OpenDataStore, directory_slug: str, urls: list[str], *, transport,
                   registered_by: str = "", registry=None) -> dict:
    """Register chosen directory rows as portals (origin `directory:<slug>`). Re-reads the directory (one call)
    and takes the entries whose URL was chosen; an unknown api_kind is still registered, "for later"."""
    d = store.get_directory(directory_slug)
    if not d:
        raise NotFound(f"No directory '{directory_slug}'.")
    cap = import_cap(registry or store.registry)
    if len(urls) > cap:
        raise OpenDataError(f"{len(urls)} rows chosen; one import takes at most {cap} (Admin can change the cap).")
    adapter = directory_adapter(d, transport)
    wanted = {normalise_url(u) for u in urls}
    found, page = {}, 1
    while True:
        got = adapter.list_portals(page)
        for r in got["rows"]:
            if r["url"] != NOT_REPORTED and normalise_url(r["url"]) in wanted:
                found[normalise_url(r["url"])] = r
        if not got["rows"] or page * got["page_size"] >= got["total"]:
            break
        page += 1
    out = []
    for key in wanted:
        row = found.get(key)
        if not row:
            out.append({"url": key, "outcome": "refused", "words": "not in the directory's listing"})
            continue
        state = _directory_row_state(store, row)
        if state["already_registered"]:
            out.append({"url": row["url"], "name": row["name"], "outcome": "already_registered", "words": state["status"]})
            continue
        cls = adapter_for_api_kind(row["api_kind"], "portal") if row["api_kind"] != NOT_REPORTED else None
        name = row["name"] if row["name"] != NOT_REPORTED else row["url"]
        p = _insert_portal(store, cls, display_name=name,
                           api_kind=cls.manifest.api_kind if cls else row["api_kind"],
                           base_url=_check_url(row["url"]), origin=f"directory:{d['slug']}",
                           registered_by=registered_by)
        out.append({"url": row["url"], "name": name, "outcome": "registered", "slug": p["slug"],
                    "words": state["status"]})
    return {"directory": d["slug"], "rows": out,
            "registered": sum(1 for o in out if o["outcome"] == "registered")}


# ── the lens → terms ─────────────────────────────────────────────────────────

def terms_from_lens(lens: dict | None, fallback: str = "") -> dict:
    """Search terms and the modified-after filter from a data request's lens {subjects, period, places}. All
    editable; a lens that gives nothing falls back to `fallback` (the investigation's name) and says so."""
    lens = lens or {}
    words = [*(lens.get("subjects") or []), *(lens.get("places") or [])]
    terms = " ".join(w.strip() for w in words if isinstance(w, str) and w.strip())
    source = "lens"
    if not terms:
        terms, source = fallback.strip(), ("investigation name" if fallback.strip() else "")
    filters = {}
    period = str(lens.get("period") or "")
    if len(period) >= 4 and period[:4].isdigit():
        filters["modified_after"] = f"{period[:4]}-01-01"
    return {"terms": terms, "filters": filters, "source": source}


def default_work_list_name(investigation_request: str, terms: str) -> str:
    return (investigation_request or terms or "open data").strip()[:80]


# ── ExternalDataScout (OD2): re-read every dataset of a work list, one call each ──────────────────────────────

def scout_price(n: int) -> dict:
    """The scout's price line, before the press: N datasets, one `describe` call each."""
    return {"datasets": n, "calls": n, "line": f"{n} dataset{'s' if n != 1 else ''} × 1 call = {n} call{'s' if n != 1 else ''}"}


def scout_dataset(store: OpenDataStore, d: dict, *, transport, adapters_by_portal: dict | None = None) -> dict:
    """Re-read ONE dataset from its portal (one call) and refresh its stored columns (licence and flags, publisher, modified, formats,
    size, the publisher's record with its stated coverage). A portal that did not answer is `could_not_scout` with the reason, and the
    dataset keeps what it had: a failed read never blanks a column."""
    adapters_by_portal = {} if adapters_by_portal is None else adapters_by_portal     # one adapter per portal: a one-document feed is read once
    dataset_id = (d["record"] or {}).get("name") or (d["record"] or {}).get("id") or d["identifier"].split(":", 1)[-1]
    outcome = {"slug": d["slug"], "title": d["title"], "outcome": "could_not_scout", "words": ""}
    for portal_slug in d["portals"]:
        portal = store.get_portal(portal_slug)
        if not portal:
            outcome["words"] = f"portal '{portal_slug}' is no longer registered"
            continue
        try:
            if portal_slug not in adapters_by_portal:
                adapters_by_portal[portal_slug] = portal_adapter(portal, transport)
            row = adapters_by_portal[portal_slug].describe(dataset_id)
        except Exception as exc:
            outcome["words"] = f"could not read from {portal['display_name']}: {exc}"[:REFUSAL_WORDS_MAX]
            continue
        changed = row["modified"] != d["modified"]
        store.update_scouted(d["slug"], row, now())
        outcome.update(outcome="scouted", words="scouted" + (" · changed on their side since the last look" if changed else " · no change on their side"),
                       changed=changed)
        break
    return outcome


def _states_nothing(request: dict | None) -> bool:
    return not any(v for k, v in (request or {}).items() if k != "licence") and not (request or {}).get("licence")


def fit_work_list(store: OpenDataStore, work_list_slug: str, request: dict | None, investigation: str = "") -> dict:
    """The fit row and winnow over the STORED columns (no network), with the Q-0011 overlap on each row. A request
    that states nothing, sent with an investigation, is that investigation's stored data request (when it has one)."""
    from resource_explorer.open_data import fit

    source = "the request as sent"
    if investigation and _states_nothing(request):
        stored = store.get_data_request(investigation)
        request, source = (stored, f"the data request on {investigation}") if stored else (request, "no data request stated")

    datasets = store.datasets_in_work_list(work_list_slug)
    if not datasets:
        raise NotFound(f"No open data in work list '{work_list_slug}'.")
    held = store.list_datasets()
    result = fit.winnow(datasets, fit.DataRequest.from_dict(request))
    by_slug = {d["slug"]: d for d in datasets}
    for r in result["rows"]:
        r["overlap"] = fit.overlap(by_slug[r["slug"]], held)
        r["retrieved_at"] = by_slug[r["slug"]]["retrieved_at"]
    return {"work_list": work_list_slug, "request_source": source, **result}
