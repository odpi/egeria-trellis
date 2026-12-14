"""The stage reference page, generated from the analysis catalog (T71-3a).

One table per resource type, one row per catalog entry: its stage, name, what it reads, a cost word and a run-time word.
Nothing here is written by hand: the page is `render(...)` over `analysis_catalog.yaml` (with the installed steps merged in,
as the catalog loads them), and `scripts/generate_stage_reference.py --check` and a test fail when the committed page
differs from it, so the page cannot drift from the catalog.

Public text: the page is for readers outside the project. A catalog sentence that carries an internal word (a decision or
ticket id, a build-step number, a host or a role) is not copied; the row says it is not described yet, and a test holds every
file system row to a clean sentence.
"""
from __future__ import annotations

import re

#: The funnel's order. A stage not listed sorts after these, by name.
STAGE_ORDER = ("scouting", "discovery", "assessment", "analysis", "enrichment", "understanding", "curate", "automate")

#: The cost class letters, in the order a combination is written.
COST_ORDER = ("0", "1", "2", "3", "E")
COST_WORD = {"0": "display", "1": "stored", "2": "metadata", "3": "content", "E": "Egeria"}
COST_MEANING = {
    "display": "shows a stored result; nothing is read or run",
    "stored": "reads Resource Explorer's own stored results; opens no file and no object",
    "metadata": "one look at each name, size and time across the tree (or list calls on an object store); opens no file",
    "content": "opens file contents, within stated limits",
    "Egeria": "work or reads on the Egeria platform",
}
RUN_TIME_WORD = {"fast": "fast", "minutes": "minutes", "medium": "medium", "async": "in the background"}

#: Resource types in page order: (catalog key, heading).
TYPES = (("repo", "Repositories"), ("database", "Databases"), ("filesystem", "File systems"), ("open_data", "Open data"))

NOT_DECLARED = "not declared"
NOT_DESCRIBED = "not described yet"

#: T71-8c's vocabulary: every press is a step; each stage has one survey, which runs that stage's steps in order.
FIRST_SENTENCE = ("Each step carries a stage. Each stage has one survey, which runs that stage's steps in order. The stage "
                  "is a suggested order, not a gate: you can run any step, or any survey, at any stage.")

#: Words that must not reach the public page (public-text rules: no decision ids, host names or internal process words).
INTERNAL = re.compile(
    r"\b(?:D-\d|TR-\d|Q-\d)"
    r"|\b(?:W\d{2}|F\d{1,2}|C[123]|RULING|brief|slice|Architect|Coordinator|builder|build step|Files step|"
    r"step \d|Phase \d|ADR)\b"
    r"|\b[\w-]+\.(?:local|internal|lan)\b", re.I)


def cost_words(cost_class: str) -> str:
    """"3+E" -> "content + Egeria"; "" -> "not declared". An unknown letter is said as itself, never dropped."""
    if not cost_class:
        return NOT_DECLARED
    return " + ".join(COST_WORD.get(c, c) for c in cost_class.split("+"))


def valid_cost_class(cost_class: str) -> bool:
    """Letters from COST_ORDER, each once, in ascending order, joined by "+" with no spaces."""
    parts = cost_class.split("+")
    if not cost_class or any(p not in COST_ORDER for p in parts):
        return False
    return [COST_ORDER.index(p) for p in parts] == sorted(set(COST_ORDER.index(p) for p in parts))


def reads_words(description: str) -> str:
    """The first sentence of the catalog description, whitespace collapsed; NOT_DESCRIBED when it is empty or carries an
    internal word."""
    text = " ".join((description or "").split())
    if not text:
        return NOT_DESCRIBED
    m = re.search(r"(?<=[a-z0-9\)\"'`])\.(?:\s|$)", text)
    sentence = text[:m.start() + 1] if m else text
    return NOT_DESCRIBED if INTERNAL.search(sentence) else sentence


def _stage_key(stage: str) -> tuple:
    return (STAGE_ORDER.index(stage), "") if stage in STAGE_ORDER else (len(STAGE_ORDER), stage)


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def rows_for(entries) -> list[dict]:
    """One row per entry, in funnel order then name."""
    rows = [{"stage": e.intent or NOT_DECLARED, "name": e.name or e.id, "id": e.id, "reads": reads_words(e.description),
             "cost": cost_words(getattr(e, "cost_class", "")), "run_time": RUN_TIME_WORD.get(e.run_time, e.run_time or NOT_DECLARED)}
            for e in entries]
    return sorted(rows, key=lambda r: (_stage_key(r["stage"]), r["name"].lower(), r["id"]))


def render(loaded: dict) -> str:
    """The page, from `{catalog key: [AnalysisCatalogEntry]}` (what `analysis_catalog_reader._load()` returns)."""
    out = ["# Survey stages", "", FIRST_SENTENCE, "",
           "This page is generated from the analysis catalog. Do not edit it by hand.", "",
           "**Cost words.** " + "; ".join(f"*{w}*: {COST_MEANING[w]}" for w in COST_WORD.values()) +
           ". A step that does two kinds of work shows both, for example *content + Egeria*.", ""]
    for key, heading in TYPES:
        rows = rows_for(loaded.get(key) or [])
        out += [f"## {heading}", "", "| Stage | Step | What it reads | Cost | Run time |", "|---|---|---|---|---|"]
        out += [f"| {_cell(r['stage'])} | {_cell(r['name'])} | {_cell(r['reads'])} | {_cell(r['cost'])} | {_cell(r['run_time'])} |"
                for r in rows]
        out.append("")
    return "\n".join(out)
