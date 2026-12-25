"""od_scope: what does this dataset really cover? The scope its publisher states, beside the scope its own values show.

Input is what is already stored: the dataset's record (the stated period and place, read by `fit.coverage_of`) and its
newest profile (`profile.STEP_KEY`), whose profiled distributions carry `scope_facts` (`scope_facts.py`). No portal call
and no file read: a dataset whose profile has not run is `not_measured`, saying to run Open Data Profile first.

Rules, each with a test (tests/test_open_data_scope.py):

* **the period** is read from ONE date column, named: of the date columns in the profiled files, the one with the most
  real dates (placeholders left out), a column named like a date first on a tie. The others are listed with their own
  ranges, never folded into one;
* **placeholder dates** are left out of the period and counted, by value (`scope_facts.PLACEHOLDER_DATES`);
* **a part read gives "at least"**: when a profiled file was read in part, or a data distribution was not profiled, the
  found period and places are what was read, and what was not read is named with its reason;
* **the place** is the latitude and longitude limits and the place codes found;
* **stated and found side by side**, with a verdict per facet: `agree`, `differ` (found reaches outside the stated, or,
  on a whole read, falls short of it by more than one step of its grain), `nothing_stated`, `nothing_found` (read, and
  none in the data: a real absence) or `could_not_tell` (with the reason);
* a found period is also given under the keys DataScope uses (`dataCoverageStartTime`, `dataCoverageEndTime`), so a later
  publish reads the same names the database coverage uses.

The STORED result is the dataset's facts only, shared by everyone who can see the dataset.
"""
from __future__ import annotations

import re

from resource_explorer.open_data import analyses
from resource_explorer.open_data.absence import NOT_REPORTED

ANALYSIS_ID = "od_scope"

AGREE, DIFFER, NOTHING_STATED, NOTHING_FOUND, COULD_NOT_TELL = (
    "agree", "differ", "nothing_stated", "nothing_found", "could_not_tell")

_DATE = re.compile(r"(?<!\d)(\d{4})(?:-(\d{2}))?(?:-(\d{2}))?(?!\d)")


def _profile(registry, slug: str) -> dict | None:
    from resource_explorer.open_data import profile

    rows = registry.query_step_runs(slug=slug, step_key=profile.STEP_KEY, entity_type=profile.ENTITY_TYPE, limit=1)
    return (rows[0].get("metrics") or None) if rows else None


def _stated_bounds(text: str) -> tuple[str, str] | None:
    """The earliest and latest date a stated period names, each as written to its own precision (YYYY, YYYY-MM or
    YYYY-MM-DD). None when it names no year."""
    found = ["-".join(p for p in m.groups() if p) for m in _DATE.finditer(text or "")]
    found = [f for f in found if 1000 <= int(f[:4]) <= 2999]
    return (min(found), max(found)) if found else None


def _start_of(text: str) -> str:
    return (text + "-01-01")[:10] if len(text) == 4 else (text + "-01")[:10] if len(text) == 7 else text[:10]


def _end_of(text: str) -> str:
    import calendar

    if len(text) == 4:
        return f"{text}-12-31"
    if len(text) == 7:
        y, m = int(text[:4]), int(text[5:7])
        return f"{text}-{calendar.monthrange(y, m)[1]:02d}"
    return text[:10]


def _choose(columns: list[dict]) -> dict | None:
    from resource_explorer.surveyors.database.db_derived import _name_suggests_date

    usable = [c for c in columns if c.get("earliest")]
    if not usable:
        return None
    return max(usable, key=lambda c: (c["dated"] - sum(c.get("placeholders", {}).values()),
                                      _name_suggests_date(c["column_name"]), c["column_name"]))


def _one_side_verdict(side: str, stated: tuple[str, str], found: dict) -> dict:
    said = stated[0]
    f_start, f_end = _start_of(str(found["earliest"])), _end_of(str(found["latest"]))
    if side == "start" and f_start < _start_of(said):
        return {"verdict": DIFFER, "words": f"the data starts before the stated start ({said})"}
    if side == "end" and f_end > _end_of(said):
        return {"verdict": DIFFER, "words": f"the data ends after the stated end ({said})"}
    other = "end" if side == "start" else "start"
    return {"verdict": AGREE, "words": f"the record states only a {side} ({said}), which the data keeps; no {other} is stated"}


