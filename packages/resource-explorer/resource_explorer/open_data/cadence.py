"""The update cadence a publisher states (DCAT `accrualPeriodicity`), read as the days between updates.

Three forms occur: an ISO 8601 duration ("P1M", "R/P1M", the repeating-interval form), a Dublin Core Collection Description Frequency
IRI ("http://purl.org/cld/freq/monthly"), and a plain word ("Monthly"). A month is a twelfth of 365 days, rounded (30; a quarter 91), a year 365: a cadence is read
to the day, because the modified dates it is compared with are. A stated cadence that is not an interval (irregular, continuous, as
needed, unknown, or a word RE does not know) is kept as stated, with `days` None: stated, and not judged.
"""
from __future__ import annotations

import re
from typing import NamedTuple

from resource_explorer.open_data.absence import NOT_REPORTED


class Cadence(NamedTuple):
    days: float | None      # days between updates; None when the stated cadence is not an interval
    label: str              # the cadence in words
    raw: str                # as the publisher stated it


_ISO = re.compile(r"^(?:R\d*/)?P(?:(\d+)Y)?(?:(\d+)M)?(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?)?$")
_IRI = re.compile(r"^https?://purl\.org/cld/freq/([A-Za-z]+)/?$", re.IGNORECASE)

_WORDS: dict[str, float | None] = {
    "daily": 1, "weekly": 7, "biweekly": 14, "bi-weekly": 14, "fortnightly": 14, "monthly": 30, "bimonthly": 61, "quarterly": 91,
    "semiannual": 182, "semiannually": 182, "biannual": 182, "semi-annual": 182, "annual": 365, "annually": 365, "yearly": 365,
    "biennial": 730, "biennially": 730, "triennial": 1095, "triennially": 1095,
    "continuous": None, "continuously": None, "irregular": None, "as needed": None, "asneeded": None,
    "as_needed": None, "continual": None, "not planned": None, "not_planned": None, "ad hoc": None, "ad-hoc": None,
}

#: Stated cadences known to name no interval, as opposed to words this module cannot read.
NOT_INTERVALS = frozenset(w for w, days in _WORDS.items() if days is None)

#: Words a portal puts in the cadence field that state none: read as no cadence stated, with the raw word noted (like E1-1's licence words).
PLACEHOLDERS = frozenset({"unknown", "none", "n/a", "na", "tbd", "null", "nil", "not specified", "not stated", "unspecified",
                          "not available", "not applicable", "other", "-", "?"})


#: The fields of the publisher's record the cadence is read from, in order: DCAT's own, then two portals' own fields
#: (`frequency`, open.canada.ca; `nhs_frequency`, opendata.nhs.scot).
PORTAL_FIELDS = ("frequency", "nhs_frequency")
READ_FIELDS = ("accrualPeriodicity", *PORTAL_FIELDS)
_CADENCE_NAMES = ("frequency", "periodicity", "cadence")
_SHOWN_MAX = 80


def _local_name(key) -> str:
    """The last part of a field name ("dct:accrualPeriodicity", "http://purl.org/dc/terms/accrualPeriodicity" -> "accrualPeriodicity")."""
    return re.split(r"[/#:]", str(key))[-1]


def _shown(value) -> str | None:
    """A field's value for a sentence, or None when the field is empty or holds a placeholder (it then states no cadence)."""
    if isinstance(value, list) and len(value) == 1:
        value = value[0]
    if isinstance(value, dict):
        value = value.get("@id") or value.get("@value") or ("a structured value" if value else None)
    elif isinstance(value, list):
        value = "several values" if value else None
    if value is None or isinstance(value, bool) or value == NOT_REPORTED:
        return None
    text = " ".join(str(value).split())
    if not text or placeholder_of(text):
        return None
    return text if len(text) <= _SHOWN_MAX else text[:_SHOWN_MAX - 1] + "…"


def stated_cadence(record, fields: tuple[str, ...] = READ_FIELDS) -> str | None:
    """The cadence the record states, as written: the first of `fields` that holds plain text and is not a placeholder. When only
    placeholders are there, the first of those (it states none, and the caller can say so); None when there is no plain text."""
    if not isinstance(record, dict):
        return None
    texts = [v for v in (record.get(f) for f in fields) if isinstance(v, str) and v.strip() and v != NOT_REPORTED]
    return next((t for t in texts if not placeholder_of(t)), texts[0] if texts else None)


def unread_cadence_fields(record) -> list[tuple[str, str]]:
    """The fields of a publisher's record that are NAMED like an update cadence and that the cadence check does not read, each with its
    value for display: a portal's own field that is not one of `READ_FIELDS`, a CKAN extra, a prefixed or full-IRI `accrualPeriodicity`,
    or one of `READ_FIELDS` that is not plain text. It interprets none of them: it is what lets the check say "not read" instead of
    "not stated". Looks at the record's own fields, its CKAN `extras`, and a repository descriptor held in it; not at single files."""
    if not isinstance(record, dict):
        return []
    fields = list(record.items())
    fields += [(e.get("key"), e.get("value")) for e in record.get("extras") or [] if isinstance(e, dict)]
    if isinstance(record.get("descriptor"), dict):
        fields += list(record["descriptor"].items())
    found: dict[str, str] = {}
    for key, value in fields:
        if not key or str(key).startswith("_") or (key in READ_FIELDS and value is record.get(key) and isinstance(value, str)):
            continue
        if any(n in _local_name(key).lower() for n in _CADENCE_NAMES):
            shown = _shown(value)
            if shown is not None:
                found.setdefault(str(key), shown)
    return list(found.items())


def placeholder_of(raw) -> str | None:
    """The raw word when the field holds a placeholder, else None."""
    return raw.strip() if isinstance(raw, str) and raw.strip().lower() in PLACEHOLDERS else None


def parse_cadence(raw) -> Cadence | None:
    """The stated cadence, or None when the publisher stated none (not a string, empty, or not reported)."""
    if not isinstance(raw, str) or not raw.strip() or raw == NOT_REPORTED:
        return None
    text = raw.strip()
    if text.lower() in PLACEHOLDERS:
        return None
    iri = _IRI.match(text)
    word = (iri.group(1) if iri else text).lower()
    if word in _WORDS:
        days = _WORDS[word]
        return Cadence(float(days) if days is not None else None, word, raw)
    m = _ISO.match(text.upper())
    if m and any(m.groups()):
        years, months, weeks, days, hours, minutes = (int(g) if g else 0 for g in m.groups())
        total = years * 365 + round(months * 365 / 12) + weeks * 7 + days + hours / 24 + minutes / 1440
        if total > 0:
            return Cadence(float(total), f"every {total:g} days", raw)
    return Cadence(None, text, raw)
