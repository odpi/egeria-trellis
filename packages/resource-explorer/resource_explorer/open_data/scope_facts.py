"""What an open dataset's own values say about its scope: small facts per column, never rows.

Read from a distribution the profile has just downloaded (`profile.profile_distribution`), while the file is still on disk,
and kept with that distribution's profile row as `scope_facts`. Three kinds of column are read:

* **date** columns: the earliest and latest date, the grain the values themselves show (day, week, month, quarter, year,
  or below a day), and the gaps between, counted in that grain. Placeholder dates (`PLACEHOLDER_DATES`) are left out of
  the period and counted, each by its value;
* **latitude** and **longitude** columns: the limits, and how many values fall outside the earth's;
* **place code** columns (a country, region, county, postcode ...): how many distinct codes, and the codes themselves when
  there are at most `MAX_CODES_KEPT`.

A column is chosen by its type and its values, with its name only to break a tie (a year held as a whole number, a code
held as text): the name tests are db_derived's own (`_name_suggests_date`, `_PLACE_NAME_TOKENS`), so a database and an
open dataset read a column's name the same way.

What was read is said, never assumed: `rows_read`, and `read` = "whole" or "part" from the profile's sample ratio. A
part read makes every period "at least" this, never "this". Nothing here raises: a file that cannot be read again is a
`not_measured` result with the reason.
"""
from __future__ import annotations

from itertools import pairwise
from pathlib import Path

#: Dates that stand for "no date" in published data, left out of a period and counted. 1900-01-01 and 9999-12-31 are the
#: common ones; 1899-12-30 and 1899-12-31 are spreadsheet day zero; 0001-01-01 is the smallest date many systems hold.
PLACEHOLDER_DATES = ("0001-01-01", "1899-12-30", "1899-12-31", "1900-01-01", "9999-12-31")

#: A column is read as dates when at least this share of its non-empty values parse as one.
DATE_SHARE = 0.95
#: The distinct codes kept with a place code column; above this only the count is kept.
MAX_CODES_KEPT = 50
#: The largest gaps kept per date column.
MAX_GAPS_KEPT = 3
#: Gaps are not counted when the period spans more steps of its grain than this (a daily column over centuries).
MAX_PERIODS_COUNTED = 200_000

GRAINS = ("sub-day", "day", "week", "month", "quarter", "year")

MEASURED = "measured"
NOT_MEASURED = "not_measured"

_LAT_TOKENS = frozenset({"lat", "latitude"})
_LON_TOKENS = frozenset({"lon", "lng", "long", "longitude"})
_YEAR_TOKENS = frozenset({"year", "yr", "fiscal_year", "fy"})


def _tokens(name: str) -> set[str]:
    from resource_explorer.surveyors.database.db_derived import _tokenise_name

    return set(_tokenise_name(name or ""))


def _name_suggests_date(name: str) -> bool:
    from resource_explorer.surveyors.database.db_derived import _name_suggests_date as by_name

    return by_name(name or "")


#: Place-code names open data uses that a database rarely does: administrative levels (HDX's admin1, adm2, pcode),
#: ISO country codes and US FIPS codes.
_OPEN_DATA_PLACE_TOKENS = frozenset({"admin", "adm", "admin0", "admin1", "admin2", "admin3", "adm0", "adm1", "adm2",
                                     "adm3", "pcode", "iso", "iso2", "iso3", "fips", "geoid"})


def _looks_like_codes(text) -> bool:
    """A column named only "geo" is a place code in open data (SDMX's geo: NL, RO, UKC1) when its values look like codes:
    short and without spaces. A database's geo column is a geometry, whose text never does."""
    return bool(len(text)) and bool(text.str.fullmatch(r"[A-Za-z0-9_.\-]{1,12}").all())


