"""The period and the places a publisher's record states, read from the record alone.

Kept twice, word for word: `resource_explorer/open_data/stated_coverage.py` and
`trellis_analytics_re/open_data_stated.py` (the library cannot import Resource Explorer). A test pins the two files equal, so
change both. Standard library only, for that reason.

Where they are read: CKAN `extras`, then DCAT's own `temporal` and `spatial` (JSON-LD, prefixed or full, and Project Open Data's
data.json). A period is given as "<start> to <end>". Only a plain name is a place. A web address, a bounding box or a structure is
NOT READ, which is not the same as not stated: `unread_period` and `unread_places` name the field.
"""
from __future__ import annotations

import re
from typing import Any

SPAN_KEYS = ("temporal_coverage", "time_period", "temporal")
START_KEYS = ("temporal_start", "temporal_coverage_start", "temporal_coverage_from", "time_period_start")
END_KEYS = ("temporal_end", "temporal_coverage_end", "temporal_coverage_to", "time_period_end")
PLACE_KEYS = ("spatial_coverage", "geographic_coverage", "spatial_text", "spatial", "geographic_location")
#: The dates of a period that JSON-LD keeps in a node of its own, put on the record by the DCAT adapter when it reads the feed.
LINKED_PERIOD = "_temporal"
#: Words a portal puts in a field that states nothing (`cadence.PLACEHOLDERS`).
PLACEHOLDERS = frozenset({"unknown", "none", "n/a", "na", "tbd", "null", "nil", "not specified", "not stated", "unspecified",
                          "not available", "not applicable", "other", "-", "?", "not_reported"})

_DATE = r"(?:1[89]|20)\d\d(?:-(?:0[1-9]|1[0-2])(?:-(?:0[1-9]|[12]\d|3[01]))?)?"
_ONE = re.compile(rf"({_DATE})(?:T[\d:.]+(?:Z|[+-]\d\d:?\d\d)?)?")
_BETWEEN = re.compile(r"\s*/\s*|\s+to\s+|\s+[-–]\s+|\s*–\s*", re.IGNORECASE)
_YEARS = re.compile(r"((?:1[89]|20)\d\d)-((?:1[89]|20)\d\d)")
_PERIOD_NAMES = ("temporal", "time_period", "timeperiod", "periodoftime", "period_of_time")
_PLACE_NAMES = ("spatial", "geographic", "bbox", "boundingbox", "bounding_box")
#: Fields named like a period or a place that say something else about it.
_NOT_COVERAGE = re.compile(r"resolution|granularity|representation|reference|accuracy|consistency|srs|crs", re.IGNORECASE)
_SHOWN_MAX = 80


def _local(key: Any) -> str:
    return re.split(r"[/#:]", str(key))[-1]


def _extras(record: dict) -> list[tuple[str, Any]]:
    return [(str(e.get("key") or ""), e.get("value")) for e in record.get("extras") or [] if isinstance(e, dict)]


def _extra(record: dict, keys: tuple[str, ...]) -> str | None:
    return next((str(v).strip() for k, v in _extras(record) if k.lower() in keys and str(v or "").strip()), None)


def _own(record: dict, name: str) -> list:
    """The values of the record's own DCAT field, however its name is written ("temporal", "dct:temporal", the full address)."""
    out: list = []
    for key, value in record.items():
        if not str(key).startswith("_") and _local(key) == name and value is not None:
            out += value if isinstance(value, list) else [value]
    return out


def _literal(value: Any) -> Any:
    return value["@value"] if isinstance(value, dict) and "@value" in value else value


def _date(value: Any) -> str | None:
    value = value[0] if isinstance(value, list) and len(value) == 1 else value
    m = _ONE.fullmatch(str(_literal(value)).strip()) if isinstance(_literal(value), (str, int)) else None
    return m[1] if m else None


def _period_of_text(text: str) -> tuple[str, str] | None:
    """(period, side) of a period written as dates, None for any other text. `side` is "start" or "end" when the other is left open."""
    text = text.strip()
    years = _YEARS.fullmatch(text)
    parts = list(years.groups()) if years else _BETWEEN.split(text)
    if len(parts) == 1:
        one = _date(parts[0])
        return (one, "") if one else None
    if len(parts) != 2:
        return None
    start, end = _date(parts[0]), _date(parts[1])
    if start and end:
        return (f"{start} to {end}", "") if start[:len(end)] <= end[:len(start)] else None
    if start and parts[1].strip() in ("", ".."):
        return start, "start"
    if end and parts[0].strip() in ("", ".."):
        return end, "end"
    return None


