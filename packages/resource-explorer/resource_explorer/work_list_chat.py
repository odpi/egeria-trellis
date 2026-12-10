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

import contextvars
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
    read: list[dict] = field(default_factory=list)       # compiled: the first EVIDENCE_MEMBERS compilable members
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
                     read=compilable[:EVIDENCE_MEMBERS], not_read=compilable[EVIDENCE_MEMBERS:],
                     datasets=[m for m in members if m["entity_type"] == DATASET])


def prompt_lines(scope: ListScope) -> list[str]:
    """What the model is told about the list, before any evidence: who is on it, and what was and was not read."""
    lines = [(f"Work list: {scope.display_name} ({scope.total} member{'' if scope.total == 1 else 's'}: "
              f"{scope.scope_words()})."),
             "The question is about this list as a whole, not about one resource. Members:"]
    lines += [f"- {m['entity_slug']} ({kind_words(m['entity_type'], 1).split(' ', 1)[1]})" for m in scope.named]
    if scope.more:
        lines.append(f"- and {scope.more} more, not named here.")
    lines.append(read_sentence(scope))
    lines.append("Say which members your answer rests on. A member whose evidence was not read has not been looked "
                 "at for this answer: do not describe it as having or lacking anything.")
    return lines


def read_sentence(scope: ListScope) -> str:
    """Which members' stored evidence was read and which was not, in one sentence."""
    parts = []
    if scope.read:
        parts.append("Stored evidence read for: " + ", ".join(m["entity_slug"] for m in scope.read) + ".")
    else:
        parts.append("No member's stored evidence was read.")
    if scope.not_read:
        parts.append(f"Not read (only the first {EVIDENCE_MEMBERS} are): "
                     + ", ".join(m["entity_slug"] for m in scope.not_read[:NAMED_MEMBERS])
                     + (f" and {len(scope.not_read) - NAMED_MEMBERS} more" if len(scope.not_read) > NAMED_MEMBERS else "")
                     + ".")
    if scope.datasets:
        parts.append(f"Datasets ({', '.join(m['entity_slug'] for m in scope.datasets[:NAMED_MEMBERS])}): "
                     f"{NO_DATASET_EVIDENCE}.")
    return " ".join(parts)


def compile_evidence(registry, scope: ListScope, question: str, *, perspectives=None, budget: int,
                     session_id: str | None = None, instructions_variant: str = "default"):
    """The stored evidence of the members read, as one compile (compile_multi_resource_context: the budget split
    evenly between them). None when no member is compilable. Raises on a failed compile; the caller says so."""
    if not scope.read:
        return None
    from resource_explorer.context_compile import compile_multi_resource_context

    return compile_multi_resource_context(
        registry, [m["entity_slug"] for m in scope.read], question, budget=budget,
        perspectives=list(perspectives or []), session_id=session_id or "",
        instructions_variant=instructions_variant)


# ── The guard on writes made from a list chat ───────────────────────────────────────────────────────────────────────

#: The list the current turn is scoped to, set by the agent for the turn and read by the write tools.
_current: contextvars.ContextVar[ListScope | None] = contextvars.ContextVar("work_list_chat_scope", default=None)


def set_turn_scope(scope: ListScope | None) -> None:
    _current.set(scope)


def turn_scope() -> ListScope | None:
    return _current.get()


def refusal_for_rfa(resource_slug: str) -> str:
    """Why an RFA naming `resource_slug` may not be filed from this turn, or "" when it may. Outside a list chat the
    answer is always "". In a list chat an RFA names exactly one member: never the list itself, and never a resource
    that is not on it."""
    scope = turn_scope()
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