def _place_tokens() -> frozenset:
    from resource_explorer.surveyors.database.db_derived import _PLACE_NAME_TOKENS

    return (_PLACE_NAME_TOKENS | _OPEN_DATA_PLACE_TOKENS) - _LAT_TOKENS - _LON_TOKENS - {
        "lng", "geom", "geography", "geo", "timezone", "tz", "address", "location", "locale", "locality", "site", "market"}


def read_frame(path: Path, ext: str):
    """The file's data frame, read as its profile read it. Raises what the parser raises; None for a format not read."""
    from resource_explorer.surveyors.filesystem.file_profiles import frame_from_bytes

    if ext == "parquet":
        import pandas as pd

        return pd.read_parquet(path)
    return frame_from_bytes(Path(path).read_bytes(), ext)


def of_file(path: Path, ext: str, *, sample_ratio: float = 1.0) -> dict:
    """The scope facts of one downloaded file. Never raises."""
    try:
        df = read_frame(path, ext)
    except Exception as exc:  # noqa: BLE001 -- said, never "found nothing"
        return {"state": NOT_MEASURED, "words": f"could not read the file again for its scope: {type(exc).__name__}"[:200],
                "columns": []}
    if df is None:
        return {"state": NOT_MEASURED, "words": f"format {ext} is not read for scope", "columns": []}
    return of_frame(df, sample_ratio=sample_ratio)


def of_frame(df, *, sample_ratio: float = 1.0) -> dict:
    """The scope facts of a data frame: one entry per date, latitude, longitude or place code column. A place code column
    whose codes are kept also says, for each code, the earliest and latest date of the frame's main date column in that
    place's own rows (`periods`), so a place the data stops early for is seen as such."""
    columns = []
    for name in df.columns:
        try:
            fact = _column_fact(str(name), df[name])
        except Exception as exc:  # noqa: BLE001 -- one odd column never hides the others
            fact = {"column_name": str(name), "kind": "unread", "words": f"not read: {type(exc).__name__}"}
        if fact:
            columns.append(fact)
    _periods_by_place(df, columns)
    part = sample_ratio < 1.0
    return {"state": MEASURED, "rows_read": len(df), "read": "part" if part else "whole",
            "sample_ratio": sample_ratio, "columns": columns,
            "words": (f"{len(df):,} rows read" + (f", part of the file (ratio {sample_ratio:g})" if part else ", the whole file")
                      + f" · {sum(1 for c in columns if c['kind'] == 'date')} date column(s)")}


def _periods_by_place(df, columns: list[dict]) -> None:
    """For each place code column whose codes are kept, each code's earliest and latest date in the main date column (the
    one with the most dates), read by the same rules as the whole column, on that code's rows only. Added in place as
    `periods`: {"column", "by_code": {code: {"earliest", "latest", "rows"} or {"earliest": None, "words"}}}."""
    dated = [c for c in columns if c.get("kind") == "date" and c.get("earliest")]
    if not dated:
        return
    chosen = max(dated, key=lambda c: c.get("dated") or 0)
    main = chosen["column_name"]
    # Each place is read in the order the whole column settled (03/04 day first), never settled again on its few rows.
    basis = chosen.get("basis") or ""
    order = "day" if "day first" in basis else "month" if "month first" in basis else ""
    for c in columns:
        if c.get("kind") != "place_code" or not c.get("codes_kept"):
            continue
        codes = df[c["column_name"]].astype(str).str.strip()
        by_code = {}
        for code in c["codes"]:
            rows = df[main][codes == code]
            fact = _column_fact(main, rows, order=order) if len(rows) else None
            if fact and fact.get("kind") == "date" and fact.get("earliest"):
                by_code[code] = {"earliest": fact["earliest"], "latest": fact["latest"], "rows": len(rows)}
            else:
                by_code[code] = {"earliest": None, "latest": None, "rows": len(rows),
                                 "words": "no date read in this place's rows"}
        c["periods"] = {"column": main, "by_code": by_code}


