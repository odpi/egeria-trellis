"""T71-8a: a step whose input is missing runs the missing step first, in the same queued run.

The owner's gate walk (2026-12-13) found a file system walked by Resource Explorer with no data-file profiles: Start
offered "Match data classes", the server refused it ("No data-file profiles to match yet. Profile the data files
first"), and the card went on offering Match. T71-3's rule is that a step needing another step's output says which and
offers that step's press. Here that is one table: a press, and the presses whose output it reads. A press whose input
is missing is offered, and runs, as ONE chain (filesystem_chain): the missing steps first, then the press, in order. A
prerequisite that does not finish stops the rest: the press after it would only be refused.

Never past a cost unsaid: a prerequisite that reads file content (Profile does) is said before it starts, with its
measured cost where one exists (filesystem_stage_surveys.estimate), on the press's confirm line.

The table, as built (T71-8a):
  match-classes ← profile   (Match reads the newest profile run's columns: file_class_match.run_file_class_match)
"""
from __future__ import annotations

#: press -> the presses whose output it reads, in the order they must run.
PREREQUISITES: dict[str, tuple[str, ...]] = {
    "match-classes": ("profile",),
}

#: The prerequisites that read file contents: said, with their cost, before the chain starts.
READS_CONTENT = frozenset({"profile"})


def _has_profiles(registry, slug: str) -> bool:
    return bool(registry.list_filesystem_file_column_runs(slug))


#: press -> whether its output is there now. A press with no entry here is never a missing prerequisite.
MET = {"profile": _has_profiles}


def missing(registry, slug: str, press: str) -> list[str]:
    """The prerequisites of `press` whose output is not there, deepest first, each once."""
    out: list[str] = []

    def visit(p: str) -> None:
        for pre in PREREQUISITES.get(p, ()):
            if pre in out:
                continue
            visit(pre)
            met = MET.get(pre)
            if met is not None and not met(registry, slug):
                out.append(pre)

    visit(press)
    return out


def step_of(press: str):
    """The stage-survey Step for a press (filesystem_stage_surveys), whatever stage holds it."""
    from resource_explorer.filesystem_stage_surveys import STEPS

    for steps in STEPS.values():
        for s in steps:
            if s.kind == "press" and s.press == press and not s.content:
                return s
    raise ValueError(f"no step runs the press {press!r}")


def _step_dict(s) -> dict:
    return {"id": s.id, "label": s.label, "kind": s.kind, "press": s.press, "content": s.content,
            "analysis_id": s.analysis_id}


def chain_steps(registry, slug: str, press: str) -> list[dict]:
    """The steps the press runs now: its missing prerequisites first, then itself (filesystem_chain step dicts)."""
    return [_step_dict(step_of(p)) for p in [*missing(registry, slug, press), press]]


def words(steps: list[dict]) -> str:
    """"Profile data files, then Match data classes · 2 steps". No " · " inside the labels (the row splits on it)."""
    labels = [s["label"] for s in steps]
    return labels[0] if len(labels) == 1 else f"{', then '.join(labels)} · {len(labels)} steps"


def reads_words(registry, slug: str, steps: list[dict], files: int | None = None) -> str:
    """What the prerequisites that read file contents will read, and how long they took here or on similar size, for
    the confirm line; "" when none reads content."""
    from resource_explorer.filesystem_stage_surveys import estimate

    parts = []
    for s in steps:
        if s.get("press") in READS_CONTENT:
            est = estimate(registry, slug, step_of(s["press"]), files)
            parts.append(f"{s['label']} reads file contents: {est['words']}")
    return "; ".join(parts)
