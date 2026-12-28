"""The license type a published dataset is linked to: find it in Egeria, or offer to add it (never without a yes).

A dataset's license becomes a link only when Egeria holds a LicenseType for it. When it holds none, publishing leaves the
license as text and `offer` says what a new one would carry; `add` makes it after the person said yes, and `use_existing`
links one the person picked from the near matches.

  Name      `LicenseType::<the address the source states, else the id it states>`: the name Egeria's own DCAT import
            gives one (DcatMapper.linkLicense), so the two share an element.
  Address   the one the source states, else the license value itself when it is a web address, else the spdx.org page of
            a known SPDX id, which is then said to come from SPDX and not from the publisher. Only http and https.
  Content   what is stated, and nothing else: entitlements, restrictions and obligations are never filled in from RE's
            own reading of a license.
"""
from __future__ import annotations

import logging
import re
import unicodedata
from urllib.parse import urlsplit

from resource_explorer.open_data.absence import NOT_REPORTED
from resource_explorer.open_data.licences import (
    LICENCE_ADDRESS_KEY,
    PLACEHOLDERS,
    _iri_key,
    licence_id_from_iri,
    licence_text,
)

log = logging.getLogger(__name__)

TYPE_NAME = "LicenseType"
QN_PREFIX = f"{TYPE_NAME}::"
STATED, SPDX, PERSON = "stated", "spdx", "person"
MAX_NAME, MAX_ADDRESS = 200, 2000

ADDRESS_WORDS = {
    STATED: "stated by the publisher",
    SPDX: "from SPDX, not stated by the publisher",
    PERSON: "entered by the person who added this license type",
    "": "the source gives no address for this license's text · paste one if you have it",
}
SUMMARY = "License stated for open data. Added from Resource Explorer at a person's request."
STAYS = "the dataset stays published, with its license as text"

#: SPDX ids whose page is offered when the source states an id and no address. An id with no version (CKAN's "cc-by") is
#: not an SPDX id and is not here: which version was meant is not ours to say.
_SPDX_IDS = {i.lower(): i for i in (
    "CC0-1.0", "CC-BY-3.0", "CC-BY-4.0", "CC-BY-SA-3.0", "CC-BY-SA-4.0", "CC-BY-NC-3.0", "CC-BY-NC-4.0",
    "CC-BY-NC-SA-3.0", "CC-BY-NC-SA-4.0", "CC-BY-ND-3.0", "CC-BY-ND-4.0", "CC-BY-NC-ND-3.0", "CC-BY-NC-ND-4.0",
    "PDDL-1.0", "ODbL-1.0", "ODC-By-1.0", "OGL-UK-1.0", "OGL-UK-2.0", "OGL-UK-3.0", "OGL-Canada-2.0", "etalab-2.0",
    "DL-DE-BY-2.0", "DL-DE-ZERO-2.0", "CDLA-Permissive-1.0", "CDLA-Permissive-2.0", "CDLA-Sharing-1.0",
    "MIT", "Apache-2.0")}
#: CC0 has only ever had one version, so CKAN's "cc-zero" and a plain "cc0" can mean only that one.
_SPDX_IDS.update({"cc-zero": "CC0-1.0", "cc0": "CC0-1.0"})

#: What CKAN portals put in the license field that names no license, or only a kind of one: "Other (Open)" from two
#: publishers is not one license, so no license type is offered for it.
_NOT_A_LICENCE = frozenset({"notspecified", "other-open", "other-pd", "other-nc", "other-at", "other-closed"})


class LicenceTypeRefused(RuntimeError):
    """Nothing was written, and the words say why. `status` is the HTTP status the route answers with."""

    def __init__(self, words: str, status: int = 409, offer: dict | None = None):
        super().__init__(words)
        self.status, self.offer = status, offer


# ── what the source states ──────────────────────────────────────────────────────────────────────────────────────

def _said(v) -> str:
    return v.strip() if isinstance(v, str) and v.strip() and v != NOT_REPORTED else ""


