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
  duplicates ← hashes       (Duplicate files compares the content hashes a walk kept; without any it can only say so)
  profile ← walk            (Profile reads the newest walk's per-file rows: file_profiles.walk_data_files, which refuses
                             "no walk of this file system yet" without one)

"walk" is not one press: it is whichever press leaves a walk with per-file rows on this file system, by who leads
(`walk_step_id`). Where Resource Explorer leads that is "Detail every file" (Survey). Where Egeria's Folder Survey leads,
Survey submits Egeria's survey again and keeps no rows of Resource Explorer's own, so the walk is "Measure beside
Egeria's survey". Where nobody can be shown to read the path, no step would walk it: `CannotWalkHere` carries the reach
check's words, and no chain is offered (a press is never offered when its first step would refuse for a known reason).
"""
from __future__ import annotations

#: press -> the presses whose output it reads, in the order they must run.
PREREQUISITES: dict[str, tuple[str, ...]] = {
    "match-classes": ("profile",),
    "profile": ("walk",),
    "layout-compare": ("egeria-survey",),
    "duplicates": ("hashes",),
}

#: The prerequisites that read file contents: said, with their cost, before the chain starts.
READS_CONTENT = frozenset({"profile"})


def _has_profiles(registry, slug: str, **_) -> bool:
    return bool(registry.list_filesystem_file_column_runs(slug))


def _has_walk(registry, slug: str, **_) -> bool:
    """A walk with per-file rows, the one thing Profile reads (file_profiles.walk_data_files)."""
    return bool(registry.list_filesystem_walk_runs(slug))


def _has_hashes(registry, slug: str, **_) -> bool:
    """A hash that still stands: a kept walk hashed the file, and no later walk saw it changed or gone. Hashes that are all
    out of date are not met: a run could only say so again."""
    from trellis_analytics_re.ods import OdsReader, filesystem_hashes_standing

    return filesystem_hashes_standing(OdsReader(registry.database_url), slug) > 0


def _when(text: str):
    from datetime import UTC, datetime

    try:
        at = datetime.fromisoformat(str(text).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def egeria_surveyed_since_publish(registry, slug: str, profile_id: str = "", **_) -> bool:
    """Compare's input (live check, 2026-12-20): an Egeria Folder Survey report, read back, that is newer than this
    profile's latest publish here. Egeria checks a layout only in a survey that ran after the folder was bound to it, so an
    older report says nothing about it. Met (nothing to run first) where Egeria does not lead this file system, where the
    profile has no publish recorded here (Compare says "not published"), and where either time cannot be read (Compare
    then says what the report holds, as before)."""
    from resource_explorer import file_reach
    from resource_explorer import layout_publish as lp
    from resource_explorer.folder_survey_view import newest_egeria_report

    fs = registry.get_filesystem(slug)
    if fs is None or file_reach.fork_for(registry, fs).state not in (file_reach.EGERIA, file_reach.EXPECTED):
        return True
    record = lp.last_records(registry, slug).get(profile_id) or {}
    if record.get("choice") != lp.RECORD_PUBLISHED:
        return True
    published_at = _when(record.get("changed_at") or "")
    if published_at is None:
        return True
    newest = newest_egeria_report(registry, slug)
    if not newest:
        return False
    surveyed_at = _when(newest.get("at") or "")
    return surveyed_at is None or surveyed_at > published_at


#: press -> whether its output is there now. A press with no entry here is never a missing prerequisite.
MET = {"profile": _has_profiles, "walk": _has_walk, "hashes": _has_hashes, "egeria-survey": egeria_surveyed_since_publish}

#: Egeria's Folder Survey run again, then the wait for its report: the two steps "egeria-survey" stands for. Survey
#: only submits Egeria's survey (it takes minutes); the wait reads it back (filesystem_chain._await_egeria).
EGERIA_SURVEY_STEPS = (
    {"id": "egeria-survey", "label": "Run Egeria's folder survey", "kind": "press", "press": "survey", "content": "",
     "analysis_id": ""},
    {"id": "await-egeria", "label": "Wait for Egeria's survey report", "kind": "await-egeria", "press": "",
     "content": "", "analysis_id": ""},
)
COMPARE_STEP = {"id": "layout-compare", "label": "Compare layout with Egeria", "kind": "press",
                "press": "layout-compare", "content": "", "analysis_id": ""}

#: Said on the card beside Compare when its input is missing.
SURVEY_BEFORE_PUBLISH_WORDS = ("Egeria's newest folder survey of this folder ran before this layout was last "
                               "published, so it did not check it")


#: Egeria leads, and this server cannot open the path "Detail every file" would read.
MEASURE_CANNOT_READ = ("Egeria's Folder Survey leads here, and Detail every file reads the folder on this server, which "
                       "cannot read it: {why}")


class CannotWalkHere(Exception):
    """No step can walk this file system here: the reach check says nobody can be shown to read the path. The words are
    the reach check's own."""


def walk_step_id(registry, slug: str) -> str:
    """The stage step that leaves a walk with per-file rows, by who leads (file_reach): "walk" (Survey) where Resource
    Explorer leads, "measure" (Detail every file, beside Egeria's survey) where Egeria's Folder Survey leads. Raises CannotWalkHere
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


def missing(registry, slug: str, press: str, *, profile_id: str = "") -> list[str]:
    """The prerequisites of `press` whose output is not there, deepest first, each once. `profile_id`: the layout
    profile a layout press is for."""
    out: list[str] = []

    def visit(p: str) -> None:
        for pre in PREREQUISITES.get(p, ()):
            if pre in out:
                continue
            met = MET.get(pre)
            if met is None or met(registry, slug, profile_id=profile_id):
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
    """A chain step. Its label is the step's short name where it has one (W2b part 5, K-2): the walk a chain adds reads
    "Detail every file", the workbench's own press, on the card and in the run's entries."""
    return {"id": s.id, "label": s.short or s.label, "kind": s.kind, "press": s.press, "content": s.content,
            "analysis_id": s.analysis_id}


def chain_steps(registry, slug: str, press: str, *, profile_id: str = "") -> list[dict]:
    """The steps the press runs now: its missing prerequisites first, then itself (filesystem_chain step dicts). A
    missing walk is the step that walks here (walk_step_id); raises CannotWalkHere when none can. A layout press's
    steps carry its `profile_id`."""
    out = []
    for p in [*missing(registry, slug, press, profile_id=profile_id), press]:
        if p == "walk":
            out.append(_step_dict(step_by_id(walk_step_id(registry, slug))))
        elif p == "hashes":
            beside = walk_step_id(registry, slug) == "measure"
            out.append(_step_dict(step_by_id("hashes-beside" if beside else "hashes")))
        elif p == "duplicates":
            out.append(_step_dict(step_by_id("duplicates")))
        elif p == "egeria-survey":
            out.extend({**s, "profile_id": profile_id} for s in EGERIA_SURVEY_STEPS)
        elif p == "layout-compare":
            out.append({**COMPARE_STEP, "profile_id": profile_id})
        else:
            out.append(_step_dict(step_of(p)))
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
