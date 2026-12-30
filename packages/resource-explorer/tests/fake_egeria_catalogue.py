"""A stateful stand-in for Egeria, behind `CatalogueGateway`, for the slice B tests.

Built from what the scratch runs RECORDED (`evidence/SCRATCH-CATALOGUER-TEST-2-2026-10-05.md`),
not from what would be convenient:

* a schema-kind target makes the cataloguer create exactly that schema's tables and
  columns on its next refresh, and nothing under the database;
* the cataloguer hands names to JDBC as patterns, so a schema `a_b` also pulls in
  `aXb`'s tables and a table `x_y` also gets `xZy`'s columns;
* an archive RENAMES the element to `<qn>_archivedOn_<Java Date>` and keeps it as a Memento, exactly as
  Egeria 6.2 does (captured 2026-10-14, `tests/fixtures/egeria_6_2/*memento*`): a read by the ORIGINAL name
  answers "No elements found" even with `for_lineage`, the name is free, and a create under it makes a NEW
  element. The archived copy is found by its new name (`archived_siblings`), in the captured 6.2 shape. The
  old shape (an archived element still holding its name) is refused by `by_qn` (S19, owner ruling 2026-10-14);
* a soft delete of a parent that still has visible children is refused (the strict
  reading, so a parent-first delete order fails in the test, never silently passes);
* a removed target is still refreshed by the running connector until it is
  restarted (S17), and the connector never recreates an archived or deleted schema;
* creating a schema element whose qualified name already exists returns the same GUID.

* **Reads speak the LIVE wire shapes.** `read_element`, `elements_under` and `relationships`
  build the raw payloads Egeria really answers with (`live_catalogue_payloads.py`, recorded in
  the 2026-10-05 rehearsal) and parse them with the real gateway's own parsers, so a parser that
  reads the wrong shape fails every commit test instead of reading "nothing there" (D2).

Nothing here touches a network, a file or a registry.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import live_catalogue_payloads as _live  # noqa: E402
from live_catalogue_payloads import raw_element as _raw_element, raw_related as _raw_related  # noqa: E402

import copy  # noqa: E402
import json  # noqa: E402
from datetime import datetime, timezone  # noqa: E402

import resource_explorer.catalogue_gateway as _gw  # noqa: E402  (new parsers are looked up at call time)
from resource_explorer.catalogue_gateway import (  # noqa: E402
    ARCHIVE, CatalogTarget, ConnectorStatus, ElementRead, GatewayError, PublishedDatabase,
    Relationship, SurveyOutcome, like_matches, parse_element_answer, parse_elements_answer, parse_related_answer)

PROCESS_QN = "PostgreSQLSurvey::survey-postgres-database"
#: The captured 6.2 Memento element (a starts-with, forLineage find), the template every archived copy is drawn from.
_MEMENTO_FIXTURE = Path(__file__).parent / "fixtures" / "egeria_6_2" / "metadata_expert_find_with_string_for_lineage__memento.json"
#: Egeria's suffix is Java's `Date.toString()` in the platform's zone (GMT on the quickstart).
JAVA_DATE = "%a %b %d %H:%M:%S GMT %Y"


def captured_memento(guid: str, qn: str, type_name: str, archived: datetime | None = None) -> dict:
    """The captured 6.2 Memento answer with this element's GUID, archived name and type, and (given) the time it
    was archived in the Memento's `archiveDate` and the element's `versions.updateTime`, as Egeria stamps them."""
    el = copy.deepcopy(json.loads(_MEMENTO_FIXTURE.read_text())["answer"][0])
    el["elementGUID"] = guid
    el["type"]["typeName"] = type_name
    ep = el["elementProperties"]
    ep["propertiesAsStrings"]["qualifiedName"] = qn
    ep["propertyValueMap"]["qualifiedName"]["primitiveValue"] = qn
    if archived is not None:
        ms = int(archived.replace(tzinfo=timezone.utc).timestamp() * 1000)
        m = next(c for c in el["classifications"] if c["classificationName"] == "Memento")
        m["classificationProperties"]["propertiesAsStrings"]["archiveDate"] = str(ms)
        m["classificationProperties"]["propertyValueMap"]["archiveDate"]["primitiveValue"] = ms
        el["versions"]["updateTime"] = archived.strftime("%Y-%m-%dT%H:%M:%S.000+00:00")
    return el
#: The job component the OpenLineage cataloguer made for Egeria's own survey action (READBACK note, last section).
CONNECTOR_JOB_QN = "DeployedSoftwareComponent::GovernanceActions::PostgreSQLSurvey::survey-postgres-database"


class FakeEgeria:
    def __init__(self, source: dict[str, dict[str, list[str]]] | None = None):
        # schema -> table -> [columns]; what the real database holds
        self.source = source or {}
        self.elements: dict[str, dict] = {}
        self.targets: list[CatalogTarget] = []
        self.calls: list[tuple] = []
        self.rels: dict[str, list[Relationship]] = {}
        self.deleted_order: list[tuple[str, str, str]] = []   # (qn, type, form)
        self.surveys: list[tuple[str, dict]] = []
        self.refreshes = 0
        self.restarts = 0
        self.connector_time = "2026-10-05T09:05:00"
        self.connector_errors: list[str] = []
        self.lingering: set[str] = set()
        self.fail: dict[str, str] = {}
        self._last_find: list[dict] = []          # the first page of the newest archived-copy find
        self.zones_ok = True
        self.owner_policy = "set"          # set | keep | fail
        self.zones: dict[str, list[str]] = {}
        self.owners: dict[str, str] = {}
        self._n = 0
        self.db_guid = ""
        self.server_guid = ""
        # What Egeria itself puts on a new database element. On the 2026-10-05 build: NOTHING (the
        # read-back found no ZoneMembership on any element it or its engines created).
        self.default_zones: list[str] = []
        # The 2026-10-05 rehearsal: once the commit's own identity has written a ZoneMembership on
        # the database element, Egeria's security connector refuses the same identity (Classify,
        # anchored creates), the survey engine and the cataloguer every further write anchored to it.
        self.zone_lockout = True
        self.re_zone_writes: set[str] = set()
        self.zone_error = ("OPEN-METADATA-SECURITY-0011 User erinoverview is not authorized to issue "
                           "operation Classify on RelationalDatabase anchor element")
        # The attach mechanism (read-back 2026-10-05): Egeria's GovernanceActionType
        # `PostgreSQLGovernance::catalog-postgres-schema` attaches an EXISTING element given as action
        # target `newAsset`. accept | refuse (the action FAILS, no target) | error (initiate raises) |
        # pending (the action is IN_PROGRESS and attaches nothing until `finish_pending_actions`).
        self.catalog_action = "accept"
        self.actions: dict[str, dict] = {}          # engine action guid -> {status, message, schema}
        # Read-back lag: the first N `list_catalog_targets` reads after an initiation do not show the target
        # (the live attach takes about 4 s and the poll window is shorter than a slow one).
        self.target_lag_reads = 0
        self._lag_left = 0
        self.initiations: dict[str, int] = {}           # schema guid -> times the action type was initiated
        self.create_error_after_creating = False        # Egeria 500s on the create but the element exists (rehearsal 2)
        # 2026-10-06: the create 500s halfway. The element exists but has NO DataSetContent link to the
        # database and NO ResourceConnection (`create_error_half_built`), and a read by NAME can still land on
        # the OLD schema's tree (`stale_under`: extra elements the prefix search returns).
        self.create_error_half_built = False
        self.create_error_text = "SERVER_ERROR_500 => Egeria detected error: `https://localhost:9443/x/new-element`."
        self.stale_under: list[tuple[str, str]] = []
        self.survey_behaviour = "pending"         # pending | annotated | failed | empty (a survey takes time)
        self.survey_failure = ("OMES-SURVEY-ACTION-0018 The survey service threw an exception. "
                               "Details are in the audit log.")
        self.refresh_moves_time = True
        self.last_wire: tuple | None = None       # (kind, raw payload) of the newest read
        # Egeria 6.4 archives a schema's type with the schema (egeria 2038a6b371, seen live); an older one leaves it.
        self.type_goes_with_schema = True
        # The platform clock an archive stamps into the new name (a test moves it to make a newer archived copy).
        self.archive_clock = datetime(2026, 10, 9, 1, 28, 8)
        # The server link (2026-10-22): the pyegeria boundary the REAL `database_server_link` runs against. A server
        # published here has a DatabaseManager unless `server_has_dm` is False; CapabilityAssetUse is NOT multi-link in
        # Egeria (a second create between the same pair is refused). This fake does not model the refusal, so a second
        # relationship here means RE's read-first failed; it does not mean Egeria would have kept it.
        self.server_has_dm = True
        self.dm_of: dict[str, str] = {}                 # server guid -> DatabaseManager guid
        self.capability_links: list[dict] = []          # {rel, capability, asset, body}
        self.link_read_error: Exception | None = None   # raised by the CapabilityAssetUse read
        self.link_create_error: Exception | None = None
        self.lookup_errors: dict[str, Exception] = {}   # qualifiedName -> what the unique-name read raises
        self.pyegeria_expert, self.pyegeria_maker = self._pyegeria_fakes()

    def _pyegeria_fakes(self):
        from unittest.mock import create_autospec

        from pyegeria import AssetMaker, MetadataExpert

        expert = create_autospec(MetadataExpert, spec_set=True, instance=True)
        maker = create_autospec(AssetMaker, spec_set=True, instance=True)

        def related(guid, relationship_type, body, for_lineage=None, for_duplicate_processing=None,
                    starting_at_end=0, start_from=0, page_size=500, *args, **kwargs):
            self.calls.append(("get_related_metadata_elements", guid, relationship_type, starting_at_end))
            entries: list[dict] = []
            if relationship_type == "SupportedSoftwareCapability" and starting_at_end == 1 and guid in self.dm_of:
                dm = self.dm_of[guid]
                entries = [{"relationshipGUID": f"ssc-{dm}", "type": {"typeName": relationship_type},
                            "elementAtEnd1": False, "versions": {"createTime": "2026-10-01T00:00:00.000+00:00"},
                            "element": {"elementGUID": dm,
                                        "type": {"typeName": "DatabaseManager",
                                                 "superTypeNames": ["DataManager", "SoftwareCapability",
                                                                    "Referenceable", "OpenMetadataRoot"]}}}]
            elif relationship_type == "CapabilityAssetUse" and starting_at_end == 2:
                if self.link_read_error is not None:
                    raise self.link_read_error
                entries = [{"relationshipGUID": l["rel"], "type": {"typeName": relationship_type},
                            "elementAtEnd1": True, "versions": {"createTime": l.get("created", "2026-10-02T00:00:00.000+00:00")},
                            "element": {"elementGUID": l["capability"],
                                        "type": {"typeName": "DatabaseManager",
                                                 "superTypeNames": ["DataManager", "SoftwareCapability"]}}}
                           for l in self.capability_links if l["asset"] == guid]
            if start_from or not entries:
                return "No elements found"
            return {"elementList": entries}

        def add(capability, asset, body=None):
            self.calls.append(("add_capability_asset_use", capability, asset))
            if self.link_create_error is not None:
                raise self.link_create_error
            self.capability_links.append({"rel": self._guid("rel"), "capability": capability, "asset": asset,
                                          "body": body})

        def unique(name, property_name="qualifiedName", *args, **kwargs):
            self.calls.append(("get_metadata_element_by_unique_name", name))
            if name in self.lookup_errors:
                raise self.lookup_errors[name]
            found = self.by_qn(name)
            if found is None:
                return "No elements found"
            from tests.qn_lookup_bridge import element_answer
            return element_answer(found["guid"], found["type"], ["Referenceable", "OpenMetadataRoot"])

        expert.get_metadata_element_by_unique_name.side_effect = unique
        expert.get_related_metadata_elements.side_effect = related
        maker.add_capability_asset_use.side_effect = add
        return expert, maker

    def record_server_version(self, server_guid, version):
        self.server_versions = {**getattr(self, "server_versions", {}), server_guid: version}
        return f"server version {version} recorded" if version else "server version not measured yet"

    def link_database_to_server(self, server_guid, database_guid, *, server_name="", write=True):
        from resource_explorer import database_server_link as dsl

        self.calls.append(("link_database_to_server", server_guid, database_guid))
        self._boom("link_database_to_server")
        return dsl.link_database_to_server(self.pyegeria_expert, self.pyegeria_maker, server_guid=server_guid,
                                           database_guid=database_guid, server_label=server_name, write=write)

    # -- helpers ---------------------------------------------------------
    def _guid(self, prefix: str = "g") -> str:
        self._n += 1
        return f"{prefix}{self._n:04d}-0000-0000-0000-000000000000"

    def _locked(self, guid: str, op: str) -> None:
        if self.zone_lockout and guid in self.re_zone_writes:
            raise GatewayError(f"{self.zone_error} (operation {op})")

    def _boom(self, op: str) -> None:
        if op in self.fail:
            raise GatewayError(self.fail[op])

    def _visible(self, e: dict) -> bool:
        return not e["deleted"] and not e["archived"]

    def by_qn(self, qn: str) -> dict | None:
        for g, e in self.elements.items():
            # S19: Egeria never leaves an archived element under its own name. A test that builds that shape
            # (`archived` set without the rename) is testing an Egeria that does not exist: refuse it loudly.
            assert not (e["archived"] and _gw.ARCHIVED_ON not in e["qn"]), \
                f"old fake shape: archived element {g} still holds its qualifiedName {e['qn']!r}; use archive()"
            if e["qn"] == qn and not e["deleted"]:        # a soft-deleted element is gone; its name is free
                return {**e, "guid": g}
        return None

    def add_element(self, qn: str, type_name: str, parent: str = "") -> str:
        g = self._guid("e")
        self.elements[g] = {"qn": qn, "type": type_name, "parent": parent, "archived": False, "deleted": False}
        return g

    def archive(self, guid: str) -> str:
        """What Egeria does on an archive: Memento AND the rename `<qn>_archivedOn_<date>`. Returns the new name."""
        e = self.elements[guid]
        e["original_qn"] = e["qn"]
        e["qn"] = f"{e['qn']}{_gw.ARCHIVED_ON}{self.archive_clock.strftime(JAVA_DATE)}"
        e["archived"] = True                # the clock does not move by itself: one leave-out is one moment
        e["archived_time"] = self.archive_clock
        return e["qn"]

    def reset(self) -> None:
        """An Egeria reset: everything RE ever wrote is gone."""
        self.elements.clear()
        self.targets.clear()
        self.lingering.clear()
        self.db_guid = self.server_guid = ""
        self.dm_of.clear()
        self.capability_links.clear()

    def ops(self, name: str) -> list[tuple]:
        return [c for c in self.calls if c[0] == name]

    # -- step 1 ----------------------------------------------------------
    def publish_database(self, db_entity, *, registry=None, submitted_by="",
                         reinclude_guid="") -> PublishedDatabase:
        self.calls.append(("publish_database",))
        self._boom("publish_database")
        server = f"{getattr(db_entity, 'egeria_host', '') or db_entity.host}:{db_entity.port}"
        qn = f"PostgreSQL Relational Database::{server}::{db_entity.database_name}"
        if self.by_qn(qn) is None:
            # The surveyor's own S19 guard (`_refuse_unconfirmed_reinclude`): the same decision, before any create.
            got = _gw.decide_reinclude(None, self.archived_siblings(qn), reinclude_guid)
            if got["state"] in (_gw.NEEDS_CONFIRMATION, "changed"):
                raise GatewayError(f"the database is {got['text']} · nothing created")
        if not self.db_guid or self.by_qn(qn) is None:
            # By name, as the surveyor resolves it: an archived database no longer holds the name, so a publish
            # creates a NEW database element beside the archived one.
            if not self.server_guid or self.by_qn(f"PostgreSQL Server::{server}") is None:
                # The server is an element too (shared by host:port), so a later read finds it.
                self.server_guid = self._guid("s")
                self.elements[self.server_guid] = {"qn": f"PostgreSQL Server::{server}", "type": "SoftwareServer",
                                                   "parent": "", "archived": False, "deleted": False}
                if self.server_has_dm:
                    self.dm_of[self.server_guid] = self._guid("m")
            self.db_guid = self._guid("d")
            self.elements[self.db_guid] = {"qn": qn, "type": "RelationalDatabase", "parent": "", "archived": False, "deleted": False}
            self.zones[self.db_guid] = list(self.default_zones)
        if registry is not None:
            # as the real surveyor does (egeria_database_surveyor.py ~:599): it records the database GUID on RE's
            # row itself while publishing (Brief Z2 round 4 models it, so "never recorded" is tested for real)
            registry.set_database_egeria_guid(db_entity.slug, self.db_guid)
        return PublishedDatabase(self.server_guid, self.db_guid, server, qn)

    def publish_local_report(self, db_entity, measured, *, registry=None, submitted_by="") -> dict:
        self.calls.append(("publish_local_report", measured.get("surveyed_at")))
        self._boom("publish_local_report")
        return {"report_guid": self._guid("r"), "annotation_count": 3, "annotations_in_egeria": 3}

    def set_zone_membership(self, guid, zones) -> bool:
        self.calls.append(("set_zone_membership", guid, tuple(zones)))
        if not self.zones_ok:
            raise GatewayError(self.zone_error.replace("Classify", "Classify (ZoneMembership)"))
        self.zones[guid] = list(zones)
        self.re_zone_writes.add(guid)
        return True

    def read_zones(self, guid):
        self.calls.append(("read_zones", guid))
        self._boom("read_zones")
        return list(self.zones.get(guid, []))

    def set_owner(self, guid, owner, *, publisher="", ours=None, wrote=None):
        self.calls.append(("set_owner", guid, owner))
        self._locked(guid, "Classify")
        if self.owner_policy == "fail":
            raise GatewayError("500 Egeria failed")
        if self.owner_policy == "keep":
            return "kept", f"{_gw.OWNER_KEPT} · not changed to {owner}"
        self.owners[guid] = owner
        return "set", f"Ownership set to {owner}"

    def add_owner_login(self, guid, *, ours=None, ours_by="", wrote=None):
        self.calls.append(("add_owner_login", guid, ours, ours_by))
        return getattr(self, "add_owner_login_says", "")

    # -- reads and schema elements --------------------------------------
    def raw_element(self, guid: str) -> dict:
        """The element as Egeria answers (live shape): `elementGUID`, `elementProperties`, ...; an archived one
        is the captured 6.2 Memento answer."""
        e = self.elements[guid]
        if e["archived"]:
            return captured_memento(guid, e["qn"], e["type"], e.get("archived_time"))
        return _raw_element(guid, e["qn"], e["type"], archived=e["archived"], zones=self.zones.get(guid))

    def raw_related(self, guid: str) -> dict:
        """`get_all_related_elements`' answer (live shape): a dict with `elementList`."""
        items = []
        for r in self._relationship_list(guid):
            if r.type_name == "ActionTarget":
                other = _live.raw_engine_action(r.other_guid or "act", r.activity_status,
                                                message=getattr(r, "completion_message", ""),
                                                completion_ms=getattr(r, "completion_time", ""),
                                                request_type=getattr(r, "action_kind", ""))
                props = _live.relationship_properties("serverToSurvey", r.activity_status,
                                                      getattr(r, "completion_time", ""))
                items.append((r.type_name, r.guid or f"rel-{len(items)}", other, props))
                continue
            other = _raw_element(r.other_guid or "other", getattr(r, "other_qualified_name", "") or f"other::{r.other_guid}",
                                 r.other_type or "Referenceable", archived=getattr(r, "other_archived", False),
                                 props=({"displayName": r.other_name} if getattr(r, "other_name", "") else None))
            items.append((r.type_name, r.guid or f"rel-{len(items)}", other))
        return _raw_related(self.raw_element(guid) if guid in self.elements else _raw_element(guid, "", ""), items)

    def read_element(self, qualified_name, *, for_lineage=False):
        self.calls.append(("read_element", qualified_name, for_lineage))
        self._boom("read_element")
        e = self.by_qn(qualified_name)
        if e is None or (e["archived"] and not for_lineage):
            self.last_wire = ("element", "No elements found")
            return parse_element_answer("No elements found")
        self.last_wire = ("element", self.raw_element(e["guid"]))
        return parse_element_answer(self.last_wire[1])

    def qualified_name_of(self, guid):
        self.calls.append(("qualified_name_of", guid))
        return self.elements[guid]["qn"]

    def mark_on_behalf(self, guid, requester, owner, wrote=None):
        self.calls.append(("mark_on_behalf", guid, requester, owner))
        return getattr(self, "mark_on_behalf_says", "")

    def create_schema_element(self, db_entity, schema, database_guid, *, description=""):
        self.calls.append(("create_schema_element", schema, database_guid))
        self._boom("create_schema_element")
        self._locked(database_guid, "Create")
        server = f"{getattr(db_entity, 'egeria_host', '') or db_entity.host}:{db_entity.port}"
        qn = f"PostgreSQL Relational Database Schema::{server}::{db_entity.database_name}.{schema}"
        e = self.by_qn(qn)          # an archived schema no longer holds this name: a create here is a NEW element
        if e is not None and not e["deleted"]:
            return e["guid"]
        g = self.add_element(qn, "DeployedDatabaseSchema", parent=database_guid)
        if self.create_error_half_built:
            self.elements[g]["linked"] = self.elements[g]["connected"] = False
            self.create_error_half_built = False
            raise GatewayError(self.create_error_text)
        for suffix, typ in (("Connection", "VirtualConnection"), ("Endpoint", "Endpoint"),
                            ("SecretsStoreConnection", "Connection"), ("SecretStoreEndpoint", "Endpoint")):
            self.add_element(f"{qn}::{suffix}", typ, parent=g)        # the template's own connection graph
        if self.create_error_after_creating:
            self.create_error_after_creating = False
            raise GatewayError(self.create_error_text)
        return g

    # -- targets -----------------------------------------------------------
    def list_catalog_targets(self):
        self.calls.append(("list_catalog_targets",))
        self._boom("list_catalog_targets")
        if self._lag_left > 0:                          # the attach exists on Egeria's side, not yet readable
            self._lag_left -= 1
            raw = "No elements found"
        else:
            raw = [_live.raw_catalog_target(t.relationship_guid, t.element_guid, t.name) for t in self.targets] \
                or "No elements found"
        self.last_wire = ("targets", raw)
        return _gw.parse_catalog_targets_answer(raw)

    def add_catalog_target(self, element_guid, name):
        self.calls.append(("add_catalog_target", element_guid, name))
        self._boom("add_catalog_target")
        el = self.elements.get(element_guid)
        assert el is not None and el["type"] == "DeployedDatabaseSchema", \
            "a catalog target must be a SCHEMA-kind element, never the database or the server"
        assert not any(t.element_guid == element_guid for t in self.targets), "attached the same schema twice"
        rel = self._guid("t")
        self.targets.append(CatalogTarget(rel, element_guid, name))
        return rel

    def initiate_catalog_action(self, schema_guid, request_parameters):
        """Egeria's `catalog-postgres-schema` action type, as answered live: a GUIDResponse whose guid
        is the engine action; the attach happens afterwards, on Egeria's side."""
        self.calls.append(("initiate_catalog_action", schema_guid, dict(request_parameters)))
        self._boom("initiate_catalog_action")
        if self.catalog_action == "error":
            raise GatewayError("OMAG-GOVERNANCE-ACTION-400-001 the action type does not accept an existing element")
        self.initiations[schema_guid] = self.initiations.get(schema_guid, 0) + 1
        assert self.initiations[schema_guid] == 1 and not any(t.element_guid == schema_guid for t in self.targets), \
            "Egeria creates ANOTHER CatalogTarget on every initiation: RE initiated an attach for a schema that has one"
        self._lag_left = self.target_lag_reads
        guid = self._guid("a")
        resp = dict(_live.LIVE_INITIATE_RESPONSE, guid=guid)
        self.last_wire = ("initiate", resp)
        el = self.elements.get(schema_guid)
        if self.catalog_action == "refuse":
            self.actions[guid] = {"status": "FAILED", "schema": schema_guid,
                                  "message": "GOVERNANCE-ACTION-CONNECTORS-0099 the new asset is not acceptable. Details follow."}
        elif self.catalog_action == "pending":
            self.actions[guid] = {"status": "IN_PROGRESS", "schema": schema_guid, "message": ""}
        else:
            assert el is not None and el["type"] == "DeployedDatabaseSchema"
            self.targets.append(CatalogTarget(self._guid("t"), schema_guid, el["qn"].split("::", 2)[2]))
            self.actions[guid] = {"status": "COMPLETED", "schema": schema_guid, "message": "attached"}
        return _gw.parse_initiate_answer(resp)

    def finish_pending_actions(self):
        for g, a in self.actions.items():
            if a["status"] == "IN_PROGRESS":
                a["status"] = "COMPLETED"
                el = self.elements[a["schema"]]
                self.targets.append(CatalogTarget(self._guid("t"), a["schema"], el["qn"].split("::", 2)[2]))

    def engine_action_status(self, guid):
        self.calls.append(("engine_action_status", guid))
        self._boom("engine_action_status")
        a = self.actions[guid]
        raw = _live.raw_engine_action(guid, a["status"], message=a["message"])
        self.last_wire = ("engine_action", raw)
        return _gw.parse_engine_action_answer(raw)

    def remove_catalog_target(self, relationship_guid):
        self.calls.append(("remove_catalog_target", relationship_guid))
        self._boom("remove_catalog_target")
        for t in list(self.targets):
            if t.relationship_guid == relationship_guid:
                self.targets.remove(t)
                self.lingering.add(t.element_guid)      # S17: the running connector keeps it

    # -- under a schema ----------------------------------------------------
    def elements_under(self, prefix):
        self.calls.append(("elements_under", prefix))
        self._boom("elements_under")
        raw = [self.raw_element(g) for g, e in self.elements.items()
               if not e["deleted"] and e["qn"].startswith(prefix)]
        raw += [_raw_element(f"stale-{i}", qn, typ) for i, (qn, typ) in enumerate(self.stale_under) if qn.startswith(prefix)]
        self.last_wire = ("elements", raw or "No elements found")
        return parse_elements_answer(self.last_wire[1])

    def archived_siblings(self, qualified_name, *, type_name=""):
        """The starts-with, forLineage find for `<qn>_archivedOn_`, made by the REAL gateway's `find_archived_siblings`
        against a MetadataExpert client bound to pyegeria's signature (`find_client`), so the type the real code puts
        on the find (`type_name`, else the one guessed from the name's prefix) filters the answer as Egeria's typed
        find does. Answers are the captured 6.2 Memento shape, parsed by the real parser."""
        self.calls.append(("archived_siblings", qualified_name))
        self._boom("archived_siblings")
        found = _gw.find_archived_siblings(self.find_client(), qualified_name, type_name=type_name)
        self.last_wire = ("elements", self._last_find or "No elements found")
        return found

    def find_client(self):
        """pyegeria's MetadataExpert, autospecced: `find_metadata_elements_with_string` answers from the fake's
        elements, filtered by the search string (starts-with) and by `metadata_element_type` exactly as typed."""
        from unittest.mock import create_autospec

        from pyegeria import MetadataExpert

        client = create_autospec(MetadataExpert, spec_set=True, instance=True)

        def find(search_string="*", starts_with=True, start_from=0, page_size=0, metadata_element_type=None, body=None,
                 **_kw):
            hits = [g for g, e in self.elements.items() if not e["deleted"]
                    and (e["qn"].startswith(search_string) if starts_with else e["qn"] == search_string)
                    and (not metadata_element_type or e["type"] == metadata_element_type)]
            page = [self.raw_element(g) for g in hits[start_from:start_from + (page_size or len(hits))]]
            if start_from == 0:
                self._last_find = page
            return page or "No elements found"

        client.find_metadata_elements_with_string.side_effect = find
        return client

    def schema_elements(self, prefix):
        """The one paged schema find (live and archived DeployedDatabaseSchema under `prefix`), as raw 6.2 answers
        parsed by the real parser. One call however many schemas the preview asks about."""
        self.calls.append(("schema_elements", prefix))
        self._boom("schema_elements")
        raw = [self.raw_element(g) for g, e in self.elements.items()
               if not e["deleted"] and e["type"] == "DeployedDatabaseSchema" and e["qn"].startswith(prefix)]
        self.last_wire = ("elements", raw or "No elements found")
        return parse_elements_answer(self.last_wire[1])

    def relationships(self, guid):
        self.calls.append(("relationships", guid))
        self._boom("relationships")
        self.last_wire = ("related", self.raw_related(guid))
        return parse_related_answer(self.last_wire[1])

    def _relationship_list(self, guid):
        out = list(self.rels.get(guid, []))
        e = self.elements.get(guid)
        typ = e["type"] if e is not None else ""
        if typ == "DeployedDatabaseSchema":
            for t in self.targets:                      # read by the element's own guid: only ITS target shows
                if t.element_guid == guid:
                    out.append(Relationship("CatalogTarget", other_guid="cat", guid=t.relationship_guid))
            if e.get("linked", True) and e["parent"]:
                out.append(Relationship("DataSetContent", other_guid=e["parent"], other_type="RelationalDatabase"))
            # what the template and Egeria's own engines put on every schema (rehearsal 2, step 4)
            out.append(Relationship("SourcedFrom", other_guid="own"))
            if e.get("connected", True):
                out.append(Relationship("ResourceConnection", other_guid="own"))
            # Egeria's OpenLineage cataloguer records the governance action that touched it (rehearsal 2,
            # READBACK note): a DataFlow to the action's job component, `DeployedSoftwareComponent::GovernanceActions::...`
            out.append(Relationship("DataFlow", other_guid="job", other_type="DeployedSoftwareComponent",
                                    other_qualified_name=CONNECTOR_JOB_QN, other_name="survey-postgres-database"))
        elif typ == "VirtualConnection":
            for t in ("ConnectToEndpoint", "ConnectionConnectorType", "EmbeddedConnection"):
                out.append(Relationship(t, other_guid="own"))
        # the graph the cataloguer wired: schema --Schema--> schema type --AttributeForSchema--> table --Nested...--> column
        kid_rel = {"DeployedDatabaseSchema": ("Schema", "RelationalDBSchemaType"),
                   "RelationalDBSchemaType": ("AttributeForSchema", "RelationalTable"),
                   "RelationalTable": ("NestedSchemaAttribute", "RelationalColumn")}.get(typ)
        if kid_rel:
            for c, x in self.elements.items():
                if x["parent"] == guid and x["type"] == kid_rel[1] and not x["deleted"]:
                    out.append(Relationship(kid_rel[0], other_guid=c, other_type=x["type"], other_qualified_name=x["qn"],
                                            other_archived=x["archived"]))
        if typ == "RelationalDBSchemaType" and e["parent"]:
            out.append(Relationship("Schema", other_guid=e["parent"], other_type="DeployedDatabaseSchema"))
        return out

    def add_engine_action(self, schema_qn: str, status: str, *, completion_time: str = "", message: str = "",
                          guid: str = "", kind: str = "") -> str:
        """An engine action targeting a schema (a survey, or the process's own step): the live
        ActionTarget relationship carries `activityStatus` and `completionTime`."""
        g = self.by_qn(schema_qn)["guid"]
        ag = guid or self._guid("ea")
        self.rels.setdefault(g, []).append(Relationship(
            "ActionTarget", other_guid=ag, other_type="EngineAction", guid=self._guid("rl"),
            activity_status=status, completion_time=completion_time, completion_message=message,
            action_kind=kind))
        return ag

    def add_term_assignment(self, qn_suffix: str, schema_qn: str, n: int = 1) -> None:
        g = self.by_qn(f"{schema_qn}::{qn_suffix}")["guid"]
        self.rels.setdefault(g, []).extend(Relationship("SemanticAssignment", other_guid="term") for _ in range(n))

    def delete_element(self, guid, form, *, slug, scope=""):
        self.calls.append(("delete_element", guid, form))
        self._boom("delete_element")
        e = self.elements[guid]
        if e["archived"]:
            raise GatewayError(f"400 OMAG-REPOSITORY-HANDLER-400-010 {guid} is not visible to the caller: classifications "
                               "[Anchors, Memento] and call parameters of forLineage=false")
        kids = [c for c, x in self.elements.items() if x["parent"] == guid and self._visible(x)]
        if form == ARCHIVE:
            if e["type"] == "DeployedDatabaseSchema":
                # Egeria 6.4 (`validateEmptyDatabaseSchema`) reads the schema's type, which has to be visible, and
                # refuses while a live table is under it; the type itself may be live.
                types = [c for c in self.elements if self.elements[c]["parent"] == guid
                         and self.elements[c]["type"] == "RelationalDBSchemaType" and not self.elements[c]["deleted"]]
                for t in types:
                    if self.elements[t]["archived"]:
                        raise GatewayError(f"400 OMAG-REPOSITORY-HANDLER-400-010 A RelationalDBSchemaType entity {t} is "
                                           "not visible to the caller: classifications [Anchors, Memento]")
                kids = [c for c in kids if c not in types] + [c for c, x in self.elements.items()
                                                              if x["parent"] in types and self._visible(x)]
            # NO cascade (the content is anchored to the database): an element still holding visible content is
            # refused, so a parent-first archive order fails in the test, never silently passes.
            if kids:
                raise GatewayError(f"400 OMAG-REPOSITORY-HANDLER-400-010 an archive of {e['type']} element {guid} would "
                                   f"leave its dependent element {kids[0]} behind")
            self.deleted_order.append((e["qn"], e["type"], form))
            if e["type"] == "DeployedDatabaseSchema" and self.type_goes_with_schema:
                for t in types:                # in the same request, just before the schema (live 2026-12-30)
                    self.archive(t)
            self.archive(guid)
            return
        if kids:
            raise GatewayError(f"401 OMAG-GENERIC-HANDLERS-403-005 A delete of {e['type']} element {guid} is not "
                               f"permitted because it still has a dependent element {kids[0]}")
        e["deleted"] = True
        self.deleted_order.append((e["qn"], e["type"], form))

    # -- survey and connector ---------------------------------------------
    def initiate_survey(self, database_guid, request_parameters):
        self.calls.append(("initiate_survey", database_guid, dict(request_parameters)))
        self._boom("initiate_survey")
        self._locked(database_guid, "UpdateProperties")
        self.surveys.append((database_guid, dict(request_parameters)))
        return self._guid("a"), PROCESS_QN

    def survey_outcome(self, database_guid, engine_action_guid, since):
        self.calls.append(("survey_outcome", database_guid, engine_action_guid))
        self._boom("survey_outcome")
        b = self.survey_behaviour
        if b == "failed":
            return SurveyOutcome("FAILED", self.survey_failure, self._guid("r"), 0)
        if b == "pending":
            return SurveyOutcome("IN_PROGRESS", "", "", None)
        if b == "partial":                              # rehearsal 2: a report with some annotations, action running
            return SurveyOutcome("IN_PROGRESS", "", self._guid("r"), 9)
        if b == "empty":
            return SurveyOutcome("COMPLETED", "", self._guid("r"), 0)
        return SurveyOutcome("COMPLETED", "", self._guid("r"), 23)

    def connector_status(self):
        self.calls.append(("connector_status",))
        self._boom("connector_status")
        return ConnectorStatus("JDBCDatabaseCataloguer", getattr(self, "connector_state", "WAITING"), self.connector_time)

    def refresh_connector(self, timeout=120):
        self.calls.append(("refresh_connector", timeout))
        self._boom("refresh_connector")
        self.refreshes += 1
        if self.refresh_moves_time:
            self.connector_time = f"2026-10-05T09:{10 + self.refreshes:02d}:00"
        self.run_cataloguer()

    def restart_connector(self):          # RE must never call this; a test asserts it stays 0
        self.restarts += 1

    def run_cataloguer(self) -> None:
        """One cataloguer cycle: every attached (and, per S17, every lingering) schema."""
        seen: set[str] = set()
        for t in list(self.targets):
            self._cycle(t.element_guid)
            seen.add(t.element_guid)
        for g in sorted(self.lingering - seen):
            self._cycle(g)

    def _cycle(self, schema_guid: str) -> None:
        e = self.elements.get(schema_guid)
        if e is None or e["deleted"] or e["archived"]:
            self.connector_errors.append(f"JDBC-INTEGRATION-CONNECTOR-0006 {schema_guid} not visible: nothing recreated")
            return
        # the schema name is everything after `<db>.`; qualified names are `...::<db>.<schema>`
        pattern = e["qn"].split("::", 2)[2].split(".", 1)[1]
        # The cataloguer makes the schema type itself (`<schemaQN>_schemaType`, `Schema` link) when it catalogues the
        # target; tables hang off the schema TYPE (AttributeForSchema), columns off the table (NestedSchemaAttribute),
        # and all of them are anchored to the DATABASE, so nothing cascades from the schema (live read 2026-10-06).
        stqn = f"{e['qn']}_schemaType"
        st = (self.by_qn(stqn) or {}).get("guid") or self.add_element(stqn, "RelationalDBSchemaType", parent=schema_guid)
        for sname, tables in self.source.items():
            if not like_matches(pattern, sname):        # JDBC pattern: a_b also returns aXb
                continue
            for tname, cols in tables.items():
                tqn = f"{e['qn']}::{tname}"
                tg = (self.by_qn(tqn) or {}).get("guid") or self.add_element(tqn, "RelationalTable", parent=st)
                allcols = list(cols)
                for t2, c2 in tables.items():              # column pattern: x_y also returns xZy's columns
                    if t2 != tname and like_matches(tname, t2):
                        allcols += c2
                for c in dict.fromkeys(allcols):
                    cqn = f"{tqn}::{c}"
                    if self.by_qn(cqn) is None:
                        self.add_element(cqn, "RelationalColumn", parent=tg)