def web_address(v) -> str:
    """`v` when it is an http or https address with a host and no spaces or sign-in details, else ""."""
    text = _said(v)
    if not text or len(text) > MAX_ADDRESS or re.search(r"[\s<>\"\\\x00-\x1f\x7f]", text):
        return ""
    try:
        parts = urlsplit(text)
        ok = parts.scheme.lower() in ("http", "https") and bool(parts.hostname) and "@" not in parts.netloc
    except ValueError:
        return ""
    return text if ok else ""


def stated_address(ds: dict) -> str:
    """The address of the license's text as the source states it, or ""."""
    rec = ds.get("record") if isinstance(ds.get("record"), dict) else {}
    entry = next((rec[k] for k in ("dct:license", "http://purl.org/dc/terms/license", "license") if rec.get(k)), None)
    entry = entry[0] if isinstance(entry, list) and len(entry) == 1 else entry
    if isinstance(entry, dict):
        entry = entry.get("@id") or entry.get("id") or entry.get("@value")
    for v in (rec.get("license_url"), rec.get("licence_url"), rec.get(LICENCE_ADDRESS_KEY), entry, ds.get("licence_id")):
        if web_address(v):
            return web_address(v)
    return ""


def address_for(ds: dict) -> tuple[str, str]:
    """(address, where it comes from): STATED, SPDX, or ("", "") when there is none."""
    stated = stated_address(ds)
    if stated:
        return stated, STATED
    spdx = _SPDX_IDS.get(_said(ds.get("licence_id")).lower())
    return (f"https://spdx.org/licenses/{spdx}.html", SPDX) if spdx else ("", "")


def names_a_licence(ds: dict) -> bool:
    """Does the source state a license that can be identified? A license stated only as a sentence stays text."""
    lid = _said(ds.get("licence_id"))
    if not lid:
        return False
    return bool(stated_address(ds)) or lid.lower() not in (PLACEHOLDERS | _NOT_A_LICENCE)


def qualified_names(ds: dict) -> list[str]:
    """The names this license may be held under, the one a new license type gets first."""
    lid = _said(ds.get("licence_id"))
    keys = [k for k in (stated_address(ds), lid) if k]
    return [f"{QN_PREFIX}{k}" for k in dict.fromkeys(keys)]


# ── find ────────────────────────────────────────────────────────────────────────────────────────────────────────

def find(port, ds: dict) -> str:
    """The GUID of the license type held for this dataset's license, or "". A look-up that fails raises."""
    for qn in qualified_names(ds):
        guid = port.find_guid(qn, TYPE_NAME)
        if guid:
            return guid
    return ""


def _norm(text: str) -> str:
    """Words only, in any script: letters, digits and the marks that belong to them; everything else separates."""
    text = unicodedata.normalize("NFKC", text or "").casefold()
    return " ".join("".join(c if unicodedata.category(c)[0] in "LNM" else " " for c in text).split())


#: What makes one license of a family a different license, short or spelled out. Compared as a set: a name that says one
#: of these and a name that does not are never the same license.
_VARIANTS = {"share alike": r"sa|share ?alike", "non-commercial": r"nc|non ?commercial",
             "no derivatives": r"nd|no ?deriv(?:s|ative|atives)?"}


def _variants(normed: str) -> set[str]:
    return {k for k, words in _VARIANTS.items() if re.search(rf"(?:^| )(?:{words})(?: |$)", normed)}


def _names_it(name: str, wanted: str) -> bool:
    """Is `name` the license `wanted` names: the same words, or `wanted` said in it as whole words, and the same variant?
    "CC BY" is not read out of "CC BY-SA", nor "Attribution" out of "Attribution-ShareAlike"."""
    have, want = _norm(name), _norm(wanted)
    if not have or not want or _variants(have) != _variants(want):
        return False
    return have == want or (len(want) >= 3 and f" {want} " in f" {have} ")


