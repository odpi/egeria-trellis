"""The identifier match, read-first, before an import.

For one candidate (a DOI first, else the portal-scoped dataset id) it asks three questions and writes nothing:

  (a) is it a registered `open_data` row?                       -> RE's own store
  (b) does Egeria hold it, under a name Resource Explorer or    -> unique-name READs on the healed catalog, at most three
      Egeria's own DCAT import gives a dataset?
  (c) with a DOI: what does DataCite say (publisher, relations) -> stored on the record for OD3

Fail-closed: an Egeria error is "could not check", never "not found". The import proceeds with that word on the
row; it is never silent and never a green "not in the catalog". Nor does a clean miss say that: it says the names looked for were
not found, because an element catalogued under another name would not be seen.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

ALREADY = "already_in_catalog"
NOT_HELD = "not_held"
COULD_NOT_CHECK = "could_not_check"
CHECK_WORDS = {ALREADY: "already in the catalog", NOT_HELD: "not found under the names Resource Explorer looks for", COULD_NOT_CHECK: "could not check"}

#: The name Egeria's DCAT import gives a dataset: this, then its IRI, else its first identifier, else its title
#: (odpi/egeria, `DcatMappingBase.DATASET_QUALIFIED_NAME_PREFIX` and `DcatMapper.getResourceKey`, read 2026-12-22). The title is
#: not looked for: two datasets can share one.
DCAT_QN_PREFIX = "DCATDataset::"

#: After this many reads in a row that failed, the rest of the import is not asked: Egeria is not answering.
MAX_FAILURES_IN_A_ROW = 3

#: An identifier only one dataset can have: a web address, URN or DOI, or a UUID. "1" can be another publisher's dataset, and a
#: wrong "already in the catalog" would skip the import, so a name made from one like that is not looked for.
_UNIQUE = re.compile(r"[a-z][a-z0-9+.-]*:\S+|10\.\d{4,9}/\S+|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.IGNORECASE)


def catalog_names(identifier: str, row: dict | None = None) -> list[str]:
    """The qualifiedNames an Egeria element for this dataset would have, most likely first: the one Resource Explorer's Publish
    writes, then those of Egeria's DCAT import, by the record's IRI and by its first identifier when
    only one dataset can have it. `row` is the adapter's row."""
    from resource_explorer.open_data.dcat_ap import first_identifier
    from resource_explorer.open_data.publish import QN_PREFIX

    row = row or {}
    record = row.get("record") if isinstance(row.get("record"), dict) else {}
    iri = next((i for i in (record.get("@id"), record.get("id")) if isinstance(i, str) and ":" in i and not i.startswith("_:")), None)
    first = first_identifier(record) or (identifier if row.get("identifier_kind") != "portal_id" else None)
    keys = [iri, first if first and _UNIQUE.fullmatch(first) else None]
    return list(dict.fromkeys([f"{QN_PREFIX}{identifier}", *(f"{DCAT_QN_PREFIX}{k}" for k in keys if k)]))


class EgeriaIdentifierLookup:
    """`lookup(qualified_name) -> guid | None`; raises when Egeria could not answer. Connects lazily, once: a failure
    to connect is remembered, so 25 rows against a down Egeria cost one attempt, not 25 timeouts. So are
    `MAX_FAILURES_IN_A_ROW` failed reads in a row."""

    def __init__(self, connect=None):
        self._connect = connect
        self._expert = None
        self._failure: Exception | None = None
        self._failed_in_a_row = 0

    def _expert_client(self):
        if self._failure is not None:
            raise self._failure
        if self._expert is None:
            try:
                if self._connect is not None:
                    self._expert = self._connect()
                else:
                    from resource_explorer.surveyors.survey_definition_reader import SurveyDefinitionReader

                    self._expert = SurveyDefinitionReader()._connect_metadata_expert()
            except Exception as exc:
                self._failure = exc
                raise
        return self._expert

    def __call__(self, qualified_name: str):
        from resource_explorer.egeria_lookup import QualifiedNameLookupError, guid_by_qualified_name

        expert = self._expert_client()
        try:
            guid = guid_by_qualified_name(expert, qualified_name)
        except QualifiedNameLookupError:         # Egeria answered, with something that settles nothing
            self._failed_in_a_row = 0
            raise
        except Exception as exc:
            self._failed_in_a_row += 1
            if self._failed_in_a_row >= MAX_FAILURES_IN_A_ROW:
                self._failure = exc
            raise
        self._failed_in_a_row = 0
        return guid


@dataclass
class MatchResult:
    identifier: str
    status: str = NOT_HELD
    where: str = ""                 # "open_data <slug>" or "Egeria <guid>"
    detail: str = ""                # why it could not be checked
    words: str = ""
    datacite: dict | None = None
    datacite_status: str = ""       # "" (no DOI) | "resolved" | "could not check"
    datacite_detail: str = ""

    def __post_init__(self):
        self.words = CHECK_WORDS[self.status]

    def as_dict(self) -> dict:
        label = self.words + (f" · {self.where}" if self.where else "")
        return {"identifier": self.identifier, "status": self.status, "words": label, "where": self.where,
                "detail": self.detail, "datacite_status": self.datacite_status,
                "datacite_detail": self.datacite_detail}


def match_identifier(store, identifier: str, *, egeria_lookup, row: dict | None = None, doi: str | None = None,
                     resolver=None) -> MatchResult:
    """One row's match. `egeria_lookup(qualified_name) -> guid | None` (raises when it could not answer), asked for each of
    `catalog_names(identifier, row)` until one is found. One that is found settles it; with none found, a single failed
    lookup makes the answer "could not check".
    `resolver(doi) -> record` is the DataCite resolver's `resolve`."""
    out = MatchResult(identifier)
    if doi:
        try:
            out.datacite = resolver(doi) if resolver else None
            out.datacite_status = "resolved" if out.datacite else "could not check"
        except Exception as exc:
            out.datacite_status = "could not check"
            out.datacite_detail = f"{type(exc).__name__}: {exc}"[:200]
            log.info("open data: DataCite could not resolve %s: %s", doi, exc)

    held = store.dataset_by_identifier(identifier)
    if held:
        out.status, out.where = ALREADY, f"open_data {held['slug']}"
        out.words = CHECK_WORDS[ALREADY]
        return out

    names, failed = catalog_names(identifier, row), []
    for name in names:
        try:
            guid = egeria_lookup(name)
        except Exception as exc:                 # fail closed: an error is never "not found"
            failed.append(f"{name}: {type(exc).__name__}: {exc}"[:200])
            log.info("open data: Egeria could not check %s: %s", name, exc)
            continue
        if guid:
            out.status, out.where = ALREADY, f"Egeria {guid}"
            break
    else:
        out.status = COULD_NOT_CHECK if failed else NOT_HELD
        out.detail = "; ".join(failed) if failed else f"looked for {', '.join(names)}"
    out.words = CHECK_WORDS[out.status]
    return out
