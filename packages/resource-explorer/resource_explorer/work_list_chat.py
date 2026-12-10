"""Chat scoped to a work list (header/chat PR 2).

While a work list is open the page is about a SET, so a question is answered about the list: the names and kinds of its
members, stored evidence for the first few, and a plain account of which members were read and which were not.

**Decision (project owner, 2026-12-10):** "Yes, split, 8 and 50": stored evidence for the first 8 members (the evidence
budget is split evenly between them, so more would leave each too little), names and kinds for up to 50, and any more
counted.

Datasets (`open_data`) have no question catalog and no stored analyses yet: the compiler would read them as code
repositories and pack the wrong evidence. They are named, and chat says it has no stored evidence for them, never
something compiled for the wrong kind.

Read-only. The only writes a list chat can make go through the RFA tool, which this module guards: an RFA names one
member of the list, never the list and never a resource outside it (`refusal_for_rfa`).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

#: Members whose stored evidence is compiled into the prompt (project owner, 2026-12-10).
from resource_explorer.resource_types import SURVEYED_RESOURCE_TYPES

EVIDENCE_MEMBERS = 8
#: Members named with their kind; any more are counted (project owner, 2026-12-10).
NAMED_MEMBERS = 50
#: The kinds the context compiler reads: the surveyed resource types. A dataset is named, not compiled.
COMPILED_KINDS = SURVEYED_RESOURCE_TYPES
DATASET = "open_data"
KIND_WORDS = {"repo": ("repository", "repositories"), "database": ("database", "databases"),
              "filesystem": ("file system", "file systems"), DATASET: ("dataset", "datasets")}
NO_DATASET_EVIDENCE = "no stored evidence for datasets yet"


def kind_words(kind: str, n: int) -> str:
    one, many = KIND_WORDS.get(kind, (kind or "resource", f"{kind or 'resource'}s"))
    return f"{n} {one if n == 1 else many}"


@dataclass
class ListScope:
    """What a list chat is about. Built from the list as stored, on every turn."""

    slug: str
    display_name: str
    members: list[dict]                       # {entity_slug, entity_type}, in the list's order
    chosen: list[dict] = field(default_factory=list)     # sent to the compile: the first EVIDENCE_MEMBERS compilable
    not_read: list[dict] = field(default_factory=list)   # compilable, past the first EVIDENCE_MEMBERS
    datasets: list[dict] = field(default_factory=list)   # named only

    @property
    def total(self) -> int:
        return len(self.members)

    @property
    def named(self) -> list[dict]:
        return self.members[:NAMED_MEMBERS]

    @property
    def more(self) -> int:
        return max(0, self.total - NAMED_MEMBERS)

    def kinds(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for m in self.members:
            out[m["entity_type"]] = out.get(m["entity_type"], 0) + 1
        return out

    def member_slugs(self) -> set[str]:
        return {m["entity_slug"] for m in self.members}

    def scope_words(self) -> str:
        """The rail's scope line after "scoped to work list <name>": "1 dataset", "3 databases, 2 repositories"."""
        parts = [kind_words(k, n) for k, n in self.kinds().items()]
        return ", ".join(parts) if parts else "no members"


def list_scope(slug: str, registry=None) -> ListScope | None:
    """The scope for the list `slug`, or None when there is no such list."""
    from resource_explorer.work_lists import WorkLists

    wl = WorkLists(registry).get(slug)
    if not wl:
        return None
    members = [{"entity_slug": str(m.get("entity_slug") or ""), "entity_type": str(m.get("entity_type") or "")}
               for m in wl.get("members") or [] if m.get("entity_slug")]
    compilable = [m for m in members if m["entity_type"] in COMPILED_KINDS]
    return ListScope(slug=slug, display_name=str(wl.get("display_name") or slug), members=members,
                     chosen=compilable[:EVIDENCE_MEMBERS], not_read=compilable[EVIDENCE_MEMBERS:],
                     datasets=[m for m in members if m["entity_type"] == DATASET])


def prompt_lines(scope: ListScope) -> list[str]:
    """What the model is told about the list before the compile: who is on it. What was read is said after the compile
    (`read_sentence(outcome)`), from what actually went in."""
    lines = [(f"Work list: {scope.display_name} ({scope.total} member{'' if scope.total == 1 else 's'}: "
              f"{scope.scope_words()})."),
             "The question is about this list as a whole, not about one resource. Members:"]
    lines += [f"- {m['entity_slug']} ({kind_words(m['entity_type'], 1).split(' ', 1)[1]})" for m in scope.named]
    if scope.more:
        lines.append(f"- and {scope.more} more, not named here.")
    return lines


#: Said in the prompt after the read sentence.
READ_RULE = ("Say which members your answer rests on. A member whose stored results did not go into this prompt has "
             "not been looked at for this answer: do not describe it as having or lacking anything.")


