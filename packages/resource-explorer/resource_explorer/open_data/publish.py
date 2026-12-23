"""Publishing one open dataset to Egeria (OD4), per the brainstorm §6, with a read-back by GUID.

What is written, in this order, each step recorded in the proof (a step that fails is a row that says why; the
publish is resumable because the asset is read first by its qualifiedName):
  1. the asset: a `DataSet` named `OpenData::<identifier>`, the publisher's identifier as the external identifier,
     the portals it was found on, the licence id (SPDX where the portal gives one) and the terms URL as properties;
  2. the DigitalResourceOrigin classification, naming the publisher (the portal is in the properties);
  3. the DataScope classification: the coverage times and latitude and longitude limits RE MEASURED from the data (the
     newest stored "What does this dataset really cover?" result), marked measured with its date, with what the portal
     states beside it in the additional properties; with no measurement, only what the portal states; with neither,
     "coverage not reported by this source" is recorded, never a made-up scope. A DataScope already on the asset is
     updated, not added again;
  4. the licence: linked to Egeria's licence type for that id when Egeria holds one, else kept as the property and
     said so (no licence type is created here: `licence_types` asks the person first);
  5. the read-back by GUID: the type, the qualifiedName, the classifications and the licence property come back.

Everything the publisher stated is marked `stated by the publisher`; what RE measured is marked `measured by Resource
Explorer` with the day it was measured. Nothing else of the profile is published here. The Egeria calls go through a port: tests use a fake; `PyegeriaPort` is the real one and has NOT been run
against a live Egeria by the build. The first live publish is the check, on the project owner's word.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Protocol

from resource_explorer.open_data import fit, licence_types
from resource_explorer.open_data.absence import NOT_REPORTED, NOT_REPORTED_WORDS
from resource_explorer.open_data.store import OpenDataStore, now

STEP_KEY = "external_data_publish"
ENTITY_TYPE = "open_data"
QN_PREFIX = "OpenData::"
ASSET_TYPE = "DataSet"
STATED = "stated by the publisher"
MEASURED = "measured by Resource Explorer from the data"
SCOPE_ANALYSIS = "od_scope"

_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}([T ][\d:.]+Z?)?$")


class PublishRefused(RuntimeError):
    """Nothing was written."""


class EgeriaPort(Protocol):
    def find_guid(self, qualified_name: str, type_name: str) -> str: ...
    def create_asset(self, body: dict) -> str: ...
    def add_origin(self, guid: str, body: dict) -> None: ...
    def add_scope(self, guid: str, body: dict) -> None: ...
    def update_scope(self, guid: str, body: dict) -> None: ...
    def link_license(self, license_type_guid: str, guid: str, body: dict) -> str: ...
    def license_types(self) -> list[dict]: ...
    def create_license_type(self, body: dict) -> str: ...
    def read_back(self, guid: str) -> dict: ...


def qualified_name(ds: dict) -> str:
    return f"{QN_PREFIX}{ds['identifier']}"


def _text(v) -> str:
    return "" if v in (None, NOT_REPORTED) else str(v)


def _licence_terms_url(ds: dict) -> str:
    return licence_types.stated_address(ds)


def asset_body(ds: dict) -> dict:
    cov = fit.coverage_of(ds.get("record") or {})
    stated = {
        "externalIdentifier": ds["identifier"], "externalIdentifierKind": ds.get("identifier_kind", ""),
        "sourcePortals": ", ".join(ds.get("portals") or []), "publisher": _text(ds.get("publisher")),
        "licenceId": _text(ds.get("licence_id")), "licenceTermsUrl": _licence_terms_url(ds),
        "modifiedOnPortal": _text(ds.get("modified")), "formats": ", ".join(ds.get("formats") or []) if isinstance(ds.get("formats"), list) else "",
        "retrievedAt": _text(ds.get("retrieved_at")), "coveragePeriod": _text(cov["period"]),
        "coveragePlace": _text(cov["places"]), "updateCadence": _text(cov["cadence"]), "coverageStatement": _text(fit.coverage_statement(ds.get("record") or {})),
        "statedBy": f"{STATED}: every property above except retrievedAt", "surveyor": "Resource Explorer",
    }
    return {
        "class": "NewElementRequestBody",
        "properties": {
            "class": "AssetProperties", "typeName": ASSET_TYPE, "qualifiedName": qualified_name(ds),
            "displayName": _text(ds.get("title")) or ds["identifier"],
            "description": (f"Open data from {', '.join(ds.get('portals') or []) or 'a portal'} · published by "
                            f"{_text(ds.get('publisher')) or NOT_REPORTED_WORDS} · registered in Resource Explorer"),
            "additionalProperties": {k: v for k, v in stated.items() if v != ""},
        },
    }


def origin_body(ds: dict) -> dict | None:
    publisher = _text(ds.get("publisher"))
    if not publisher:
        return None
    # Strict property validation (Egeria 6.4): DigitalResourceOriginProperties declares `organization` and
    # `organizationPropertyName`, not owner / ownerTypeName / ownerPropertyName. "name" keeps the earlier intent: the
    # publisher string names the organization by its name.
    return {"class": "NewClassificationRequestBody",
            "properties": {"class": "DigitalResourceOriginProperties", "organization": publisher,
                           "organizationPropertyName": "name"}}


def measured_scope(registry, slug: str) -> dict | None:
    """What the newest stored scope check (`od_scope`) found in the data: {"period": found or None, "at_least",
    "bounds": the latitude and longitude limits or None, "measured_at"}; None when it has not run, found neither, or
    could not be read (`_measured`, which says which)."""
    return _measured(registry, slug)[0]


def _measured(registry, slug: str) -> tuple[dict | None, str]:
    """(the measurement or None, "" or why the stored result could not be read)."""
    try:
        _, rows = registry.query_step_annotations(ENTITY_TYPE, slug, SCOPE_ANALYSIS)
    except Exception as exc:  # noqa: BLE001 -- said in the publish step, never read as "not measured"
        return None, f"the stored scope result could not be read: {exc}"[:200]
    if not rows:
        return None, ""
    measures = ((rows[0].get("detail") or {}).get("additionalProperties") or {}).get("measures") or {}
    period = measures.get("period") or {}
    found = period.get("found") if isinstance(period.get("found"), dict) else None
    bounds = ((measures.get("place") or {}).get("found") or {}).get("bounds") or None
    if not found and not bounds:
        return None, ""
    return {"period": found, "at_least": bool(period.get("at_least")), "bounds": bounds,
            "measured_at": str(rows[0].get("measured_at") or "")[:10]}, ""


_BOUND_KEYS = (("min_latitude", "minLatitude"), ("max_latitude", "maxLatitude"),
               ("min_longitude", "minLongitude"), ("max_longitude", "maxLongitude"))


def scope_body(ds: dict, measured: dict | None = None) -> dict | None:
    """The DataScope. What RE measured, when there is a measurement, fills the typed fields (coverage times, latitude
    and longitude limits), marked measured with its date; what the portal states rides in the additional properties
    beside it, as the portal worded it. With no measurement, the stated period fills the times only when both its ends
    are ISO dates."""
    from resource_explorer.open_data.scope import _end_of, _start_of

    cov = fit.coverage_of(ds.get("record") or {})
    period, place = _text(cov["period"]), _text(cov["places"])
    if not period and not place and not measured:
        return None
    extra: dict = {}
    props: dict = {"class": "DataScopeProperties", "additionalProperties": extra}
    if period or place:
        extra["statedBy"] = STATED + ": " + " and ".join(k for k, v in (("period", period), ("place", place)) if v)
    if place:
        extra["place"] = place
    if period:
        extra["period"] = period
        parts = re.split(r"\s+to\s+", period)
        if not (measured or {}).get("period") and len(parts) == 2 and all(_ISO.match(p.strip()) for p in parts):
            props["dataCoverageStartTime"], props["dataCoverageEndTime"] = (_iso(parts[0]), _iso(parts[1]))
    if measured:
        found, bounds, typed = measured.get("period"), measured.get("bounds") or {}, []
        if found:
            props["dataCoverageStartTime"] = _start_of(str(found["earliest"])) + "T00:00:00Z"
            props["dataCoverageEndTime"] = _end_of(str(found["latest"])) + "T23:59:59Z"
            extra["measuredPeriod"] = (("at least " if measured.get("at_least") else "") + f"{found['earliest']} to "
                                       f"{found['latest']}" + (f" by {found['grain']}" if found.get("grain") else "")
                                       + f" (column {found['column']})")
            if measured.get("at_least"):
                extra["measuredReadInPart"] = "part of the data was read: it covers at least this period"
            typed.append("the coverage times")
        for ours, theirs in _BOUND_KEYS:
            if bounds.get(ours) is not None:
                props[theirs] = bounds[ours]
        if bounds:
            typed.append("the latitude and longitude limits")
        extra["measuredBy"] = f"{MEASURED}, {measured.get('measured_at') or 'date not recorded'}: {' and '.join(typed)}"
    return {"class": "NewClassificationRequestBody", "properties": props}


def _iso(text: str) -> str:
    t = text.strip()
    return t if "T" in t else f"{t}T00:00:00Z"


def licence_body(ds: dict) -> dict | None:
    lid = _text(ds.get("licence_id"))
    if not lid:
        return None
    return {"class": "NewRelationshipRequestBody",
            "properties": {"class": "LicenseProperties", "licenseId": lid, "conditions": _licence_terms_url(ds),
                           "licensedBy": _text(ds.get("publisher")), "notes": f"{STATED}; portal {', '.join(ds.get('portals') or [])}"}}


def refuse_private(registry, ds: dict) -> None:
    """Raise `PublishRefused` before any write to Egeria when the dataset is in a private investigation."""
    from resource_explorer.private_publish import PrivateKindNotSupported, refuse_unsupported_private

    try:
        refuse_unsupported_private(registry, ENTITY_TYPE, ds["slug"], name=_text(ds.get("title")))
    except PrivateKindNotSupported as exc:
        raise PublishRefused(str(exc)) from exc


def publish_dataset(store: OpenDataStore, ds: dict, port: EgeriaPort, *, registry=None) -> dict:
    """Publish one dataset. Raises `PublishRefused` before any write (a private investigation). Otherwise returns the
    proof: every step with its outcome, the GUID, and the read-back. `complete` only when the read-back matched."""
    registry = registry or store.registry
    refuse_private(registry, ds)
    qn = qualified_name(ds)
    steps: list[dict] = []

    def step(name: str, outcome: str, words: str) -> None:
        steps.append({"step": name, "outcome": outcome, "words": words})

    guid = port.find_guid(qn, ASSET_TYPE)
    reused = bool(guid)
    if not guid:
        guid = port.create_asset(asset_body(ds))
    step("asset", "reused" if reused else "created", f"{ASSET_TYPE} {qn}")
    measured, unread = _measured(registry, ds["slug"])
    had_scope = port.read_back(guid).get("has_data_scope") if reused else False
    scope_words = (f"DataScope carries the coverage measured from the data ({measured.get('measured_at') or 'undated'}),"
                   " with what the portal states beside it" if measured
                   else f"DataScope carries the coverage as the portal stated it · {unread or 'not yet measured from the data'}")
    for name, builder, call in (("origin", origin_body, port.add_origin),
                                ("scope", lambda d: scope_body(d, measured), port.update_scope if had_scope else port.add_scope)):
        if name == "scope" and had_scope is None:
            step(name, "failed", "could not tell whether the asset already carries a DataScope · nothing written")
            continue
        if name == "scope" and had_scope and not measured:
            # Only a measurement replaces a DataScope already there: the stated scope never overwrites a measured one.
            step(name, "not_written", "a DataScope is already on the asset and " + (unread or "no measurement is stored here")
                 + " · left as it is")
            continue
        body = builder(ds)
        if body is None:
            step(name, "not_written", "the publisher's name is not reported by this source" if name == "origin"
                 else "coverage is not reported by this source and not measured from the data · no scope written")
            continue
        if name == "scope" and had_scope:
            body = {"class": "UpdateClassificationRequestBody", "mergeUpdate": False, "properties": body["properties"]}
        try:
            call(guid, body)
            step(name, "updated" if name == "scope" and had_scope else "written",
                 {"origin": "DigitalResourceOrigin names the publisher", "scope": scope_words}[name])
        except Exception as exc:                 # said, and the publish is resumable
            step(name, "failed", f"{exc}"[:240])
    lic = licence_body(ds)
    if lic is None:
        step("licence", "not_written", f"license {NOT_REPORTED_WORDS} · nothing linked")
    else:
        lt = licence_types.find(port, ds)
        if not lt:
            step("licence", "kept_as_property", f"Egeria holds no license type for {ds['licence_id']} · the license is a "
                 "property of the asset, not a link")
        else:
            try:
                port.link_license(lt, guid, lic)
                step("licence", "linked", f"linked to the license type for {ds['licence_id']}")
            except Exception as exc:
                step("licence", "failed", f"{exc}"[:240])
    back = port.read_back(guid)
    matched = bool(back.get("matched"))
    proof = {"slug": ds["slug"], "identifier": ds["identifier"], "qualified_name": qn, "guid": guid, "reused": reused,
             "steps": steps, "read_back": back, "complete": matched and all(s["outcome"] != "failed" for s in steps),
             "at": datetime.utcnow().isoformat(timespec="seconds") + "Z"}
    registry.record_step_run(ds["slug"], STEP_KEY, proof["at"], entity_type=ENTITY_TYPE, source="egeria-published",
                             executor="local", metrics=proof)
    return proof


def publish_price(n: int) -> dict:
    return {"datasets": n, "line": (f"{n} dataset{'s' if n != 1 else ''} → {n} asset{'s' if n != 1 else ''} in Egeria "
                                    "(one DataSet each, with its origin, coverage and license); written as you, "
                                    "read back by GUID")}


def latest_proof(registry, slug: str) -> dict | None:
    rows = registry.query_step_runs(slug=slug, step_key=STEP_KEY, entity_type=ENTITY_TYPE, limit=1)
    return (rows[0].get("metrics") or None) if rows else None


# ── the real port ───────────────────────────────────────────────────────────────────────────────────────────────

class PyegeriaPort:
    """The Egeria calls over pyegeria, as the signed-in person (a Caller). NOT run against a live Egeria by the build."""

    def __init__(self, identity=None, *, platform_url: str | None = None, view_server: str | None = None):
        from pyegeria import AssetMaker, ClassificationExplorer, GovernanceOfficer, MetadataExpert

        from resource_explorer.config import egeria_platform_url, egeria_view_server
        from resource_explorer.egeria_clients import current_principal, egeria_client

        clients = egeria_client(identity or current_principal(), purpose="open data publish",
                                view_server=view_server or egeria_view_server(),
                                platform_url=platform_url or egeria_platform_url())
        self._expert = clients.of(MetadataExpert)
        self._assets = clients.of(AssetMaker)
        self._classify = clients.of(ClassificationExplorer)
        self._officer = clients.of(GovernanceOfficer)

    def find_guid(self, qualified_name: str, type_name: str) -> str:
        from resource_explorer.egeria_absence import lookup_could_not_be_made, lookup_exception_is_absent
        from resource_explorer.egeria_lookup import guid_by_qualified_name

        try:
            return guid_by_qualified_name(self._expert, qualified_name, type_name=type_name) or ""
        except Exception as exc:
            if lookup_exception_is_absent(exc):
                return ""
            raise PublishRefused(lookup_could_not_be_made(qualified_name, exc)) from exc

    def create_asset(self, body: dict) -> str:
        return self._assets.create_asset(body=body)

    def add_origin(self, guid: str, body: dict) -> None:
        self._classify.add_digital_resource_origin(guid, body)

    def add_scope(self, guid: str, body: dict) -> None:
        self._classify.add_data_scope(guid, body)

    def update_scope(self, guid: str, body: dict) -> None:
        self._classify.update_data_scope(guid, body)

    def link_license(self, license_type_guid: str, guid: str, body: dict) -> str:
        """Once: Egeria takes a second License link between the same two elements, so what is there is read first."""
        from resource_explorer.egeria_link_once import link_once

        made = link_once(self._expert, relationship_type="License", read_guid=guid, read_end=1, far_guid=license_type_guid,
                         what=f"from {guid} to license type {license_type_guid}",
                         create=lambda: self._classify.add_license_to_element(license_type_guid, guid, body))
        if not made.linked:
            raise RuntimeError(made.error or made.outcome)
        return made.relationship_guid

    def license_types(self) -> list[dict]:
        """Every license type this person can see. An answer that is not a list raises: it is not "there are none"."""
        from resource_explorer.egeria_absence import ABSENT, is_absent

        out: list[dict] = []
        size = 500
        for start in range(0, 20 * size, size):
            try:
                got = self._officer.find_governance_definitions(
                    search_string="*", metadata_element_type="LicenseType", output_format="JSON", start_from=start,
                    page_size=size, graph_query_depth=0)
            except Exception as exc:
                if is_absent(exc) == ABSENT:
                    return out
                raise
            if isinstance(got, str) and is_absent(got) == ABSENT:
                return out
            if not isinstance(got, list):
                raise RuntimeError(f"unexpected answer listing license types: {got!r:.120}")
            for el in got:
                props, guid = el.get("properties") or {}, (el.get("elementHeader") or {}).get("guid")
                if guid:
                    out.append({"guid": guid, "qualified_name": props.get("qualifiedName") or "",
                                "display_name": props.get("displayName") or "", "url": props.get("url") or ""})
            if len(got) < size:
                return out
        raise RuntimeError("too many license types to read")

    def create_license_type(self, body: dict) -> str:
        guid = self._officer.create_governance_definition(body)
        if not guid or not isinstance(guid, str):
            raise RuntimeError(f"the create returned no GUID ({guid!r:.80})")
        return guid

    def read_back(self, guid: str) -> dict:
        """The asset read BY GUID: its header names that GUID, its type is a DataSet, and what it carries."""
        try:
            got = self._assets.get_asset_by_guid(guid, body={"class": "GetRequestBody", "graphQueryDepth": 0},
                                                 output_format="JSON")
        except Exception as exc:
            return {"matched": False, "why": f"the read-back could not be made: {exc}"[:240]}
        header = (got.get("elementHeader") or {}) if isinstance(got, dict) else {}
        props = (got.get("properties") or {}) if isinstance(got, dict) else {}
        type_name = (header.get("type") or {}).get("typeName") or ""
        classes = sorted((c.get("classificationName") or "") for c in (header.get("classifications") or []))
        from resource_explorer.catalogue_gateway import UnreadableClassification, classifications_named

        try:     # Egeria answers DigitalResourceOrigin in its own header field (elementHeader.digitalResourceOrigin)
            found = classifications_named({"elementHeader": header}, "DigitalResourceOrigin")
            props_of = (found[0].get("classificationProperties") or {}) if found else {}
            origin = str(props_of.get("organization") or props_of.get("owner") or "")
        except UnreadableClassification:
            origin = ""
        try:     # Egeria answers DataScope in its own header field (elementHeader.dataScope), not in the list
            has_scope: bool | None = bool(classifications_named({"elementHeader": header}, "DataScope"))
        except UnreadableClassification:
            has_scope = None
        extra = props.get("additionalProperties") or {}
        ok = header.get("guid") == guid and type_name == ASSET_TYPE
        return {"matched": ok, "why": "" if ok else f"Egeria answered with {header.get('guid') or 'no element'} / {type_name or 'no type'}",
                "type_name": type_name, "qualified_name": props.get("qualifiedName", ""),
                "classifications": classes, "licence_id": extra.get("licenceId", ""),
                "origin": origin,
                "has_data_scope": has_scope}
