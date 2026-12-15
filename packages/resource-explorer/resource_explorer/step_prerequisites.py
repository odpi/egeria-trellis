"""T71-8a: a step whose input is missing runs the missing step first, in the same queued run.

The owner's gate walk (2026-12-13) found a file system walked by Resource Explorer with no data-file profiles: Start
offered "Match data classes", the server refused it ("No data-file profiles to match yet. Profile the data files
first"), and the card went on offering Match. T71-3's rule is that a step needing another step's output says which and
offers that step's press. Here that is one table: a press, and the presses whose output it reads. A press whose input
is missing is offered, and runs, as ONE chain (filesystem_chain): the missing steps first, then the press, in order. A
prerequisite that does not finish stops the rest: the press after it would only be refused.

Never past a cost unsaid: a prerequisite that reads file content (Profile does) is said before it starts, with its
measured cost where one exists (filesystem_stage_surveys.estimate), on the press's confirm line.

The table, as built (T71-8a, S8g B1):
  match-classes ← profile   (Match reads the newest profile run's columns: file_class_match.run_file_class_match)
  profile ← walk            (Profile reads the newest walk's per-file rows: file_profiles.walk_data_files, which refuses
                             "no walk of this file system yet" without one)

"walk" is not one press: it is whichever press leaves a walk with per-file rows on this file system, by who leads
(`walk_step_id`). Where Resource Explorer leads that is "Walk the folders" (Survey). Where Egeria's Folder Survey leads,
Survey submits Egeria's survey again and keeps no rows of Resource Explorer's own, so the walk is "Measure beside
Egeria's survey". Where nobody can be shown to read the path, no step would walk it: `CannotWalkHere` carries the reach
check's words, and no chain is offered (a press is never offered when its first step would refuse for a known reason).
"""
from __future__ import annotations

#: press -> the presses whose output it reads, in the order they must run.
PREREQUISITES: dict[str, tuple[str, ...]] = {
    "match-classes": ("profile",),
    "profile": ("walk",),
}

#: The prerequisites that read file contents: said, with their cost, before the chain starts.
READS_CONTENT = frozenset({"profile"})


def _has_profiles(registry, slug: str) -> bool:
    return bool(registry.list_filesystem_file_column_runs(slug))


def _has_walk(registry, slug: str) -> bool:
    """A walk with per-file rows, the one thing Profile reads (file_profiles.walk_data_files)."""
    return bool(registry.list_filesystem_walk_runs(slug))


#: press -> whether its output is there now. A press with no entry here is never a missing prerequisite.
MET = {"profile": _has_profiles, "walk": _has_walk}


#: Egeria leads, and this server cannot open the path "Measure beside Egeria's survey" would walk.
MEASURE_CANNOT_READ = ("Egeria's Folder Survey leads here, and Measure beside it walks the folder on this server, which "
                       "cannot read it: {why}")


class CannotWalkHere(Exception):
    """No step can walk this file system here: the reach check says nobody can be shown to read the path. The words are
    the reach check's own."""


def walk_step_id(registry, slug: str) -> str:
    """The stage step that leaves a walk with per-file rows, by who leads (file_reach): "walk" (Survey) where Resource
    Explorer leads, "measure" (Measure beside Egeria's survey) where Egeria's Folder Survey leads. Raises CannotWalkHere
    with the reach check's words otherwise. Reads the registry, and where Egeria leads one stat of the path: "Measure
    beside" walks the folder on THIS server (walk_extensions.run_alongside_egeria), so Egeria reading it is not enough."""
    from resource_explorer import file_reach

    fs = registry.get_filesystem(slug)
    fork = file_reach.fork_for(registry, fs)
    if fork.state in (file_reach.EGERIA, file_reach.EXPECTED):
        readable, why = file_reach.re_can_read(getattr(fs, "local_mount_point", "") or "")
        if not readable:
            raise CannotWalkHere(MEASURE_CANNOT_READ.format(why=why))
        return "measure"
    if fork.surveyor == file_reach.SURVEYOR_RE:
        return "walk"
    why = file_reach.refusal_words(fork, for_egeria_lead=True) or fork.sentence or file_reach.NOT_CHECKED_WORDS
    raise CannotWalkHere(why)


def missing(registry, slug: str, press: str) -> list[str]:
    """The prerequisites of `press` whose output is not there, deepest first, each once."""
    out: list[str] = []

    def visit(p: str) -> None:
        for pre in PREREQUISITES.get(p, ()):
            if pre in out:
                continue
            met = MET.get(pre)
            if met is None or met(registry, slug):
                continue    # its output is there: what it would have needed is not needed now
            visit(pre)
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


def step_by_id(step_id: str):
    """The stage-survey Step with this id, whatever stage holds it."""
    from resource_explorer.filesystem_stage_surveys import STEPS

    for steps in STEPS.values():
        for s in steps:
            if s.id == step_id:
                return s
    raise ValueError(f"no stage step {step_id!r}")


def _step_dict(s) -> dict:
    return {"id": s.id, "label": s.label, "kind": s.kind, "press": s.press, "content": s.content,
            "analysis_id": s.analysis_id}


def chain_steps(registry, slug: str, press: str) -> list[dict]:
    """The steps the press runs now: its missing prerequisites first, then itself (filesystem_chain step dicts). A
    missing walk is the step that walks here (walk_step_id); raises CannotWalkHere when none can."""
    out = []
    for p in [*missing(registry, slug, press), press]:
        out.append(_step_dict(step_by_id(walk_step_id(registry, slug)) if p == "walk" else step_of(p)))
    return out


def words(steps: list[dict]) -> str:
    """"Profile data files, then Match data classes · 2 steps". No " · " inside the labels (the row splits on it)."""
    labels = [s["label"] for s in steps]
    return labels[0] if len(labels) == 1 else f"{', then '.join(labels)} · {len(labels)} steps"


def reads_words(registry, slug: str, steps: list[dict], files: int | None = None) -> str:
    """What the prerequisites that read the file system will read, and how long they took here or on similar size, for
    the confirm line: the content readers, and a walk the chain adds. "" when none does."""
    from resource_explorer.filesystem_stage_surveys import estimate

    parts = []
    for s in steps:
        if s.get("press") in READS_CONTENT or s.get("content"):
            est = estimate(registry, slug, step_by_id(s["id"]), files)
            parts.append(f"{s['label']} reads file contents: {est['words']}")
        elif s.get("id") == "walk":
            # S8g B1: the walk a chain adds reads no contents, but it is not free: its cost is said too.
            est = estimate(registry, slug, step_by_id("walk"), files)
            parts.append(f"{s['label']} reads names, sizes and times: {est['words']}")
    return "; ".join(parts)