def outcome(scope: ListScope, compiled=None, *, compile_failed: str = "", evidence_off: bool = False) -> dict:
    """What the answer rests on, worked out AFTER the compile from what actually went in (never from what was
    chosen): `read` = members whose stored results were packed into the prompt; `no_results` = chosen and compiled,
    but nothing stored was packed; `not_read` = the compilable members past the first EVIDENCE_MEMBERS, plus the
    chosen ones when nothing was compiled (evidence off, or the compile failed). Lists of member slugs."""
    chosen = [m["entity_slug"] for m in scope.chosen]
    packed_into = _members_packed(compiled, chosen)
    compiled_at_all = compiled is not None and not compile_failed and not evidence_off
    read = [s for s in chosen if s in packed_into] if compiled_at_all else []
    no_results = [s for s in chosen if s not in packed_into] if compiled_at_all else []
    not_read = ([] if compiled_at_all or not chosen else chosen) + [m["entity_slug"] for m in scope.not_read]
    return {"slug": scope.slug, "display_name": scope.display_name, "total": scope.total,
            "read": read, "no_results": no_results, "not_read": not_read,
            "datasets": [m["entity_slug"] for m in scope.datasets],
            "named": len(scope.named), "more": scope.more,
            "compile_failed": compile_failed, "evidence_off": bool(evidence_off and chosen)}


def _members_packed(compiled, chosen: list[str]) -> set[str]:
    """The chosen members with at least one stored result packed into `compiled`. A multi-resource compile names each
    packed entry's resource (`resource_slug`, normalised); a single-member compile's entries are all that member's."""
    if compiled is None or not str(getattr(compiled, "text", "") or "").strip():
        return set()
    manifest = getattr(compiled, "manifest", None) or {}
    packed = [p for p in (manifest.get("packed") or []) if isinstance(p, dict)]
    if not packed:
        return set()
    if len(chosen) == 1:
        return set(chosen)
    norm = {_norm(s): s for s in chosen}
    return {norm[_norm(p["resource_slug"])] for p in packed if _norm(p.get("resource_slug") or "") in norm}


def _norm(slug: str) -> str:
    """A slug as the compile stamps it on a packed entry (`ProjectRegistry._normalize_slug`: "-" to "_", lower case),
    so "egeria-python" on the list matches "egeria_python" in the manifest."""
    from resource_explorer.registry import ProjectRegistry

    return ProjectRegistry._normalize_slug(str(slug or "").strip())


def read_sentence(o: dict) -> str:
    """Which members' stored results went into the prompt and which did not, from `outcome(...)`."""
    parts = []
    if o["read"]:
        parts.append("Stored results in this prompt for: " + ", ".join(o["read"]) + ".")
    elif o["compile_failed"]:
        parts.append(f"No member's stored results are in this prompt: they could not be read ({o['compile_failed']}).")
    elif o["evidence_off"]:
        parts.append("No member's stored results are in this prompt: compiled evidence is off.")
    else:
        parts.append("No member's stored results are in this prompt.")
    if o["no_results"]:
        parts.append("Compiled, with no stored results: " + ", ".join(o["no_results"]) + ".")
    if o["not_read"]:
        shown = o["not_read"][:NAMED_MEMBERS]
        extra = len(o["not_read"]) - len(shown)
        parts.append("Not read: " + ", ".join(shown) + (f" and {extra} more" if extra else "")
                     + f" (at most {EVIDENCE_MEMBERS} are read).")
    if o["datasets"]:
        parts.append(f"Datasets ({', '.join(o['datasets'][:NAMED_MEMBERS])}): {NO_DATASET_EVIDENCE}.")
    return " ".join(parts)


def compile_evidence(registry, scope: ListScope, question: str, *, perspectives=None, budget: int,
                     session_id: str | None = None, instructions_variant: str = "default"):
    """The stored evidence of the members read, as one compile (compile_multi_resource_context: the budget split
    evenly between them). None when no member is compilable. Raises on a failed compile; the caller says so."""
    if not scope.chosen:
        return None
    from resource_explorer.context_compile import compile_multi_resource_context

    return compile_multi_resource_context(
        registry, [m["entity_slug"] for m in scope.chosen], question, budget=budget,
        perspectives=list(perspectives or []), session_id=session_id or "",
        instructions_variant=instructions_variant)


# ── The guard on writes made from a list chat ───────────────────────────────────────────────────────────────────────

def refusal_for_rfa(resource_slug: str, scope: ListScope | None) -> str:
    """Why an RFA naming `resource_slug` may not be filed from a chat about `scope`, or "" when it may. `scope` is the
    list the AGENT is on this turn, passed by its own RFA tool (never ambient state, which a tool run on another thread
    would not see). No list: nothing is refused. On a list an RFA names exactly one member: never the list itself, and
    never a resource that is not on it."""
    if scope is None:
        return ""
    slug = (resource_slug or "").strip()
    if not slug or slug == scope.slug:
        return (f"Error: an RFA raised from the work list {scope.display_name} names one member of it, never the "
                f"list. Name the member it is about.")
    if slug not in scope.member_slugs():
        return (f"Error: {slug} is not on the work list {scope.display_name}, which this chat is about. "
                f"An RFA from here names one of its members.")
    return ""
