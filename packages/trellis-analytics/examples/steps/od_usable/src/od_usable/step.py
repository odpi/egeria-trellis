"""How much of this could we really use? Each open dataset of a work list against the need set in the add-on's settings.

What the data showed (its profile's scope facts) is used where there is one, else what the publisher states, marked
"stated". A dataset is usable, usable in part, not usable (with each ground) or could not tell (with each reason).
"""
import re

OLD_HOST = ("this Resource Explorer cannot give an add-on a dataset's facts: it needs egeria-trellis-analytics 0.9 "
            "or later (the open_data_facts read)")


def _said(value):
    return "" if value in (None, "", "not_reported") else str(value)


#: A UK statistical (GSS) code, a letter and 8 digits: its letter names the nation the place lies in.
_GSS = re.compile(r"^([ENSW])\d{8}$")
_NATIONS = {"E": "England", "N": "Northern Ireland", "S": "Scotland", "W": "Wales"}
WHOLE_UK = "K02000001"          # the GSS code of the United Kingdom itself


def _years(text):
    found = [int(y) for y in re.findall(r"(?<!\d)(\d{4})(?!\d)", str(text or ""))]
    return (min(found), max(found)) if found else None


def _scope(facts):
    """(period years, basis, places, whole, why places are unknown) from the profile's scope facts, else the record's.
    places: {code: its own years, "no date" or None}; whole: every file was read whole, so a code not found is absent."""
    dists = (facts.get("profile") or {}).get("distributions") or []
    cols = [c for d in dists for c in (d.get("scope_facts") or {}).get("columns") or []]
    whole = bool(dists) and all((d.get("scope_facts") or {}).get("read") == "whole" for d in dists)
    dates = [c for c in cols if c.get("kind") == "date" and c.get("earliest")]
    codes = [c for c in cols if c.get("kind") == "place_code"]
    places, why = {}, ""
    for c in codes:
        by_code = (c.get("periods") or {}).get("by_code") or {}
        places.update({code: _years(f"{p['earliest']} {p['latest']}") if p.get("earliest") else "no date"
                       for code, p in by_code.items()} or dict.fromkeys(c.get("codes") or []))
    if not dists:
        why = "the data was not profiled"
    elif not any(d.get("scope_facts") for d in dists):
        # Every file was skipped or failed: say why in the profile's own words, once (over the cap, a format not read).
        said = {d.get("words") or d.get("state") or "" for d in dists}
        real = {w for w in said if "is not read here" not in w}       # a web page or other format is not the reason
        why = "no data file was profiled: " + "; ".join(sorted(real or said))
    elif codes and not places:
        why = "the data has more place codes than are kept (over 50)"
    elif not codes:
        why = "no place code column in what was read" + ("" if whole else "; what was not read may hold one")
    if dates:
        best = max(dates, key=lambda c: c.get("dated") or 0)
        return _years(f"{best['earliest']} {best['latest']}"), "found", places, whole, why
    stated = _said(facts["record"]["stated"]["period"])
    # One stated date ("2000") may be a start or an end: the record's words do not say which, so it is not a span.
    span = _years(stated)
    return (span if span and span[0] != span[1] or " to " in stated else None), "stated", places, whole, why