# ── The repository model (TR-89): a repository is a SourceControlLibrary, GitHub a CloudPlatform ──────────────
#
# `FakeRepoEgeria` knows the one rule the TR-89 change turns on, so a site still on an Asset API fails in a test:
# a SourceControlLibrary is a SoftwareCapability, NOT an Asset. Egeria's Asset-only calls (`find_assets`,
# `get_asset_by_guid`, `update_asset`, `delete_asset`) therefore answer NotFound (or nothing) for a capability
# GUID, and `add_capability_asset_use` / `link_software_capability_to_asset` refuse a capability at the Asset end.
# Type facts are from the type archives at Egeria 7d0db895 (TR-89 audit §2); re-verify on a live Egeria.

#: typeName -> its supertypes, only the ones this fake knows.
_REPO_TYPES = {
    "SourceControlLibrary": ["ResourceManager", "SoftwareCapability", "Referenceable", "OpenMetadataRoot"],
    "SoftwareServerPlatform": ["ITInfrastructure", "Infrastructure", "Asset", "Referenceable", "OpenMetadataRoot"],
    "Asset": ["Referenceable", "OpenMetadataRoot"],
    "FileFolder": ["DataFolder", "DataStore", "Asset", "Referenceable", "OpenMetadataRoot"],
    "SurveyReport": ["Asset", "Referenceable", "OpenMetadataRoot"],
}