def _column_fact(name: str, series, *, order: str = "") -> dict | None:
    import pandas as pd

    values = series.dropna()
    tokens = _tokens(name)
    if values.empty:
        return None
    if pd.api.types.is_numeric_dtype(series) and not pd.api.types.is_bool_dtype(series):
        if tokens & _LAT_TOKENS:
            return _coordinate(name, "latitude", values, 90)
        if tokens & _LON_TOKENS:
            return _coordinate(name, "longitude", values, 180)
        if tokens & _YEAR_TOKENS or name.lower() in _YEAR_TOKENS or _name_suggests_date(name):
            # Whole numbers from 1000 to 2999 in a column named as a year or a date (SDMX's TIME_PERIOD) are years.
            whole = values[(values == values.round()) & (values >= 1000) & (values <= 2999)]
            if len(whole) >= DATE_SHARE * len(values):
                return _years(name, whole.astype(int), len(values),
                              basis="whole numbers named as a year" if tokens & _YEAR_TOKENS or name.lower() in _YEAR_TOKENS
                              else "whole numbers from 1000 to 2999 in a column named as a date")
        if _name_suggests_date(name):
            # A date held as a whole number: 20200315. Read only when the values have that form; otherwise said, not dropped.
            parsed = pd.to_datetime(values.astype("int64").astype(str), errors="coerce", utc=True, format="%Y%m%d")
            if (values == values.round()).all() and parsed.notna().sum() >= DATE_SHARE * len(values):
                return _dates(name, parsed, len(values), basis="whole numbers in the form YYYYMMDD")
            return _unread(name, len(values), "whole numbers that are not dates in the form YYYYMMDD")
        return None
    if pd.api.types.is_datetime64_any_dtype(series):
        return _dates(name, pd.to_datetime(values, utc=True, errors="coerce"), len(values), basis="type")
    text = values.astype(str).str.strip()
    text = text[text != ""]
    if text.empty:
        return None
    looks_dated = any(text.str.match(rx).mean() >= DATE_SHARE for _, rx in _FORMS)
    if looks_dated or _name_suggests_date(name):
        # A placeholder is taken out as text first: 9999-12-31 is past the last date pandas can hold, so parsed it would
        # be lost, not counted.
        placeholder = text.str[:10].isin(PLACEHOLDER_DATES)
        held = {p: int(n) for p, n in text[placeholder].str[:10].value_counts().sort_index().items()}
        parsed, form, why = _parse_dates(text[~placeholder], order=order)
        if parsed is not None and parsed.notna().sum() + int(placeholder.sum()) >= DATE_SHARE * len(text):
            return _dates(name, parsed, len(text), placeholders=held,
                          basis=form + ("" if not _name_suggests_date(name) else ", and the column is named as a date"))
        # Dated by its name or its look and not read: said, never dropped, so it is "could not tell", not "no date".
        return _unread(name, len(text), why or "no date form read here fits its values")
    if tokens & _place_tokens() or ("geo" in tokens and _looks_like_codes(text)):
        distinct = sorted(set(text))
        return {"column_name": name, "kind": "place_code", "values_read": len(text), "distinct": len(distinct),
                "codes": distinct if len(distinct) <= MAX_CODES_KEPT else [],
                "codes_kept": len(distinct) <= MAX_CODES_KEPT}
    return None


#: The text forms read as dates, each by its shape: ISO (with or without a day or a time), YYYYMMDD, a month named and a
#: year ("Jan 2020", "January 2020"), and day and month with one separator (03/04/2020, 03-04-2020, 03.04.2020), only when
#: the values settle which comes first.
_FORMS = (("ISO dates", r"^\d{4}-\d{2}(-\d{2})?([ T]\d{2}:\d{2}(:\d{2})?.*)?$"),
          ("dates in the form YYYYMMDD", r"^\d{8}$"),
          ("a month named and a year", r"^[A-Za-z]{3,9}\.? \d{4}$"),
          ("day and month", r"^\d{1,2}([/.-])\d{1,2}\1\d{4}$"))