def _period_verdict(stated: tuple[str, str] | None, found: dict | None, *, at_least: bool, grain: str,
                    read_any: bool, why_not: str, unread: list[dict] = (), one_side: str = "") -> dict:
    if found is None:
        if not read_any:
            return {"verdict": COULD_NOT_TELL, "words": why_not}
        if unread:
            return {"verdict": COULD_NOT_TELL, "words": "date column(s) not read as dates: "
                    + "; ".join(f"{u['column_name']} ({u['why']})" for u in unread)}
        if at_least:
            return {"verdict": COULD_NOT_TELL,
                    "words": "no column in what was read could be read as dates; what was not read may hold one"}
        return {"verdict": NOTHING_FOUND if stated is None else DIFFER,
                "words": ("no column could be read as dates" if stated is None
                          else "the record states a period, but no column could be read as dates")}
    if stated is None:
        return {"verdict": NOTHING_STATED, "words": "the record states no period"}
    if one_side:
        return _one_side_verdict(one_side, stated, found)
    s_start, s_end = _start_of(stated[0]), _end_of(stated[1])
    # A found year or month (a year grain's "2011") covers the whole of it, as a stated one does: compared as dates.
    f_start, f_end = _start_of(str(found["earliest"])), _end_of(str(found["latest"]))
    outside = [w for w, bad in (("starts before the stated period", f_start < s_start),
                                ("ends after the stated period", f_end > s_end)) if bad]
    if outside:
        return {"verdict": DIFFER, "words": "the data " + " and ".join(outside)}
    short = _falls_short(s_start, s_end, f_start, f_end, grain)
    if short and not at_least:
        return {"verdict": DIFFER, "words": "the data covers less than the stated period: " + short}
    if short:
        return {"verdict": AGREE, "words": "within the stated period; " + short + " in what was read (at least)"}
    return {"verdict": AGREE, "words": "the data spans the stated period"}


_STEP_DAYS = {"year": 366, "quarter": 92, "month": 31, "week": 7, "day": 1, "sub-day": 1}


def _falls_short(s_start: str, s_end: str, f_start: str, f_end: str, grain: str) -> str:
    from datetime import date

    step = _STEP_DAYS.get(grain, 1)
    words = []
    if (date.fromisoformat(f_start) - date.fromisoformat(s_start)).days > step:
        words.append(f"starts {f_start}, the record says {s_start}")
    if (date.fromisoformat(s_end) - date.fromisoformat(f_end)).days > step:
        words.append(f"ends {f_end}, the record says {s_end}")
    return "; ".join(words)