def _judge(facts, need):
    period, basis, places, whole, why = _scope(facts)
    marked = "" if basis == "found" else " (stated, not measured)"
    no, unsure, part = [], [], []
    if need["commercial"]:
        allowed = facts["record"]["licence"]["commercial"]
        if allowed is False:
            no.append("the licence does not allow commercial use")
        elif allowed is not True:
            unsure.append("the licence does not say whether commercial use is allowed")
    if need["period"]:
        (n0, n1), d = need["period"], period
        lo, hi = (max(n0, d[0]), min(n1, d[1])) if d else (None, None)
        if not d:
            said = _said(facts["record"]["stated"]["period"])
            unsure.append(f"the publisher states only '{said}', not a start and an end, and the data was not profiled"
                          if said and basis == "stated" else "no period was found in the data or stated"
                          + (f" ({why})" if why.startswith("no data file") else ""))
        elif lo > hi:
            no.append(f"covers {d[0]} to {d[1]}{marked}, none of {n0} to {n1}")
        elif (lo, hi) != (n0, n1):
            part.append(f"covers {lo} to {hi} of {n0} to {n1}{marked}")
    if need["places"] and why:
        stated_places = _said(facts["record"]["stated"]["places"]) or "nothing"
        if not why.startswith("no data file"):          # said once already, under the period, when no file was read
            unsure.append(f"places: {why} (the publisher states: {stated_places})")
        elif not need["period"] or period:              # the period check did not say it: the places must
            unsure.append(f"places: {why}")
    elif need["places"]:
        met, missing = [], []
        for p in need["places"]:
            code = WHOLE_UK if p == "UK" and p not in places and WHOLE_UK in places else p
            own = places.get(code)
            in_uk = {c: places[c] for c in places if _GSS.match(str(c))} if p == "UK" and code not in places else {}
            if in_uk:
                nations = " and ".join(sorted({_NATIONS[str(c)[0]] for c in in_uk}))
                years = [y for y in in_uk.values() if isinstance(y, tuple)]
                span = (min(y[0] for y in years), max(y[1] for y in years)) if years else None
                if need["period"] and not span:
                    unsure.append(f"{p}: {nations} only, and no date read in its rows")
                    continue
                met.append(p)
                short = need["period"] and span and (span[0] > need["period"][0] or span[1] < need["period"][1])
                # never the whole UK from a nation's codes; its own years beside it, as for any place
                part.append(f"{p}: {nations} only" + (f", {span[0]} to {span[1]}" if short else ""))
            elif code not in places:
                missing.append(p)
            elif need["period"] and own == "no date":
                unsure.append(f"{p}: no date read in its rows")
            else:
                met.append(p)
                if need["period"] and own and (own[0] > need["period"][0] or own[1] < need["period"][1]):
                    part.append(f"{p} only {own[0]} to {own[1]}")
        where = "" if whole else " in what was read"
        if missing and not met:
            (no if whole else unsure).append(f"no rows for {', '.join(missing)}{where}"
                                             + ("" if whole else "; what was not read may hold some"))
        elif missing:
            part.insert(0, f"has {', '.join(met)} of {', '.join(need['places'])}; no rows for {', '.join(missing)}{where}")
    verdict = "not usable" if no else "could not tell" if unsure else "usable in part" if part else "usable"
    return verdict, no, unsure, part, period, basis


def run(inputs):
    p = inputs.parameters
    need = {"period": _years(p.get("need_period")), "commercial": str(p.get("need_commercial")).lower() in ("yes", "true"),
            "places": [x.strip() for x in str(p.get("need_places") or "").split(",") if x.strip()]}
    read = getattr(inputs.ods, "open_data_facts", None)
    out, counts = [], {}
    for _, slug in inputs.members:
        facts = read(slug) if read else None
        if not facts or not facts.get("found"):
            why = OLD_HOST if read is None else "Resource Explorer holds no such dataset"
            out.append({"scope": slug, "state": "not_established", "reason": why})
            counts["could not tell"] = counts.get("could not tell", 0) + 1
            continue
        verdict, no, unsure, part, period, basis = _judge(facts, need)
        span = f"{period[0]} to {period[1]} ({basis})" if period else "no period"
        if not (need["period"] or need["places"] or need["commercial"]):
            verdict, unsure = "could not tell", [("no need is set: set OD_USABLE_NEED_PERIOD, OD_USABLE_NEED_PLACES or "
                                                  "OD_USABLE_NEED_COMMERCIAL, then restart")]
        counts[verdict] = counts.get(verdict, 0) + 1
        value = {"Verdict": verdict, "Period": span, "Not Usable Because": "; ".join(no),
                 "Could Not Tell Because": "; ".join(unsure), "In Part": "; ".join(part)}
        words = f"{verdict}: " + "; ".join(no or unsure or part or [f"meets the need · {span}"])
        out.append({"scope": slug, "state": "not_established" if verdict == "could not tell" else "measured",
                    "value": value, "summary": words, "reason": "; ".join(unsure) + f" · data: {span}"
                    if verdict == "could not tell" else ""})
    said = " · ".join(f"{n} {v}" for v, n in sorted(counts.items()))
    out.append({"scope": inputs.set_slug, "state": "measured", "value": {k.title(): n for k, n in counts.items()},
                "summary": said or "no dataset judged"})
    return out
