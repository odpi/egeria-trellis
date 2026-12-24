"""Which glossary terms fit which columns, and why. A comparison only: it reads nothing, writes nothing and imports nothing
from Resource Explorer, so a report or another page can use it with columns and terms from anywhere.

A suggestion is one column and one term, with one or more reasons in words. There is no score: these are rules, not
measurements. Sharing only some words is not a reason (`customer_id` does not suggest Customer)."""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

SAME, NEAR, TABLE, CLASS = "same_name", "nearly_the_same_name", "table_and_column", "data_class"


@dataclass(frozen=True)
class Column:
    key: str                                 # the caller's own name for the column; returned unchanged
    name: str
    table: str = ""                          # "" for a column of a file
    #: The data classes it matches in full: (GUID, display name).
    classes: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Term:
    key: str
    name: str
    aliases: tuple[str, ...] = ()
    abbreviation: str = ""
    #: The GUIDs of the data classes linked to the term.
    class_guids: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Suggestion:
    column: str
    term: str
    reasons: tuple[dict, ...] = field(default=())        # {"kind", "words"}


def words_of(name: str) -> tuple[str, ...]:
    """The words of a name in lower case: `customerName`, `CUSTOMER_NAME` and "Customer name" are the same two."""
    s = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", str(name or ""))
    return tuple(w for w in re.split(r"[\W_]+", s.lower()) if w)


def singular(word: str) -> str:
    """A plain English singular. A word it does not know how to change is returned as it is."""
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith(("sses", "shes", "ches", "xes", "zes")):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def _joined(words: Iterable[str]) -> str:
    return "".join(words)


def _loose(words: Iterable[str]) -> tuple[str, ...]:
    return tuple(sorted(singular(w) for w in words))


def _usable(words: tuple[str, ...]) -> bool:
    return any(c.isalpha() for w in words for c in w)


def _names(term: Term) -> list[tuple[str, str]]:
    """(the name, what it is) for the term's own name and its aliases."""
    return [(term.name, "the term"), *((a, f"its alias '{a}'") for a in term.aliases)]


def _index(terms: Iterable[Term]) -> dict:
    out: dict = {"same": {}, "short": {}, "loose": {}, "class": {}}
    for t in terms:
        for name, what in _names(t):
            w = words_of(name)
            if _usable(w):
                out["same"].setdefault(_joined(w), []).append((t, what))
                out["loose"].setdefault(_loose(w), []).append((t, what))
        short = words_of(t.abbreviation)
        if _usable(short):
            out["short"].setdefault(_joined(short), []).append((t, f"its abbreviation '{t.abbreviation}'"))
        for g in t.class_guids:
            out["class"].setdefault(g, []).append(t)
    return out


def suggest(columns: Iterable[Column], terms: Iterable[Term]) -> list[Suggestion]:
    """Every suggestion, in the columns' order, then the terms'. Two terms with one name are both suggested."""
    terms = list(terms)
    ix = _index(terms)
    order = {t.key: i for i, t in enumerate(terms)}
    out: list[Suggestion] = []
    for c in columns:
        found: dict[str, list[dict]] = {}

        def add(term: Term, kind: str, words: str) -> None:
            reasons = found.setdefault(term.key, [])            # noqa: B023 -- used within this turn of the loop only
            if kind not in {r["kind"] for r in reasons}:
                reasons.append({"kind": kind, "words": words})

        own = words_of(c.name)
        if _usable(own):
            for t, what in ix["same"].get(_joined(own), []) + ix["short"].get(_joined(own), []):
                add(t, SAME, f"same name as {what}")
            for t, what in ix["loose"].get(_loose(own), []):
                if t.key not in found:
                    add(t, NEAR, f"nearly the same name as {what}: the words are in another order, or singular and plural differ")
            table = words_of(c.table)
            if _usable(table):
                both = (*table, *own)
                for t, what in ix["same"].get(_joined(both), []) + ix["loose"].get(_loose(both), []):
                    if t.key not in found:
                        add(t, TABLE, f"table and column together ({c.table} {c.name}) give {what}")
        for guid, name in c.classes:
            for t in ix["class"].get(guid, []):
                add(t, CLASS, f"matches the data class {name}, which Egeria links to this term")
            w = words_of(name)
            for t, what in ix["same"].get(_joined(w), []) if _usable(w) else []:
                add(t, CLASS, f"matches the data class {name}, which has the same name as {what}")
        out += [Suggestion(c.key, k, tuple(r)) for k, r in sorted(found.items(), key=lambda kv: order[kv[0]])]
    return out