def judge(dataset: dict, prof: dict | None) -> analyses.OpenDataResult:
    """The stored result of one dataset from its record and its newest stored profile. Pure."""
    from resource_explorer.open_data import profile
    from resource_explorer.open_data.fit import coverage_of, coverage_side, coverage_statement, coverage_unread

    stated = coverage_of(dataset.get("record") or {})
    stated_period = stated["period"] if stated["period"] != NOT_REPORTED else None
    side = coverage_side(dataset.get("record"))
    if stated_period and side and not stated_period.startswith("since "):
        stated_period = f"from {stated_period}" if side == "start" else f"to {stated_period}"
    stated_place = stated["places"] if stated["places"] != NOT_REPORTED else None
    statement = None if stated_place else coverage_statement(dataset.get("record"))      # a sentence, never called a place
    unread_stated = coverage_unread(dataset.get("record"))      # stated in a form not read: never "nothing stated"
    if prof is None:
        return analyses.OpenDataResult(
            state="not_measured", summary="not measured: Open Data Profile has not run on this dataset",
            explanation="The scope is read from the dataset's profile; run Open Data Profile first.",
            measures={"stated": {"period": stated_period, "places": stated_place, **({"coverage": statement} if statement else {}),
                                 **({"not_read": unread_stated} if unread_stated else {})}})
    dists = prof.get("distributions") or []
    read = [d for d in dists if d.get("state") == profile.PROFILED]
    not_read = [{"name": d.get("name"), "words": d.get("words")} for d in dists if d.get("state") != profile.PROFILED]
    part = [d["name"] for d in read if (d.get("scope_facts") or {}).get("read") == "part"]
    unfacted = [d["name"] for d in read if (d.get("scope_facts") or {}).get("state") != "measured"]
    at_least = bool(not_read or part or unfacted)
    columns = [{**c, "distribution": d["name"]} for d in read for c in (d.get("scope_facts") or {}).get("columns") or []]
    dates = [c for c in columns if c.get("kind") == "date"]
    unread = [c for c in columns if c.get("kind") == "date_unread"]
    chosen = _choose(dates)
    found_period = None
    if chosen:
        found_period = {"earliest": chosen["earliest"], "latest": chosen["latest"], "column": chosen["column_name"],
                        "distribution": chosen["distribution"], "grain": chosen.get("grain") or "",
                        "periods_missing": chosen.get("periods_missing"), "largest_gaps": chosen.get("largest_gaps") or [],
                        "gaps_words": chosen.get("gaps_words", ""),
                        "dataCoverageStartTime": chosen["earliest"], "dataCoverageEndTime": chosen["latest"]}
    placeholders: dict[str, int] = {}
    for c in dates:
        for p, n in (c.get("placeholders") or {}).items():
            placeholders[p] = placeholders.get(p, 0) + n
    why_not = ("no data distribution was profiled: " + "; ".join(f"{n['name']}: {n['words']}" for n in not_read)
               if not read else "")
    period = {"stated": stated_period, "found": found_period, "at_least": at_least and found_period is not None,
              **_period_verdict(_stated_bounds(stated_period) if stated_period else None, found_period,
                                at_least=at_least, grain=(found_period or {}).get("grain", ""), read_any=bool(read),
                                why_not=why_not, unread=unread, one_side=side)}
    if not stated_period and unread_stated.get("period"):
        period["stated_not_read"] = unread_stated["period"]
        if period["verdict"] in (NOTHING_STATED, NOTHING_FOUND):
            period.update(verdict=COULD_NOT_TELL, words=unread_stated["period"])
    other_dates = [{"column": c["column_name"], "distribution": c["distribution"], "earliest": c.get("earliest"),
                    "latest": c.get("latest"), "grain": c.get("grain")} for c in dates if c is not chosen]

    lat = [c for c in columns if c.get("kind") == "latitude" and c.get("min") is not None]
    lon = [c for c in columns if c.get("kind") == "longitude" and c.get("min") is not None]
    codes = [{"column": c["column_name"], "distribution": c["distribution"], "distinct": c["distinct"],
              "codes": c.get("codes") or [], **({"periods": c["periods"]} if c.get("periods") else {}),
              **({"shorter": _shorter(c, found_period)} if c.get("periods") and found_period else {})}
             for c in columns if c.get("kind") == "place_code"]
    box = {**({"min_latitude": min(c["min"] for c in lat), "max_latitude": max(c["max"] for c in lat)} if lat else {}),
           **({"min_longitude": min(c["min"] for c in lon), "max_longitude": max(c["max"] for c in lon)} if lon else {})}
    box = box or None
    found_place = {"bounds": box, "codes": codes,
                   "out_of_range": sum(c.get("out_of_range", 0) for c in columns if c.get("kind") in ("latitude", "longitude"))}
    if box or codes:
        place_verdict = ({"verdict": COULD_NOT_TELL, "words": "the record states its coverage as a sentence; set beside what was found, not compared"}
                         if statement else {"verdict": NOTHING_STATED, "words": "the record states no place"} if not stated_place
                         else {"verdict": COULD_NOT_TELL,
                               "words": "the record states the place in words; set beside what was found, not compared"})
    elif not read:
        place_verdict = {"verdict": COULD_NOT_TELL, "words": why_not}
    elif at_least:
        place_verdict = {"verdict": COULD_NOT_TELL, "words": "no place column in what was read; what was not read may hold one"}
    else:
        place_verdict = {"verdict": NOTHING_FOUND, "words": "no latitude, longitude or place code column in the data"}
    if not stated_place and unread_stated.get("places") and place_verdict["verdict"] == NOTHING_STATED:
        place_verdict = {"verdict": COULD_NOT_TELL, "words": unread_stated["places"]}
    place = {"stated": stated_place, "found": found_place if (box or codes) else None,
             **({"coverage": statement} if statement else {}), **place_verdict}

    measures = {"period": period, "other_date_columns": other_dates, "place": place, "placeholders": placeholders,
                "unread_date_columns": [{"column": u["column_name"], "distribution": u["distribution"], "why": u["why"]}
                                        for u in unread],
                "read": {"profiled": [d["name"] for d in read], "read_in_part": part, "not_read": not_read,
                         "scope_not_read": unfacted, "profile_ran_at": prof.get("ran_at")}}
    if not read:
        return analyses.OpenDataResult(state="not_measured", summary="not measured: " + why_not[:200],
                                       explanation="Nothing of the data was read, so its scope cannot be told.",
                                       measures=measures)
    return analyses.OpenDataResult(state="measured", summary=_summary(period, place, placeholders),
                                   explanation=_explanation(at_least, part, not_read, unfacted, unread), measures=measures)