def FakeNotFound(message: str = "not found"):  # noqa: N802 - used as an exception class by name in tests
    """The REAL `PyegeriaNotFoundException`, built the way pyegeria builds it from a 404 answer, so
    `egeria_absence` classifies it as "absent" exactly as it does a live NotFound."""
    import httpx
    from pyegeria.core._exceptions import PyegeriaNotFoundException

    body = {"class": "VoidResponse", "relatedHTTPCode": 404, "exceptionErrorMessageId": "OMAG-GENERIC-HANDLERS-404-001",
            "exceptionErrorMessage": message}
    resp = httpx.Response(200, json=body, request=httpx.Request("POST", "https://localhost:9443/servers/v/api"))
    return PyegeriaNotFoundException(resp, {"caller_method": "fake"}, additional_info=body)


def _typed(value):
    if isinstance(value, dict):
        strings = {k: str(v) for k, v in value.items()}
        return {"class": "MapTypePropertyValue", "mapElementCount": len(strings),
                "mapValues": {"propertiesAsStrings": strings, "propertyCount": len(strings),
                              "propertyNames": list(strings),
                              "propertyValueMap": {k: {"class": "PrimitiveTypePropertyValue",
                                                       "primitiveValue": v, "typeName": "string"}
                                                   for k, v in strings.items()}}}
    return {"class": "PrimitiveTypePropertyValue", "primitiveTypeCategory": "OM_PRIMITIVE_TYPE_STRING",
            "primitiveValue": value, "typeName": "string"}


