"""How much of this could we really use? Each open dataset of a work list against the need set in the add-on's settings.

What the data showed (its profile's scope facts) is used where there is one, else what the publisher states, marked
"stated". A dataset is usable, usable in part, not usable (with each ground) or could not tell (with each reason).
"""
import re

OLD_HOST = ("this Resource Explorer cannot give an add-on a dataset's facts: it needs egeria-trellis-analytics 0.9 "
            "or later (the open_data_facts read)")


def _years(text):
    found = [int(y) for y in re.findall(r"(?<!\d)(\d{4})(?!\d)", str(text or ""))]
    return (min(found), max(found)) if found else None


def _scope(facts):
    """(period years, basis, {place: its own years or None}) from the profile's scope facts, else the record's."""
    cols = [c for d in (facts.get("profile") or {}).get("distributions") or []
            for c in (d.get("scope_facts") or {}).get("columns") or []]
    dates = [c for c in cols if c.get("kind") == "date" and c.get("earliest")]
    places = {}
    for c in (c for c in cols if c.get("kind") == "place_code"):
        by_code = (c.get("periods") or {}).get("by_code") or {}
        places.update({code: _years(f"{p['earliest']} {p['latest']}") if p.get("earliest") else None
                       for code, p in by_code.items()} or dict.fromkeys(c.get("codes") or []))
    if dates:
        best = max(dates, key=lambda c: c.get("dated") or 0)
        return _years(f"{best['earliest']} {best['latest']}"), "found", places
    stated = str(facts["record"]["stated"]["period"] or "")
    # One stated date ("2000") may be a start or an end: the record's words do not say which, so it is not a span.
    return (_years(stated) if " to " in stated else None), "stated", places


def _judge(facts, need):
    period, basis, places = _scope(facts)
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
            said = facts["record"]["stated"]["period"]
            unsure.append(f"the publisher states only '{said}', not a start and an end, and the data was not profiled"
                          if said and basis == "stated" else "no period was found in the data or stated")
        elif lo > hi:
            no.append(f"covers {d[0]} to {d[1]}{marked}, none of {n0} to {n1}")
        elif (lo, hi) != (n0, n1):
            part.append(f"covers {lo} to {hi} of {n0} to {n1}{marked}")
    for p in need["places"]:
        if not places:
            unsure.append(f"{p}: no place codes in the data (the publisher states: {facts['record']['stated']['places']})")
        elif p not in places:
            no.append(f"no rows for {p}")
        elif need["period"] and places[p] and (places[p][0] > need["period"][0] or places[p][1] < need["period"][1]):
            part.append(f"{p} only {places[p][0]} to {places[p][1]}")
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
