"""Whole place names compared as places: a short list of countries with the names and codes they go by.

A name on the list is known by any of its spellings, so "UK" and "United Kingdom" are one place, and "US" is never found inside
"Belarus". Two different known countries are different places. Anything that involves a name not on the list, and is not the same
name, cannot be told. Left out on purpose: names that are two places (Georgia, a country and a US state) and territories whose
country depends on who is asked.
"""
from __future__ import annotations

import re

#: name | other names | codes (ISO 3166-1, and the EU's EL and UK)
_LIST = """
Argentina||AR ARG
Australia||AU AUS
Austria||AT AUT
Bangladesh||BD BGD
Belarus||BY BLR
Belgium||BE BEL
Bosnia and Herzegovina|Bosnia; Herzegovina; Bosnia-Herzegovina|BA BIH
Brazil|Brasil|BR BRA
Bulgaria||BG BGR
Canada||CA CAN
Chile||CL CHL
China|People's Republic of China|CN CHN
Colombia||CO COL
Croatia||HR HRV
Cyprus||CY CYP
Czechia|Czech Republic|CZ CZE
Denmark||DK DNK
Egypt||EG EGY
Estonia||EE EST
Ethiopia||ET ETH
Finland||FI FIN
France||FR FRA
Germany|Deutschland|DE DEU
Ghana||GH GHA
Greece||GR GRC EL
Hungary||HU HUN
Iceland||IS ISL
India||IN IND
Indonesia||ID IDN
Ireland|Republic of Ireland; Éire|IE IRL
Israel||IL ISR
Italy|Italia|IT ITA
Japan||JP JPN
Kenya||KE KEN
Latvia||LV LVA
Liechtenstein||LI LIE
Lithuania||LT LTU
Luxembourg||LU LUX
Malaysia||MY MYS
Malta||MT MLT
Mexico|México|MX MEX
Morocco||MA MAR
Netherlands|The Netherlands; Holland|NL NLD
New Zealand||NZ NZL
Nigeria||NG NGA
North Macedonia||MK MKD
Norway||NO NOR
Pakistan||PK PAK
Peru||PE PER
Philippines|The Philippines|PH PHL
Poland||PL POL
Portugal||PT PRT
Romania||RO ROU
Russia|Russian Federation|RU RUS
Saudi Arabia||SA SAU
Serbia||RS SRB
Singapore||SG SGP
Slovakia|Slovak Republic|SK SVK
Slovenia||SI SVN
South Africa||ZA ZAF
South Korea|Republic of Korea; Korea, Republic of|KR KOR
Spain|España|ES ESP
Sweden||SE SWE
Switzerland||CH CHE
Tanzania|United Republic of Tanzania; Tanzania, United Republic of|TZ TZA
Thailand||TH THA
Turkey|Türkiye|TR TUR
Uganda||UG UGA
Ukraine||UA UKR
United Kingdom|The United Kingdom; United Kingdom of Great Britain and Northern Ireland; U.K.; Britain|UK GB GBR
United States|The United States; United States of America; The United States of America; U.S.; U.S.A.|US USA
Vietnam|Viet Nam|VN VNM
England||
Scotland||
Wales||
Northern Ireland||
Great Britain||
"""
_NATIONS = ("England", "Scotland", "Wales", "Northern Ireland")
#: A place and the listed places that make it up.
PARTS = {"United Kingdom": _NATIONS, "Great Britain": _NATIONS[:3]}

_NAMES: dict[str, str] = {}
_CODES: dict[str, str] = {}
for _line in _LIST.strip().splitlines():
    _name, _others, _codes = _line.split("|") if _line.count("|") == 2 else (_line.rstrip("|"), "", "")
    for _n in (_name, *filter(None, (o.strip() for o in _others.split(";")))):
        _NAMES[_n.casefold()] = _name
    for _c in _codes.split():
        _CODES[_c] = _name

GLOBAL = re.compile(r"\b(?:global|worldwide|world-wide|whole world|entire world|all countries)\b", re.IGNORECASE)
EXCEPT = re.compile(r"\b(?:not|non|except\w*|exclu\w*|outside|without)\b", re.IGNORECASE)

SAME, PART, DIFFERENT, UNKNOWN = "same", "part", "different", "unknown"


def _plain(text: str) -> str:
    return " ".join(str(text).split()).strip(" .")