def _shorter(place_column: dict, found_period: dict) -> list[dict]:
    """The places whose own period, in the same file's same date column, starts after or ends before the period found:
    [{"code", "earliest", "latest"}], or a place with no date read in its rows. The same column of the same file only:
    another file's dates are not this place's."""
    periods = place_column["periods"]
    if periods["column"] != found_period.get("column") or place_column.get("distribution") != found_period.get("distribution"):
        return []
    out = []
    for code, p in periods["by_code"].items():
        if p.get("earliest") is None:
            out.append({"code": code, "earliest": None, "latest": None, "words": p.get("words", "")})
        elif p["earliest"] > str(found_period["earliest"]) or p["latest"] < str(found_period["latest"]):
            out.append({"code": code, "earliest": p["earliest"], "latest": p["latest"]})
    return out


def _summary(period: dict, place: dict, placeholders: dict) -> str:
    found = period.get("found")
    if found:
        words = (("at least " if period["at_least"] else "") + f"{found['earliest']} to {found['latest']}"
                 + (f" by {found['grain']}" if found["grain"] else "") + f" (column {found['column']})")
    else:
        words = "no period found"
    words += f" · stated: {period['stated'] or period.get('stated_not_read') or 'nothing stated'}"
    if place.get("coverage"):
        words += f" · stated coverage: “{place['coverage'] if len(place['coverage']) <= 160 else place['coverage'][:159] + '…'}”"
    words += f" · period: {period['verdict'].replace('_', ' ')}"
    if place.get("found") and place["found"].get("bounds"):
        b = place["found"]["bounds"]
        box = [f"{side} {b['min_' + key]:g} to {b['max_' + key]:g}" for side, key in (("lat", "latitude"), ("long", "longitude"))
               if "min_" + key in b]
        words += " · " + ", ".join(box)
    elif place.get("found") and place["found"].get("codes"):
        words += " · " + ", ".join(f"{c['distinct']} {c['column']}" for c in place["found"]["codes"][:3])
    shorter = [s for c in (place.get("found") or {}).get("codes") or [] for s in c.get("shorter") or []]
    if shorter:
        named = [f"{s['code']} ({s['earliest']} to {s['latest']})" if s["earliest"] else f"{s['code']} (no date)"
                 for s in shorter[:5]]
        words += " · places with a shorter period: " + ", ".join(named) + (f" and {len(shorter) - 5} more" if len(shorter) > 5 else "")
    if placeholders:
        words += f" · {sum(placeholders.values())} placeholder date(s) left out"
    return words


def _explanation(at_least: bool, part: list, not_read: list, unfacted: list, unread: list = ()) -> str:
    also = (" Not read as dates: " + "; ".join(f"{u['column_name']} ({u['why']})" for u in unread) + "."
            if unread else "")
    if not at_least:
        return "Read from the whole of every data distribution the profile read." + also
    bits = []
    if part:
        bits.append("read in part: " + ", ".join(part))
    if not_read:
        bits.append("not read: " + "; ".join(f"{n['name']} ({n['words']})" for n in not_read))
    if unfacted:
        bits.append("profiled but its scope not read: " + ", ".join(unfacted))
    return "What was read, so the period and places are at least these. " + " · ".join(bits) + also


def view(registry, dataset: dict) -> dict | None:
    """The stored result as the dataset page reads it: None until it has run."""
    _, rows = registry.query_step_annotations("open_data", dataset["slug"], ANALYSIS_ID)
    if not rows:
        return None
    row = rows[0]
    measures = (row.get("detail") or {}).get("additionalProperties", {}).get("measures") or {}
    return {"state": row["result_state"], "summary": row["summary"], "measured_at": row["measured_at"], **measures}


def run(ctx: analyses.RunContext) -> analyses.OpenDataResult:
    """Dataset facts only: the record and the stored profile. No portal call."""
    return judge(ctx.dataset, _profile(ctx.registry, ctx.dataset["slug"]))


RUNNER = analyses.Runner(ANALYSIS_ID, run, lambda dataset: 0)
