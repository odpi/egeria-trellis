"""The fit row and the winnow on scouted open-data columns (design §2, §4; OD2).

A data request has six dimensions (subjects, period, places, license needs, format needs, size ceiling). For each
dataset the fit row has one cell per dimension that can be compared, and every cell is one of five things:

  fits             the dataset states what the request needs;
  fits_in_part     the dataset states some of it (the words say which part): never dropped, never passed;
  does_not_fit     the dataset states something that rules it out (the ONLY way a row is dropped);
  could_not_check  the dataset states nothing to compare against, or nothing this can read (never dropped, never passed);
  not_stated       the REQUEST states no need on that dimension (so there is nothing to compare, and the cell says so).

A request with no license need stated is not "any license": the cell reads "license need not stated" and the row is
never passed on it. A row passes only when every cell is `fits`. Nothing here calls out; it reads the stored columns.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from resource_explorer.open_data import places as place_names
from resource_explorer.open_data import stated_coverage
from resource_explorer.open_data.absence import NOT_REPORTED
from resource_explorer.open_data.cadence import PORTAL_FIELDS, placeholder_of, stated_cadence

FITS_IN_PART = "fits_in_part"
FITS, DOES_NOT_FIT, COULD_NOT_CHECK, NOT_STATED = "fits", "does_not_fit", "could_not_check", "not_stated"
PASSES, DROPPED, OPEN = "passes", "dropped", "open"       # row verdicts: OPEN = nothing rules it out, not all cells fit

_YEAR = re.compile(r"(?<!\d)(1[89]\d\d|20\d\d)(?!\d)")


@dataclass
class DataRequest:
    subjects: list[str] = field(default_factory=list)
    period: str = ""                          # "2019-2023" or "2021"
    places: list[str] = field(default_factory=list)
    need_commercial: bool | None = None       # True = commercial use needed; None = not stated
    need_share_alike_free: bool | None = None  # True = share-alike licenses are not acceptable; None = not stated
    formats: list[str] = field(default_factory=list)
    max_size_bytes: int | None = None

    @classmethod
    def from_dict(cls, d: dict | None) -> "DataRequest":
        d = d or {}
        listy = lambda v: [str(x).strip() for x in (v if isinstance(v, list) else str(v or "").replace(";", ",").split(",")) if str(x).strip()]  # noqa: E731
        lic = d.get("licence") or d.get("license") or {}
        return cls(
            subjects=listy(d.get("subjects")), period=str(d.get("period") or "").strip(), places=listy(d.get("places")),
            need_commercial=True if (lic.get("commercial") is True) else None,
            need_share_alike_free=True if (lic.get("share_alike") is False) else None,
            formats=[f.upper() for f in listy(d.get("formats"))],
            max_size_bytes=int(d["max_size_bytes"]) if str(d.get("max_size_bytes") or "").isdigit() else None)


def _years(text: str) -> tuple[int, int] | None:
    found = [int(y) for y in _YEAR.findall(text or "")]
    return (min(found), max(found)) if found else None


def _extra(record: dict, *keys: str):
    wanted = {k.lower() for k in keys}
    for item in record.get("extras") or []:
        if isinstance(item, dict) and str(item.get("key", "")).lower() in wanted and str(item.get("value") or "").strip():
            return str(item["value"]).strip()
    return None


_MONTH = r"(?:january|february|march|april|may|june|july|august|september|october|november|december)"
#: The one shape read as a start: "Covers <what> since <when>.", the whole sentence, with nothing after the year. Any other
#: sentence with a "since" in it may date something else, such as a method, a closure or an exclusion.
_COVERS_SINCE = re.compile(r"(?:(?:the|this|these)\s+)?(?:(?:data\s?set|data|publication|resource)\s+)?covers?\s+(?P<what>[^,;:()]+?)\s+since\s+(?:the\s+)?"
                           r"(?:(?:financial|calendar)\s+year\s+|(?:week|month|quarter)\s+ending\s+)?(?:\d{1,2}\s+)?"
                           rf"(?:{_MONTH}\s+)?(?P<year>(?:1[89]|20)\d\d)(?:[/-]\d\d(?:\d\d)?)?\s*\.?", re.IGNORECASE)
#: In <what>, words that let the date belong to the things covered and not to the data: "hospitals open since 1948",
#: "practices that closed since 2015", "patients registered in Fife since 2010".
_DATES_SOMETHING_ELSE = re.compile(
    r"\b(?:not|no|never|except\w*|exclu\w*|chang\w*|revis\w*|updat\w*|method\w*|defin\w*|publish\w*|who|whom|whose|which|that|where|when|as|"
    r"has|have|had|is|are|was|were|be|been|being|open|active|new|existing|alive|resident|live|current\w*)\b"
    r"|\b\w+(?:ed|en|ing)(?=\s+(?:in|at|by|with|from|to|on|for|under|within|across|and|or)\b|\s*$)", re.IGNORECASE)


def coverage_statement(record: dict) -> str | None:
    """What a portal says the data covers, as a free sentence in its own field (`nhs_coverage`, opendata.nhs.scot). It may name a
    place, a period, a population or none of them, so it is shown as written and never reported as a place."""
    value = record.get("nhs_coverage") if isinstance(record, dict) else None
    text = " ".join(value.split()) if isinstance(value, str) else ""
    return text if text and text != NOT_REPORTED and not placeholder_of(text) else None


def _stated_since(record: dict) -> str | None:
    """"since 2014" when the coverage text has one "since" and its sentence plainly says what the data covers and from when; None
    otherwise. A start can rule a dataset out, so a doubtful sentence is shown as written and no year is taken from it."""
    text = coverage_statement(record) or ""
    if len(re.findall(r"\bsince\b", text, re.IGNORECASE)) != 1:
        return None
    sentence = next(s for s in re.split(r"(?<=[.;])\s+", text) if re.search(r"\bsince\b", s, re.IGNORECASE))
    m = _COVERS_SINCE.fullmatch(sentence.strip())
    return f"since {m['year']}" if m and not _DATES_SOMETHING_ELSE.search(m["what"]) else None


def coverage_side(record: dict) -> str:
    """"start" or "end" when the record states only that side of its period (CKAN's temporal_start with no end, a sentence's "since
    2000"), so its one date is not read as a whole year; "" otherwise. `coverage_of` gives the one date alone."""
    record = record if isinstance(record, dict) else {}
    stated = stated_coverage.stated_period(record)
    return stated[1] if stated else "start" if _stated_since(record) else ""


def coverage_unread(record: dict) -> dict[str, str]:
    """Why a period or a place that the record states was not read, in words: {"period": .., "places": ..}, only the ones there are.
    "Not read" is not "not stated": the field is named."""
    out = {}
    for key, name, unread in (("period", "period", stated_coverage.unread_period(record)),
                              ("places", "place", stated_coverage.unread_places(record))):
        if unread and not (key == "period" and _stated_since(record)):
            said = "; ".join(f"{field}: {value}" for field, value in unread)
            out[key] = f"coverage {name} not read: the publisher's record has {said}, which this check does not read"
    if "period" in out and stated_coverage.period_needs_scout(record):
        out["period"] = ("coverage period not read: the publisher's record has it in a linked entry that was not kept; "
                         "scout this dataset again to read it")
    return out


def coverage_of(record: dict) -> dict:
    """Coverage and cadence AS THE PORTAL STATES THEM in the publisher's record; `NOT_REPORTED` for each it does not."""
    record = record if isinstance(record, dict) else {}
    stated = stated_coverage.stated_period(record)
    period = stated[0] if stated else _stated_since(record) or NOT_REPORTED
    place = stated_coverage.stated_places(record)
    cadence = _extra(record, "update_frequency", "frequency", "accrual_periodicity")
    if not cadence:
        own = stated_cadence(record, PORTAL_FIELDS)
        cadence = own if own and not placeholder_of(own) else None
    tags = [t.get("name") or t.get("display_name") for t in record.get("tags") or [] if isinstance(t, dict)]
    return {"period": period, "places": place or NOT_REPORTED, "cadence": cadence or NOT_REPORTED,
            "tags": [t for t in tags if t] or NOT_REPORTED}


def _cell(status: str, words: str) -> dict:
    return {"status": status, "words": words}


def _license_cell(ds: dict, req: DataRequest) -> dict:
    if req.need_commercial is None and req.need_share_alike_free is None:
        return _cell(NOT_STATED, "license need not stated")
    lic = ds.get("licence") or {}
    problems, unknown = [], []
    if req.need_commercial:
        v = lic.get("commercial", NOT_REPORTED)
        (unknown if v == NOT_REPORTED else problems if v is False else []).append("commercial use")
    if req.need_share_alike_free:
        v = lic.get("share_alike", NOT_REPORTED)
        (unknown if v == NOT_REPORTED else problems if v is True else []).append("share-alike")
    problems, unknown = [p for p in problems if p], [u for u in unknown if u]
    lid = ds.get("licence_id")
    named = "no license reported" if lid == NOT_REPORTED else lid
    if problems:
        return _cell(DOES_NOT_FIT, f"{named}: " + ("share-alike, which the request cannot accept" if "share-alike" in problems
                                                   else "commercial use not allowed"))
    if unknown:
        return _cell(COULD_NOT_CHECK, f"could not check {', '.join(unknown)}: {named}")
    return _cell(FITS, f"{named} meets the stated license needs")


def _format_cell(ds: dict, req: DataRequest) -> dict:
    if not req.formats:
        return _cell(NOT_STATED, "format need not stated")
    have = ds.get("formats")
    if have in (NOT_REPORTED, None, []):
        return _cell(COULD_NOT_CHECK, "the portal lists no formats")
    have_up = {str(f).upper() for f in have}
    hit = sorted(have_up & set(req.formats))
    return _cell(FITS, f"offers {', '.join(hit)}") if hit else _cell(
        DOES_NOT_FIT, f"offers {', '.join(sorted(have_up))}, not {', '.join(req.formats)}")


def _size_cell(ds: dict, req: DataRequest) -> dict:
    if req.max_size_bytes is None:
        return _cell(NOT_STATED, "size ceiling not stated")
    size = ds.get("size")
    if size in (NOT_REPORTED, None, ""):
        return _cell(COULD_NOT_CHECK, "the portal states no size")
    return _cell(FITS if int(size) <= req.max_size_bytes else DOES_NOT_FIT, f"{int(size)} bytes against a ceiling of {req.max_size_bytes}")


def _period_cell(cov: dict, req: DataRequest, side: str = "", unread: str = "") -> dict:
    if not req.period:
        return _cell(NOT_STATED, "period not stated")
    want = _years(req.period)
    if want is None:
        return _cell(COULD_NOT_CHECK, f"the requested period '{req.period}' names no year to compare")
    if cov["period"] == NOT_REPORTED:
        return _cell(COULD_NOT_CHECK, unread or "the portal states no coverage period")
    have = _years(cov["period"])
    if have is None:
        return _cell(COULD_NOT_CHECK, f"the portal's coverage '{cov['period']}' names no year to compare")
    if side:        # one date only: it can rule the dataset out, but the side that is not stated cannot be checked
        if side == "start" and want[1] < have[0]:
            return _cell(DOES_NOT_FIT, f"starts in {have[0]}, after {want[0]}-{want[1]}")
        if side == "end" and want[0] > have[1]:
            return _cell(DOES_NOT_FIT, f"ends in {have[1]}, before {want[0]}-{want[1]}")
        return _cell(COULD_NOT_CHECK, f"starts in {have[0]}; the portal states no end" if side == "start"
                     else f"ends in {have[1]}; the portal states no start")
    covers = f"covers {have[0]}-{have[1]}"
    first, last = max(have[0], want[0]), min(have[1], want[1])
    if first > last:
        return _cell(DOES_NOT_FIT, f"{covers}, outside {want[0]}-{want[1]}")
    if (first, last) == want:
        return _cell(FITS, covers)
    return _cell(FITS_IN_PART, f"in part, {f'{first} to {last}' if first != last else f'{first} only'} ({covers})")


def _place_cell(cov: dict, req: DataRequest, statement: str | None = None, unread: str = "") -> dict:
    if not req.places:
        return _cell(NOT_STATED, "place not stated")
    stated = cov["places"]
    if stated == NOT_REPORTED and statement:       # a sentence: it can name the place, but its silence rules nothing out
        named = [p for p in req.places if place_names.named_in(p, statement)]
        if named and not re.search(r"\b(?:not|except\w*|exclu\w*|outside)\b", statement, re.IGNORECASE):
            if len(named) == len(req.places):
                return _cell(FITS, f"the portal's coverage sentence names {', '.join(named)}")
            missing = [p for p in req.places if p not in named]
            return _cell(COULD_NOT_CHECK, f"the portal's coverage sentence names {', '.join(named)}; could not tell for {', '.join(missing)}")
        return _cell(COULD_NOT_CHECK, "the portal states its coverage as a sentence, which does not settle the place")
    if stated == NOT_REPORTED:
        return _cell(COULD_NOT_CHECK, unread or "the portal states no coverage place")
    # A worldwide statement covers any place (project owner, 2026-10-30): a row is dropped only on a stated mismatch.
    if place_names.GLOBAL.search(stated) and not place_names.EXCEPT.search(stated):
        return _cell(FITS, f"covers {', '.join(req.places)} (global)")
    found = {p: place_names.compare(p, stated) for p in req.places}
    of = lambda *kinds: [p for p, (kind, _) in found.items() if kind in kinds]  # noqa: E731
    if of(place_names.UNKNOWN):
        return _cell(COULD_NOT_CHECK, f"states {stated}; could not tell whether that covers {', '.join(of(place_names.UNKNOWN))}")
    if len(of(place_names.SAME)) == len(found):
        return _cell(FITS, f"states {stated}")
    if len(of(place_names.DIFFERENT)) == len(found):
        return _cell(DOES_NOT_FIT, f"states {stated}, not {', '.join(req.places)}")
    parts = [found[p][1] if len(found) == 1 else f"{p}: {found[p][1]}" for p in of(place_names.PART)]
    said = of(place_names.SAME) + parts + [f"not {p}" for p in of(place_names.DIFFERENT)]
    return _cell(FITS_IN_PART, f"in part, {'; '.join(said)} (states {stated})")


def fit_row(ds: dict, req: DataRequest) -> dict:
    cov, unread = coverage_of(ds.get("record") or {}), coverage_unread(ds.get("record") or {})
    cells = {"license": _license_cell(ds, req), "format": _format_cell(ds, req), "size": _size_cell(ds, req),
             "period": _period_cell(cov, req, coverage_side(ds.get("record")), unread.get("period", "")),
             "place": _place_cell(cov, req, coverage_statement(ds.get("record")), unread.get("places", ""))}
    statuses = {c["status"] for c in cells.values()}
    verdict = DROPPED if DOES_NOT_FIT in statuses else PASSES if statuses == {FITS} else OPEN
    return {"slug": ds["slug"], "title": ds["title"], "identifier": ds["identifier"], "coverage": cov, "cells": cells, "verdict": verdict}


def winnow(datasets: list[dict], req: DataRequest) -> dict:
    """Every row with its verdict, and the sentence that says what was dropped and why. A dropped row is KEPT in
    `rows` (verdict `dropped`) so the screen can list it; it is never silently removed."""
    rows = [fit_row(d, req) for d in datasets]
    dropped = [r for r in rows if r["verdict"] == DROPPED]
    opened = [r for r in rows if r["verdict"] == OPEN]
    why: dict[str, list[str]] = {}
    for r in dropped:
        for dim, c in r["cells"].items():
            if c["status"] == DOES_NOT_FIT:
                why.setdefault(dim, []).append(r["title"] if isinstance(r["title"], str) else r["slug"])
    parts = [f"{len(v)} dropped on {dim} ({', '.join(v)})" for dim, v in why.items()]
    return {"rows": rows, "dropped": len(dropped), "open": len(opened), "passes": len(rows) - len(dropped) - len(opened),
            "summary": "; ".join(parts) if parts else "none dropped",
            "could_not_check": sum(1 for r in rows if any(c["status"] == COULD_NOT_CHECK for c in r["cells"].values()))}


# ── Q-0011: overlap with data already held ────────────────────────────────────

def _tokens(ds: dict) -> set[str]:
    cov = coverage_of(ds.get("record") or {})
    text = str(ds["title"] if ds["title"] != NOT_REPORTED else "") + " " + " ".join(cov["tags"] if cov["tags"] != NOT_REPORTED else [])
    return {t for t in re.findall(r"[a-z0-9]{3,}", text.lower())}


def overlap(ds: dict, held: list[dict], threshold: float = 0.5) -> dict:
    """"may duplicate <slug>" when another HELD open-data dataset shares at least `threshold` of its title and tag words.
    Scope is said in the answer: only open data held here is compared; registered resources and Egeria are not."""
    mine = _tokens(ds)
    others = [h for h in held if h["slug"] != ds["slug"]]
    if not mine:
        return {"status": COULD_NOT_CHECK, "words": "could not check: the dataset has no title or tags to compare",
                "matches": [], "compared": len(others)}
    matches = []
    for h in others:
        theirs = _tokens(h)
        if theirs and len(mine & theirs) / len(mine | theirs) >= threshold:
            matches.append(h["slug"])
    scope = f"compared with {len(others)} other open-data dataset{'s' if len(others) != 1 else ''} held here; registered resources and Egeria are not compared yet"
    if matches:
        return {"status": "may_duplicate", "words": f"may duplicate {', '.join(matches)} ({scope})", "matches": matches, "compared": len(others)}
    return {"status": "none_found", "words": f"no overlap found ({scope})", "matches": [], "compared": len(others)}