def _period_of(value: Any) -> tuple[str, str] | None:
    """The period one DCAT value states: dates as text, or a node with a start date, an end date or both."""
    value = _literal(value)
    if isinstance(value, (str, int)) and not isinstance(value, bool):
        return _period_of_text(str(value))
    if not isinstance(value, dict):
        return None
    ends = {}
    for key, date in value.items():
        if _local(key) in ("startDate", "endDate") and date not in (None, "", []):
            ends[_local(key)] = _date(date)
    start, end = ends.get("startDate"), ends.get("endDate")
    if not ends or None in ends.values():            # none given, or one that is given and cannot be read
        return None
    if start and end:
        return _period_of_text(f"{start}/{end}")
    return (start, "start") if start else (end, "end")


def stated_period(record: Any) -> tuple[str, str] | None:
    """(period, side) as the record states it, or None. `side` is "start" or "end" when only that date is stated, else ""."""
    if not isinstance(record, dict):
        return None
    span, start, end = _extra(record, SPAN_KEYS), _extra(record, START_KEYS), _extra(record, END_KEYS)
    if start and end:
        return f"{start} to {end}", ""
    if span:
        return _period_of_text(span) or (span, "")          # an extra's own words are kept as written
    if start or end:
        return (start, "start") if start else (end, "end")
    values = _own(record, "temporal")
    linked = record.get(LINKED_PERIOD)
    values = linked if isinstance(linked, list) and linked else values
    return _period_of(values[0]) if len(values) == 1 else None      # several periods are not one period


def _is_place_name(value: Any) -> bool:
    """A plain name: words, and not an address, coordinates or a structure written as text."""
    if not isinstance(value, str) or not value.strip() or value.strip().lower() in PLACEHOLDERS:
        return False
    text = value.strip()
    if re.match(r"[a-z][a-z0-9+.-]*:\S|www\.|_:|[{\[<]", text, re.IGNORECASE):
        return False
    if re.match(r"(?:SRID|(?:MULTI)?(?:POINT|POLYGON|LINESTRING)|ENVELOPE|BBOX|BOX)\b.*[\d(]", text, re.IGNORECASE):
        return False
    return bool(re.search(r"[^\W\d_]{2}", text)) and not re.search(r"\d+\.\d+", text)


def stated_places(record: Any) -> str | None:
    """The places the record states by name, as written, or None."""
    if not isinstance(record, dict):
        return None
    for key, value in _extras(record):
        if key.lower() in PLACE_KEYS and _is_place_name(value):
            return value.strip()
    values = [_literal(v) for v in _own(record, "spatial")]
    return ", ".join(v.strip() for v in values) if values and all(_is_place_name(v) for v in values) else None


def _shown(value: Any) -> str | None:
    """A field's value for a sentence; None when it states nothing."""
    value = value[0] if isinstance(value, list) and len(value) == 1 else value
    value = _literal(value)
    if isinstance(value, dict):
        if not value:
            return None
        ref = value.get("@id")
        value = ref if isinstance(ref, str) and len(value) == 1 else "a structured value"
    elif isinstance(value, list):
        value = "several values" if value else None
    if value is None or isinstance(value, bool) or not str(value).strip() or str(value).strip().lower() in PLACEHOLDERS:
        return None
    text = " ".join(str(value).split())
    if text.startswith("_:"):
        return "kept in a linked entry"
    if text.startswith(("{", "[")):
        return "a structured value"
    return text if len(text) <= _SHOWN_MAX else text[:_SHOWN_MAX - 1] + "…"


def _unread(record: Any, names: tuple[str, ...]) -> list[tuple[str, str]]:
    if not isinstance(record, dict):
        return []
    found: dict[str, str] = {}
    for key, value in [*record.items(), *_extras(record)]:
        name = _local(key).lower()
        if not key or str(key).startswith("_") or _NOT_COVERAGE.search(name) or not any(n in name for n in names):
            continue
        shown = _shown(value)
        if shown is not None:
            found.setdefault(str(key), shown)
    return list(found.items())


def unread_period(record: Any) -> list[tuple[str, str]]:
    """The fields that state something about the period when `stated_period` read none: [(field, value for display)]."""
    return [] if stated_period(record) else _unread(record, _PERIOD_NAMES)


def unread_places(record: Any) -> list[tuple[str, str]]:
    """The fields that state something about the place when `stated_places` read none: [(field, value for display)]."""
    return [] if stated_places(record) else _unread(record, _PLACE_NAMES)


def period_needs_scout(record: Any) -> bool:
    """The period is in a linked entry that was not kept when the record was read: scouting the dataset again keeps it."""
    if not isinstance(record, dict) or record.get(LINKED_PERIOD) or stated_period(record):
        return False
    refs = [v.get("@id") if isinstance(v, dict) and len(v) == 1 else v for v in _own(record, "temporal")]
    return any(isinstance(r, str) and r.startswith("_:") for r in refs)