def near_matches(ds: dict, held: list[dict], name: str = "") -> list[dict]:
    """The held license types that may be this one under another name, with why. Shown to the person, never used alone."""
    address = stated_address(ds)
    lid = _said(ds.get("licence_id"))
    known = "" if web_address(lid) else lid                      # an address is compared as an address
    out = []
    for t in held:
        why = ""
        for theirs in (web_address(t.get("url")), web_address(t.get("qualified_name", "").removeprefix(QN_PREFIX))):
            if not theirs:
                continue
            if address and _iri_key(theirs) == _iri_key(address):
                why = "the same address, written differently" if theirs != address else "the same address"
            elif known and licence_id_from_iri(theirs) == known.lower():
                why = "an address for the same license"
            if why:
                break
        title = t.get("display_name") or ""
        if not why and any(_names_it(title, w) for w in (known, name)):
            why = "a similar name"
        if why:
            out.append({"guid": t["guid"], "name": title or t.get("qualified_name", ""),
                        "qualified_name": t.get("qualified_name", ""), "address": web_address(t.get("url")), "why": why})
    return out


def _held(port) -> tuple[list[dict], str]:
    try:
        return port.license_types(), ""
    except Exception as exc:
        log.warning("open data: could not list the license types: %s", exc)
        return [], "could not check Egeria for a similar license type"


# ── the offer ───────────────────────────────────────────────────────────────────────────────────────────────────

def _stated_name(ds: dict) -> str:
    """A readable name the source gives, else the id it states. "" when it gives only an address."""
    rec = ds.get("record") if isinstance(ds.get("record"), dict) else {}
    title = _said(rec.get("license_title"))
    if title:
        return title[:MAX_NAME]
    lid = _said(ds.get("licence_id"))
    from_address = web_address(rec.get(LICENCE_ADDRESS_KEY)) != ""        # then the id is RE's reading of the address
    return "" if web_address(lid) or from_address else lid


def stated_terms(ds: dict) -> str:
    """The terms the source states in words (its license text, else its rights statement), or ""."""
    rec = ds.get("record") if isinstance(ds.get("record"), dict) else {}
    return licence_text(ds) or next((_said(rec[k]) for k in ("rights", "dct:rights") if _said(rec.get(k))), "")


def offer(ds: dict, port, typed: str = "") -> dict | None:
    """What to ask when Egeria holds no license type for this dataset's license; None when there is nothing to ask.
    `typed` is the name the person gave, compared with the held ones too."""
    if not names_a_licence(ds) or find(port, ds):
        return None
    name = _stated_name(ds)
    address, source = address_for(ds)
    held, unread = _held(port)
    return {"question_name": name or _said(ds.get("licence_id")) or address, "name": name, "needs_name": not name,
            "address": address, "address_from": source, "address_words": ADDRESS_WORDS[source],
            "terms": stated_terms(ds), "near": near_matches(ds, held, typed or name), "near_words": unread, "compared_name": typed or name,
            "qualified_name": qualified_names(ds)[0]}


# ── yes ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def body(ds: dict, name: str, address: str) -> dict:
    """The new license type: stated facts and the person's own words. No entitlement, restriction or obligation."""
    ours, source = address_for(ds)
    source = "" if not address else source if address == ours else PERSON
    extra = {"iri": stated_address(ds), "licenseIdAtSource": "" if web_address(ds.get("licence_id")) else _said(ds.get("licence_id")),
             "urlFrom": ADDRESS_WORDS[source] if source else ""}
    props = {"class": "LicenseTypeProperties", "typeName": TYPE_NAME, "qualifiedName": qualified_names(ds)[0],
             "displayName": name, "summary": SUMMARY, "description": stated_terms(ds), "url": address}
    out = {k: v for k, v in props.items() if v}
    out["additionalProperties"] = {k: v for k, v in extra.items() if v}
    return {"class": "NewElementRequestBody", "isOwnAnchor": True, "properties": out}


def _asset(port, ds: dict) -> str:
    from resource_explorer.open_data import publish

    guid = port.find_guid(publish.qualified_name(ds), publish.ASSET_TYPE)
    if not guid:
        raise LicenceTypeRefused("this dataset is not in Egeria · publish it first")
    return guid


def _not_allowed(exc: Exception) -> bool:
    from resource_explorer.egeria_outbox import is_security_refusal

    return is_security_refusal(exc)