def known(text: str, *, any_case: bool = False) -> str | None:
    """The listed place a whole name or code is. A code counts in capitals only ("IN", never "in") unless `any_case`."""
    text = " ".join(str(text).split())
    code = text.upper() if any_case else text
    return next((p for p in (_NAMES.get(text.casefold()), _NAMES.get(_plain(text).casefold()), _CODES.get(code)) if p), None)


def _runs(text: str) -> list[list[str]]:
    """The whole names in a statement, in runs: names in one run have only commas between them, so one may say where another is
    ("Scotland, UK"). A listed name that holds a comma or an "and" is one name."""
    if known(text):
        return [[_plain(text)]]
    runs: list[list[str]] = []
    for piece in re.split(r"\s*[;|\n]\s*", text):
        runs.append([])
        for part in re.split(r"\s*,\s*", piece):
            first, *more = [part] if known(part) else re.split(r"\s+and\s+|\s*&\s*", part)
            runs[-1].append(first)
            runs += [[m] for m in more]
    clean = [[p for p in (re.sub(r"^and\s+", "", _plain(n), flags=re.IGNORECASE) for n in run) if p] for run in runs]
    return [run for run in clean if run]


def _members(place: str) -> set[str]:
    """The smallest listed places that make a place up."""
    return set(PARTS.get(place, (place,)))


def _and(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _read(run: list[str], places: list[str | None]) -> tuple[list[str], list[str]]:
    """The listed places a run surely covers, and those it may only mention to say where another place is."""
    sure, doubtful = [], []
    for i, place in enumerate(places):
        if not place:
            continue
        inside = [j for j, p in enumerate(places) if p and _members(p) < _members(place)]
        if inside == [i - 1]:                            # "Scotland, UK": the UK only says where Scotland is
            continue
        after_unlisted = i > 0 and places[i - 1] is None                                       # "London, United Kingdom"
        only_listed = None in places and sum(p is not None for p in places) == 1               # "United Kingdom, London"
        state_code = i > 0 and re.fullmatch("[A-Z]{2}", run[i]) and not re.fullmatch("[A-Z]{2}", run[i - 1])     # "Peru, IN"
        (doubtful if inside or after_unlisted or only_listed or state_code else sure).append(place)
    return sure, doubtful


def compare(need: str, stated: str) -> tuple[str, str]:
    """(SAME, ""), (PART, "Scotland only"), (DIFFERENT, "") or (UNKNOWN, ""): one needed place against a statement of places.

    A larger place written beside a smaller one never widens it: "Scotland, UK" is Scotland, and "London, United Kingdom" does
    not settle whether the United Kingdom is covered."""
    if EXCEPT.search(stated):
        return UNKNOWN, ""
    want, asked = known(need, any_case=True), _plain(need).casefold()
    runs = _runs(stated)
    if not want:
        return (SAME if asked in {n.casefold() for n in [*sum(runs, []), _plain(stated)]} else UNKNOWN), ""
    sure, doubtful, unlisted = [], [], False
    for run in runs:
        places = [known(n) or (want if n.casefold() == asked else None) for n in run]
        unlisted = unlisted or None in places
        covered, maybe = _read(run, places)
        sure += covered
        doubtful += maybe
    wanted = _members(want)
    have = set().union(*map(_members, sure))
    if wanted <= have:
        return SAME, ""
    if wanted & set().union(*map(_members, doubtful)) - have:
        return UNKNOWN, ""
    if wanted & have:
        return PART, _and([p for p in dict.fromkeys(sure) if _members(p) & wanted]) + " only"
    return (DIFFERENT if runs and not unlisted else UNKNOWN), ""


def named_in(need: str, sentence: str) -> bool:
    """Whether a sentence names the place, by any spelling it has here; "US" is not the word "us", nor "Ireland" in "Northern Ireland"."""
    want = known(need, any_case=True)
    names = [n for n, p in _NAMES.items() if p == want] if want else [need]
    codes = [c for c, p in _CODES.items() if p == want and len(c) == 3 or p == want and c in ("UK", "US")] if want else []
    longer = r"(?<!\bnorthern )(?<!\bsouthern )(?<!\bnew )(?<!\bsouth )(?<!\bnorth )"
    return (any(re.search(rf"{longer}(?<!\w){re.escape(n)}(?!\w)", sentence, re.IGNORECASE) for n in names)
            or any(re.search(rf"\b{c}\b", sentence) for c in codes))