_SEPARATOR_WORDS = {"/": "slashes", "-": "dashes", ".": "dots"}


def _parse_dates(text, *, order: str = "") -> tuple:
    """(parsed, the form in words, None) for the form most of the values have; (None, None, why) when that form cannot be
    read without a guess. Day and month (with a slash, a dash or a dot) are read only when some value has a day over 12
    on one side and none on the other: otherwise 03/04/2020 could be either, and that is said. `order` ("day" or "month")
    is an order already settled by the whole column, for reading a part of it (one place's rows)."""
    import pandas as pd

    if text.empty:                                   # every value was a placeholder: nothing left to parse
        return pd.Series([], dtype="datetime64[ns, UTC]"), "values", None
    form = next((f for f, rx in _FORMS if text.str.match(rx).mean() >= DATE_SHARE), None)
    if form == "ISO dates":
        return pd.to_datetime(text, errors="coerce", utc=True, format="ISO8601"), form, None
    if form == "dates in the form YYYYMMDD":
        return pd.to_datetime(text, errors="coerce", utc=True, format="%Y%m%d"), form, None
    if form == "a month named and a year":
        short = pd.to_datetime(text.str.replace(".", "", regex=False), errors="coerce", utc=True, format="%b %Y")
        return short.fillna(pd.to_datetime(text, errors="coerce", utc=True, format="%B %Y")), form, None
    if form == "day and month":
        parts = text.str.extract(r"^(\d{1,2})([/.-])(\d{1,2})")
        sep = parts[1].mode().iloc[0]                    # the values' own separator; a value with another one is not read
        named = f"dates with {_SEPARATOR_WORDS[sep]}"
        first, second = parts[0].astype(float), parts[2].astype(float)
        first_over, second_over = (first > 12).any(), (second > 12).any()
        if order and not (first_over and second_over):
            first_over, second_over = order == "day", order == "month"
        if first_over and not second_over:
            return pd.to_datetime(text, errors="coerce", utc=True, format=f"%d{sep}%m{sep}%Y"), f"{named}, day first", None
        if second_over and not first_over:
            return pd.to_datetime(text, errors="coerce", utc=True, format=f"%m{sep}%d{sep}%Y"), f"{named}, month first", None
        if first_over and second_over:
            return None, None, f"{named} that put the day first in some values and the month first in others"
        return None, None, f"{named} whose day and month cannot be told apart (both are 12 or less in every value)"
    return None, None, None


def _unread(name: str, values_read: int, why: str) -> dict:
    return {"column_name": name, "kind": "date_unread", "values_read": int(values_read), "why": why}


def _coordinate(name: str, kind: str, values, limit: float) -> dict:
    inside = values[(values >= -limit) & (values <= limit)]
    return {"column_name": name, "kind": kind, "values_read": len(values),
            "min": float(inside.min()) if len(inside) else None, "max": float(inside.max()) if len(inside) else None,
            "out_of_range": int(len(values) - len(inside))}


def _years(name: str, years, values_read: int, *, basis: str = "whole numbers named as a year") -> dict:
    present = sorted({int(y) for y in years})
    gaps = _gaps_between([(y,) for y in present], "year")
    return {"column_name": name, "kind": "date", "basis": basis, "values_read": values_read,
            "dated": len(years), "not_dates": int(values_read - len(years)), "placeholders": {},
            "earliest": str(present[0]), "latest": str(present[-1]), "grain": "year", **gaps}