class FakeRepoEgeria:
    """One object that answers as AssetMaker, MetadataExpert and ClassificationExplorer for the repository model.

    Reads speak the LIVE shapes (`elementGUID`, `type`, `elementProperties.propertyValueMap`, a map attribute as a
    `MapTypePropertyValue`; `get_metadata_element_by_unique_name` answers the string "No elements found" for a
    miss). Every call is recorded in `calls` as (name, args)."""

    def __init__(self):
        self.elements: dict[str, dict] = {}
        self.relationships: list[dict] = []
        self.calls: list[tuple] = []
        self._n = 0
        self.fail_reads = False          # every read raises a connection error: "could not read"

    # -- bookkeeping --------------------------------------------------------------------------------------------
    def _new(self, type_name: str, props: dict, classifications: dict | None = None) -> str:
        self._n += 1
        guid = f"{self._n:08x}-0000-4000-8000-{self._n:012x}"
        self.elements[guid] = {"type": type_name, "props": dict(props), "classifications": dict(classifications or {})}
        return guid

    def seed(self, type_name: str, qualified_name: str, **props) -> str:
        return self._new(type_name, {"qualifiedName": qualified_name, **props})

    def is_asset(self, guid: str) -> bool:
        el = self.elements.get(guid)
        return bool(el) and ("Asset" == el["type"] or "Asset" in _REPO_TYPES.get(el["type"], []))

    def ops(self, name: str) -> list[tuple]:
        return [c for c in self.calls if c[0] == name]

    def by_qn(self, qn: str) -> str | None:
        return next((g for g, e in self.elements.items() if e["props"].get("qualifiedName") == qn), None)

    def _record(self, name, *args):
        self.calls.append((name, args))

    def _read_guard(self):
        if self.fail_reads:
            raise ConnectionError("Egeria is not answering")

    # -- the live answer shape ----------------------------------------------------------------------------------
    def _answer(self, guid: str) -> dict:
        el = self.elements[guid]
        pvm = {k: _typed(v) for k, v in el["props"].items()}
        return {"elementGUID": guid,
                "type": {"typeName": el["type"], "superTypeNames": _REPO_TYPES.get(el["type"], [])},
                "elementProperties": {"propertiesAsStrings": {k: str(v) for k, v in el["props"].items()},
                                      "propertyValueMap": pvm, "propertyCount": len(pvm),
                                      "propertyNames": list(pvm)},
                "classifications": [{"classificationName": n} for n in el["classifications"]],
                "versions": {"createTime": el["props"].get("_created", "2026-11-20T00:00:00.000+00:00")}}

    # -- AssetMaker: Asset-only reads and writes (NotFound for a capability) ---------------------------------------
    def find_assets(self, search_string="*", starts_with=True, ignore_case=False, output_format="JSON", **kw):
        self._record("find_assets", search_string)
        self._read_guard()
        hits = [{"elementHeader": {"guid": g}, "properties": dict(e["props"])}
                for g, e in self.elements.items()
                if self.is_asset(g) and str(e["props"].get("qualifiedName", "")).startswith(search_string)]
        return hits or "No elements found"

    def get_asset_by_guid(self, guid, *a, **kw):
        self._record("get_asset_by_guid", guid)
        self._read_guard()
        if not self.is_asset(guid):
            raise FakeNotFound(f"OMAG-GENERIC-HANDLERS-404-001 {guid} is not an Asset")
        return {"elementHeader": {"guid": guid}, "properties": dict(self.elements[guid]["props"])}

    def update_asset(self, guid, body=None, **kw):
        self._record("update_asset", guid)
        if not self.is_asset(guid):
            raise FakeNotFound(f"{guid} is not an Asset")

    def delete_asset(self, guid, *a, **kw):
        self._record("delete_asset", guid)
        if not self.is_asset(guid):
            raise FakeNotFound(f"{guid} is not an Asset")
        del self.elements[guid]

    def create_asset(self, body=None, **kw):
        props = dict((body or {}).get("properties") or {})
        type_name = props.get("typeName", "Asset")
        self._record("create_asset", type_name, copy.deepcopy(body))
        if type_name != "Asset" and "Asset" not in _REPO_TYPES.get(type_name, []):
            raise GatewayError(f"{type_name} is not an Asset")
        cls = {k: v for k, v in ((body or {}).get("initialClassifications") or {}).items()}
        return self._new(type_name, {k: v for k, v in props.items() if k not in ("class", "typeName")}, cls)

    def add_capability_asset_use(self, capability_guid, asset_guid, body=None, **kw):
        self._record("add_capability_asset_use", capability_guid, asset_guid)
        if not self.is_asset(asset_guid):
            raise FakeNotFound(f"CapabilityAssetUse end 2 must be an Asset: {asset_guid}")
        return self._rel("CapabilityAssetUse", capability_guid, asset_guid)

    # -- AssetMaker: the capability calls ---------------------------------------------------------------------------
    def create_software_capability(self, body=None, **kw):
        props = dict((body or {}).get("properties") or {})
        type_name = props.get("typeName", "SoftwareCapability")
        self._record("create_software_capability", type_name, copy.deepcopy(body))
        kept = {k: v for k, v in props.items() if k not in ("class", "typeName")}
        # Egeria drops `libraryType` unless the body names SourceControlLibraryProperties (audit §2.5).
        if props.get("class") != "SourceControlLibraryProperties":
            kept.pop("libraryType", None)
        cls = (body or {}).get("initialClassifications") or {}
        return self._new(type_name, kept, cls)

    def update_software_capability(self, guid, body=None, **kw):
        self._record("update_software_capability", guid, copy.deepcopy(body))
        if guid not in self.elements or self.is_asset(guid):
            raise FakeNotFound(f"{guid} is not a SoftwareCapability")
        props = {k: v for k, v in ((body or {}).get("properties") or {}).items() if k not in ("class", "typeName")}
        # A merge update replaces a map attribute whole, and leaves every attribute it does not name.
        self.elements[guid]["props"].update(props)

    def link_software_capability_to_asset(self, asset_guid, capability_guid, body=None, **kw):
        self._record("link_software_capability_to_asset", asset_guid, capability_guid)
        if not self.is_asset(asset_guid) or self.is_asset(capability_guid):
            raise FakeNotFound("SupportedSoftwareCapability: an infrastructure Asset at end 1, a capability at end 2")
        return self._rel("SupportedSoftwareCapability", asset_guid, capability_guid)

    def _rel(self, rel_type, end1, end2) -> str:
        guid = f"rel-{len(self.relationships) + 1:04d}"
        self.relationships.append({"guid": guid, "type": rel_type, "end1": end1, "end2": end2})
        return guid

    def add_relationship(self, rel_type, end1, end2) -> str:
        """A relationship a test seeds directly (e.g. ReportSubject)."""
        return self._rel(rel_type, end1, end2)

    # -- MetadataExpert / ClassificationExplorer: type-agnostic ---------------------------------------------------
    def get_metadata_element_by_guid(self, guid=None, *a, **kw):
        self._record("get_metadata_element_by_guid", guid)
        self._read_guard()
        if guid not in self.elements:
            raise FakeNotFound(f"OMAG-GENERIC-HANDLERS-404-001 no element {guid}")
        return self._answer(guid)

    def get_element_by_guid(self, guid, *a, **kw):
        self._record("get_element_by_guid", guid)
        self._read_guard()
        if guid not in self.elements:
            raise FakeNotFound(f"no element {guid}")
        return self._answer(guid)

    def get_metadata_element_by_unique_name(self, name=None, property_name="qualifiedName", *a, **kw):
        self._record("get_metadata_element_by_unique_name", name)
        self._read_guard()
        guid = self.by_qn(name)
        return self._answer(guid) if guid else "No elements found"

    def delete_metadata_element(self, guid, body=None, cascade_delete=False, **kw):
        self._record("delete_metadata_element", guid)
        if guid not in self.elements:
            raise FakeNotFound(f"no element {guid}")
        del self.elements[guid]

    def get_related_metadata_elements(self, guid, relationship_type, body=None, starting_at_end=0, start_from=0,
                                      page_size=100, **kw):
        self._record("get_related_metadata_elements", guid, relationship_type)
        self._read_guard()
        rows = []
        for r in self.relationships:
            if r["type"] != relationship_type:
                continue
            at = r["end1"] if starting_at_end == 1 else r["end2"]
            far = r["end2"] if starting_at_end == 1 else r["end1"]
            if at == guid and far in self.elements:
                rows.append({"relationshipGUID": r["guid"], "versions": {"createTime": "2026-11-20T00:00:00.000Z"},
                             "element": self._answer(far)})
        page = rows[start_from:start_from + page_size]
        return {"elementList": page} if page else "No elements found"