def _link(ds: dict, port, type_guid: str, asset_guid: str, added: bool, name: str) -> dict:
    from resource_explorer.open_data import publish

    did = f"license type {name} added" if added else f"license type {name} found"
    try:
        port.link_license(type_guid, asset_guid, publish.licence_body(ds))
    except Exception as exc:
        why = "you may not link it" if _not_allowed(exc) else f"{exc}"[:240]
        return {"step": "licence", "outcome": "failed", "words": f"{did}, but not linked: {why} · {STAYS}"}
    return {"step": "licence", "outcome": "linked", "words": f"{did} and linked" if added else f"linked to the license type {name}"}


def add(ds: dict, port, *, name: str, address: str = "", seen: list[str] | None = None) -> dict:
    """The person said yes: add the license type as them and link the dataset. Returns the license step's new line.

    Looked up again first, by name and by likeness: one that appeared since the question was asked is linked (the same
    name) or shown (a near match not in `seen`), never doubled. That narrows the gap; it cannot close it."""
    if not names_a_licence(ds):
        raise LicenceTypeRefused("the source states no license that can be identified, so there is nothing to add", 422)
    name = " ".join((name or "").split())
    if not name or web_address(name):
        raise LicenceTypeRefused("give the license a readable name", 422)
    if len(name) > MAX_NAME:
        raise LicenceTypeRefused(f"the name is longer than {MAX_NAME} characters", 422)
    if (address or "").strip() and not web_address(address):
        raise LicenceTypeRefused("the address must start with http:// or https://", 422)
    address = web_address(address)
    asset_guid = _asset(port, ds)
    there = find(port, ds)
    if there:
        return _link(ds, port, there, asset_guid, False, _said(ds.get("licence_id")))
    again = offer(ds, port, typed=name) or {}
    if [n for n in again.get("near") or [] if n["guid"] not in (seen or [])]:
        raise LicenceTypeRefused("Egeria now holds a similar license type · nothing was added", offer=again)
    try:
        guid = port.create_license_type(body(ds, name, address))
    except Exception as exc:
        if _not_allowed(exc):
            return {"step": "licence", "outcome": "kept_as_property",
                    "words": f"Egeria did not let you add a license type · {STAYS}"}
        # The answer may have been lost after Egeria made it: publishing again looks it up by name.
        return {"step": "licence", "outcome": "failed",
                "words": f"the license type could not be added: {f'{exc}'[:200]} · {STAYS}"}
    return _link(ds, port, guid, asset_guid, True, name)


def use_existing(ds: dict, port, guid: str, compared_name: str = "") -> dict:
    """Link the dataset to a held license type the person picked. Only one that is still a near match is accepted, compared
    with the name the offer was made with (`compared_name`): it may be one the person typed."""
    if not names_a_licence(ds):
        raise LicenceTypeRefused("the source states no license that can be identified, so there is nothing to link", 422)
    held, unread = _held(port)
    if unread:
        raise LicenceTypeRefused(f"{unread} · nothing was linked", 502)
    pick = next((n for n in near_matches(ds, held, compared_name or _stated_name(ds)) if n["guid"] == guid), None)
    if pick is None:
        raise LicenceTypeRefused("that license type is no longer a match in Egeria · publish again to see what is there")
    return _link(ds, port, guid, _asset(port, ds), False, pick["name"])


def record(registry, ds: dict, step: dict) -> dict | None:
    """The dataset's publish proof with its license line replaced, stored as the newest proof."""
    from datetime import datetime

    from resource_explorer.open_data import publish

    old = publish.latest_proof(registry, ds["slug"])
    if not old:
        return None
    steps = [step if s["step"] == "licence" else s for s in old["steps"]]
    proof = {**old, "steps": steps, "at": datetime.utcnow().isoformat(timespec="seconds") + "Z",
             "complete": bool((old.get("read_back") or {}).get("matched")) and all(s["outcome"] != "failed" for s in steps)}
    registry.record_step_run(ds["slug"], publish.STEP_KEY, proof["at"], entity_type=publish.ENTITY_TYPE,
                             source="egeria-published", executor="local", metrics=proof)
    return proof