def _dates(name: str, parsed, values_read: int, *, basis: str, placeholders: dict | None = None) -> dict:
    stamps = parsed.dropna()
    day = stamps.dt.strftime("%Y-%m-%d")
    # `placeholders` are those already taken out as text, so not in `parsed`; the rest are found here among the parsed.
    held_as_text = sum((placeholders or {}).values())
    placeholders = dict(placeholders or {})
    for p in PLACEHOLDER_DATES:
        if (day == p).any():
            placeholders[p] = placeholders.get(p, 0) + int((day == p).sum())
    real = stamps[~day.isin(PLACEHOLDER_DATES)]
    dated = len(stamps) + held_as_text
    fact = {"column_name": name, "kind": "date", "basis": basis, "values_read": values_read, "dated": dated,
            "not_dates": int(values_read - dated), "placeholders": dict(sorted(placeholders.items()))}
    if real.empty:
        return {**fact, "earliest": None, "latest": None, "grain": "", "periods_present": 0,
                "words": "every date is a placeholder"}
    if real.nunique() == 1:                                    # one date: no step between dates, so no grain and no gaps
        day = real.min().strftime("%Y-%m-%d")
        return {**fact, "earliest": day, "latest": day, "grain": "", "periods_present": 1, "periods_missing": None,
                "largest_gaps": [], "gaps_words": "one date only: no grain and no gaps"}
    grain = grain_of(real)
    keys = sorted({_period_key(t, grain) for t in real})
    return {**fact, "earliest": real.min().strftime("%Y-%m-%d"), "latest": real.max().strftime("%Y-%m-%d"),
            "grain": grain, **_gaps_between(keys, grain)}


def grain_of(stamps) -> str:
    """The finest step the values themselves use: below a day when any carries a time of day, else year, quarter, month,
    week (one weekday only) or day."""
    if ((stamps.dt.hour != 0) | (stamps.dt.minute != 0) | (stamps.dt.second != 0)).any():
        return "sub-day"
    days = stamps.dt.normalize().drop_duplicates()
    if (days.dt.day == 1).all():
        if (days.dt.month == 1).all():
            return "year"
        if days.dt.month.isin([1, 4, 7, 10]).all() and len(days) > 1:
            return "quarter"
        return "month"
    if len(days) > 2 and days.dt.weekday.nunique() == 1:
        return "week"
    return "day"


def _period_key(t, grain: str) -> tuple:
    if grain == "year":
        return (t.year,)
    if grain == "quarter":
        return (t.year, (t.month - 1) // 3)
    if grain == "month":
        return (t.year, t.month - 1)
    if grain == "week":
        return (t.date().toordinal() // 7,)
    return (t.date().toordinal(),)


def _index(key: tuple, grain: str) -> int:
    if grain == "quarter":
        return key[0] * 4 + key[1]
    if grain == "month":
        return key[0] * 12 + key[1]
    return key[0]


def _label(i: int, grain: str) -> str:
    from datetime import date

    if grain == "year":
        return str(i)
    if grain == "quarter":
        return f"{i // 4}-Q{i % 4 + 1}"
    if grain == "month":
        return f"{i // 12}-{i % 12 + 1:02d}"
    if grain == "week":
        return f"week of {date.fromordinal(i * 7).isoformat()}"
    return date.fromordinal(i).isoformat()


def _gaps_between(keys: list[tuple], grain: str) -> dict:
    """The periods of `grain` between the first and last present that have no value. Below a day, gaps are not counted."""
    if grain == "sub-day":
        return {"periods_present": None, "periods_missing": None, "largest_gaps": [],
                "gaps_words": "gaps are not counted below a day"}
    idx = sorted({_index(k, grain) for k in keys})
    span = idx[-1] - idx[0] + 1
    if span > MAX_PERIODS_COUNTED:
        return {"periods_present": len(idx), "periods_missing": None, "largest_gaps": [],
                "gaps_words": f"gaps not counted: the period spans {span:,} {grain}s"}
    runs = [(a, b) for a, b in pairwise(idx) if b - a > 1]
    runs.sort(key=lambda r: (-(r[1] - r[0]), r[0]))
    return {"periods_present": len(idx), "periods_missing": span - len(idx),
            "largest_gaps": [{"from": _label(a + 1, grain), "to": _label(b - 1, grain), "periods": b - a - 1}
                             for a, b in runs[:MAX_GAPS_KEPT]]}
