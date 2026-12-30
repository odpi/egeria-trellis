"""One survey per stage for a file system: Scouting, Discovery, Assessment and Analysis.

Each stage survey is a chain of steps that already exist. Each step stays pressable on its own in the workbench. The page
runs a chain the way Derive runs its steps: one queued run per step, started in turn, and each step's activity entry says
"step N of M" of its stage's survey. The default press runs Scouting only. Any survey can run at any stage: the stage is the
suggested order, not a gate, so a survey is never refused because an earlier stage has not run. A step that needs another
step's output says which step that is, and offers that step's press.

Before a press, every step says what it costs (`plan`): from measured history, "about N minutes on similar size", or with
no history its caps ("reads at most ...") and "not measured yet". Above the per-kind threshold (`ask_threshold_seconds`) the
page asks once before it starts. Every press records its wall time and the bytes it read (`record_press_cost`), beside the
derived steps' own `step_cost_observer` records, so the next estimate is measured, not guessed.

The price line before the walk is computed when a walk ends and stored (`store_price`), and the card's read serves the
stored line (`stored_price`), so the read answers from stored rows.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, replace
from datetime import UTC, datetime

log = logging.getLogger(__name__)

STAGES = ("scouting", "discovery", "assessment", "analysis")
STAGE_LABEL = {"scouting": "Scouting", "discovery": "Discovery", "assessment": "Assessment", "analysis": "Analysis"}

#: Words for the Start card's lines that need Analysis, until it has run (never a zero).
NOT_LOOKED_AT_YET = "not looked at yet"
NOT_MEASURED_YET = "not measured yet"

#: The per-kind threshold above which a stage survey asks once before it starts: measured minutes. Provisional, until the
#: baseline sets it; an operator overrides it per kind (`RE_STAGE_SURVEY_ASK_MINUTES_FILESYSTEM`) or for every kind
#: (`RE_STAGE_SURVEY_ASK_MINUTES`).
ASK_MINUTES_DEFAULT = 10.0
ASK_ENV = "RE_STAGE_SURVEY_ASK_MINUTES"

#: The step key a press's cost is recorded under in `step_runs` (entity_type filesystem).
PRESS_COST_PREFIX = "press:"
#: The setting the card's stored price line is kept under, per file system.
PRICE_KEY = "filesystem_price_line:"

#: Who leads: a step offered only where Resource Explorer walks, only beside Egeria's survey, or either.
ANY, RE_LEADS, EGERIA_LEADS = "any", "re", "egeria"


#: W2b part 5 (K-2): Resource Explorer's own pass over the files has one name wherever it is offered: "Detail every file".
DETAIL_PRESS = "Detail every file"
#: Where Egeria leads, Scouting's step submits Egeria's Folder Survey instead: a different action, so a different name.
EGERIA_SURVEY_PRESS = "Run Egeria's folder survey"


@dataclass(frozen=True)
class Step:
    id: str                 # unique within its stage
    label: str              # the person's words
    kind: str               # "check" | "press" | "analysis"
    catalog_id: str         # the catalog entry whose stage and cost class it carries
    press: str = ""         # the queued press id (filesystem_press.WHAT), for kind "press"
    content: str = ""       # the walk's content work, for a walk press: "heads" | "hashes" | ""
    analysis_id: str = ""   # the derived step, for kind "analysis"
    lead: str = ANY
    cost_class: str = ""    # when the step costs more than its catalog entry says (a walk that also reads content)
    short: str = ""         # W2b part 5 (K-2): its name in a chain of other stages' steps ("Detail every file"), else label
    egeria_label: str = ""  # its label where Egeria leads, when the press does something else there


def _steps() -> dict[str, tuple[Step, ...]]:
    return {
        "scouting": (
            Step("check", "Check", "check", "resource_reachability"),
            Step("walk", f"{DETAIL_PRESS} (names, sizes and times only)", "press", "filesystem_inventory", press="survey",
                 short=DETAIL_PRESS, egeria_label=EGERIA_SURVEY_PRESS),
        ),
        "discovery": (
            Step("heads", "Narrative file heads", "press", "narrative_heads", press="survey", content="heads",
                 lead=RE_LEADS, cost_class="2+3"),
            Step("measure", f"{DETAIL_PRESS} (owners and README heads)", "press", "narrative_heads",
                 press="measure", content="heads", lead=EGERIA_LEADS, cost_class="2+3", short=DETAIL_PRESS),
            # T71-8d: what is in here, from the walk's names only: kinds of content, and the layouts the top folder
            # and its notable sub-folders resemble (a listing; nothing is chosen or promoted).
            Step("contents", "Kinds of content and layouts, per sub-folder", "press", "fs_layout_suggest",
                 press="discovery-contents"),
        ),
        "assessment": (
            Step("hashes", "Content hashes", "press", "filesystem_inventory", press="survey", content="hashes",
                 lead=RE_LEADS, cost_class="2+3"),
            Step("hashes-beside", "Content hashes (beside Egeria's survey)", "press", "filesystem_inventory",
                 press="measure", content="hashes", lead=EGERIA_LEADS, cost_class="2+3"),
            Step("suggest", "Layout suggestions (from names)", "analysis", "fs_layout_suggest", analysis_id="fs_layout_suggest"),
            Step("layout", "Layout conformance", "analysis", "fs_layout_conformance", analysis_id="fs_layout_conformance"),
            Step("permissions", "Permissions", "analysis", "fs_permissions", analysis_id="fs_permissions"),
            Step("duplicates", "Duplicate files", "analysis", "fs_duplicates", analysis_id="fs_duplicates"),
            Step("activity", "File activity", "analysis", "fs_activity", analysis_id="fs_activity"),
        ),
        "analysis": (
            Step("profile", "Profile data files", "press", "file_profiles", press="profile"),
            Step("match", "Match data classes", "press", "file_data_class_match", press="match-classes"),
            Step("narratives", "Read narrative files in full", "press", "narrative_docs", press="read-narratives"),
            Step("signals", "Layout signals", "analysis", "fs_layout_signals", analysis_id="fs_layout_signals"),
            Step("change", "File system change", "analysis", "fs_change_rates", analysis_id="fs_change_rates"),
            # Last: it reads the profiled columns and their data classes.
            Step("terms", "Suggest glossary terms", "press", "semantic_suggestions", press="suggest-terms"),
        ),
    }


STEPS = _steps()


def steps_for(stage: str, lead: str) -> list[Step]:
    """The steps of a stage's survey where `lead` ("re" | "egeria" | "") leads. With no lead known yet, the walk presses
    where Resource Explorer leads are offered: the press itself says who can lead when it is pressed."""
    if stage not in STEPS:
        raise ValueError(f"unknown stage {stage!r}: one of {', '.join(STAGES)}")
    here = lead or RE_LEADS
    steps = [s for s in STEPS[stage] if s.lead in (ANY, here)]
    return [replace(s, label=s.egeria_label) if here == EGERIA_LEADS and s.egeria_label else s for s in steps]


# ── Cost: what each step reads, from measured history or its caps ─────────────────────────────────────────────────

def _caps_words(step: Step) -> str:
    """What the step reads at most, from the code's own limits: said before a step that has never been measured."""
    from resource_explorer.byte_format import format_bytes
    from resource_explorer.surveyors.filesystem import file_class_match as fcm
    from resource_explorer.surveyors.filesystem import file_profiles as fp
    from resource_explorer.surveyors.filesystem import local_filesystem_surveyor as lfs
    from resource_explorer.surveyors.filesystem import walk_extensions as we

    walk = (f"one look at each name, size and time, at most {lfs.DEFAULT_MAX_ENTRIES:,} entries "
            f"and {lfs.DEFAULT_MAX_DEPTH} folders deep")
    if step.kind == "check":
        return "one folder check and one access check; opens no file"
    if step.kind == "analysis":
        return "reads the newest file detail; opens no file"
    if step.press in ("survey", "measure") and step.content == "heads":
        return (f"{walk}; reads at most {format_bytes(we.NARRATIVE_READ_BYTES)} of each of at most "
                f"{we.NARRATIVE_MAX_READS:,} narrative files")
    if step.press in ("survey", "measure") and step.content == "hashes":
        return (f"{walk}; hashes files up to {format_bytes(we.HASH_MAX_BYTES_DEFAULT)}, reading at most "
                f"{format_bytes(we.HASH_BUDGET_BYTES_DEFAULT)} or {we.HASH_BUDGET_SECONDS_DEFAULT} s of hashing")
    if step.press in ("survey", "measure"):
        return f"{walk}; opens no file"
    if step.press == "profile":
        return f"reads at most {format_bytes(fp.PROFILE_LIMIT_BYTES)} of each data file; CSV files may go to Egeria"
    if step.press == "match-classes":
        return (f"reads at most {format_bytes(fcm.SAMPLE_BYTES)} of each profiled file and {fcm.MAX_VALUES} values "
                "per column; reads Egeria's data classes")
    if step.press == "suggest-terms":
        return "reads the profiled column names and Egeria's glossary terms; opens no file"
    if step.press == "discovery-contents":
        return "reads the names and sizes in the newest file detail; opens no file"
    if step.press == "read-narratives":
        return (f"reads each narrative file that was found, whole, up to {format_bytes(we.NARRATIVE_MAX_FILE_BYTES)} "
                f"each, at most {we.NARRATIVE_MAX_READS:,} files")
    return ""


def press_step_key(press: str, content: str = "") -> str:
    return f"{PRESS_COST_PREFIX}{press}{':' + content if content else ''}"


def history_key(step: Step) -> str:
    if step.kind == "analysis":
        from resource_explorer.workflows.analysis import filesystem_library_step_key

        return filesystem_library_step_key(step.analysis_id) or step.analysis_id
    if step.kind == "check":
        return press_step_key("check")
    return press_step_key(step.press, step.content)


def _wall_seconds(row: dict) -> float | None:
    m = row.get("metrics") if isinstance(row.get("metrics"), dict) else {}
    ms = m.get("wall_ms")
    return float(ms) / 1000.0 if isinstance(ms, (int, float)) else None


def _minutes_words(seconds: float) -> str:
    if seconds < 60:
        return "under a minute"
    minutes = round(seconds / 60)
    return f"about {minutes} minute{'' if minutes == 1 else 's'}"


def short_caps_words(step: Step) -> str:
    """S8g C1: the stage line's caps for a step that opens files, short: "reads at most 2.1 GB or 300 s of hashing". ''
    for a step that opens no file (its cost is the walk's, or a read of stored rows)."""
    from resource_explorer.byte_format import format_bytes
    from resource_explorer.surveyors.filesystem import file_class_match as fcm
    from resource_explorer.surveyors.filesystem import file_profiles as fp
    from resource_explorer.surveyors.filesystem import walk_extensions as we

    if step.kind != "press":
        return ""
    if step.content == "hashes":
        budget = we.HashBudget()
        return f"reads at most {format_bytes(budget.max_bytes)} or {int(budget.max_seconds)} s of hashing"
    if step.content == "heads":
        return (f"reads at most {format_bytes(we.NARRATIVE_READ_BYTES)} of each of at most "
                f"{we.NARRATIVE_MAX_READS:,} narrative files")
    if step.press == "profile":
        return f"reads at most {format_bytes(fp.PROFILE_LIMIT_BYTES)} of each data file"
    if step.press == "match-classes":
        return f"reads at most {format_bytes(fcm.SAMPLE_BYTES)} of each profiled file"
    return ""


#: The provenance's own mount kinds (reach_provenance) that are network mounts, by family.
_NETWORK_KINDS = {"smb": "SMB", "nfs4": "NFS", "nfs": "NFS", "sshfs": "SSHFS"}


def on_network_mount(registry, slug: str) -> str:
    """S8g C1: the network family a file system is read through ("SMB", "NFS", ...), '' when local or not recorded. From
    the mount the last walk or check recorded (mount_source.stored), else the reach provenance's own `mount_kind`."""
    from resource_explorer import mount_source

    try:
        fs = registry.get_filesystem(slug)
    except Exception:
        log.warning("%s: could not read the file system's mount", slug, exc_info=True)
        return ""
    if fs is None:
        return ""
    src = mount_source.stored(fs)
    if src is not None and src.network:
        return src.family
    return _NETWORK_KINDS.get(str(getattr(fs, "mount_kind", "") or "").lower(), "")


def estimate(registry, slug: str, step: Step, files: int | None) -> dict:
    """{measured, seconds, words}. This file system's last measured run first; else the median per-file rate of other
    file systems, scaled to this one's file count ("on similar size"); else the caps and "not measured yet"."""
    key = history_key(step)
    try:
        rows = registry.query_step_runs(step_key=key, entity_type="filesystem", limit=200)
    except Exception:
        log.warning("%s: could not read the cost history of %s", slug, key, exc_info=True)
        rows = []
    own = [r for r in rows if r.get("slug") == slug and _wall_seconds(r) is not None]
    if own:
        s = _wall_seconds(own[0])
        return {"measured": True, "seconds": s, "words": f"{_minutes_words(s)}, as its last run here"}
    rates = []
    for r in rows:
        s, m = _wall_seconds(r), (r.get("metrics") if isinstance(r.get("metrics"), dict) else {})
        n = m.get("files")
        if s is not None and isinstance(n, (int, float)) and n > 0:
            rates.append(s / float(n))
    if rates and files:
        rates.sort()
        mid = len(rates) // 2
        rate = rates[mid] if len(rates) % 2 else (rates[mid - 1] + rates[mid]) / 2
        s = rate * files
        return {"measured": True, "seconds": s, "words": f"{_minutes_words(s)} on similar size"}
    caps = _caps_words(step)
    return {"measured": False, "seconds": None, "words": f"{caps} · {NOT_MEASURED_YET}" if caps else NOT_MEASURED_YET}


def own_seconds(registry, slug: str, step: Step) -> float | None:
    """How long this step took when it last ran on this file system; None when no timed run of it is held."""
    rows = registry.query_step_runs(slug=slug, step_key=history_key(step), entity_type="filesystem", limit=20)
    return next((s for s in map(_wall_seconds, rows) if s is not None), None)


def ask_threshold_seconds(kind: str = "filesystem") -> float:
    for name in (f"{ASK_ENV}_{kind.upper()}", ASK_ENV):
        raw = os.environ.get(name, "").strip()
        if raw:
            try:
                return max(0.0, float(raw)) * 60.0
            except ValueError:
                log.warning("%s=%r is not a number of minutes; using the default", name, raw)
    return ASK_MINUTES_DEFAULT * 60.0


def _catalog() -> dict[str, str]:
    """{catalog id: cost class} of the file-system entries, with the installed steps merged in as the catalog loads them."""
    from resource_explorer.surveyors import analysis_catalog_reader as acr

    try:
        return {e.id: str(getattr(e, "cost_class", "") or "") for e in acr._load()["filesystem"]}
    except Exception:
        log.warning("the analysis catalog could not be read for the stage surveys", exc_info=True)
        return {}


def _lead(fork) -> str:
    from resource_explorer import file_reach

    if getattr(fork, "surveyor", "") == file_reach.SURVEYOR_EGERIA:
        return EGERIA_LEADS
    if getattr(fork, "surveyor", "") == file_reach.SURVEYOR_RE:
        return RE_LEADS
    return ""


# ── What each stage says beside its steps ─────────────────────────────────────────────────────────────────────────

def sensitive_line(class_match: dict | None, prerequisite: dict | None = None) -> dict:
    """Personal or sensitive data, shown in Assessment, from Match data classes (an Analysis step). Without a Match run
    it says what it needs and offers that press: never blocked, never a zero. T71-8a: when Match's own input is missing
    (`prerequisite`, step_prerequisites: no data-file profiles), the press offered is the one that runs the missing step
    first, named for both steps, with what it reads (`reads`), never a Match the server would refuse."""
    run = (class_match or {}).get("run") if isinstance(class_match, dict) else None
    if not run and prerequisite and prerequisite.get("cannot"):
        return {"state": "needs", "words": prerequisite["cannot"]}
    if not run and prerequisite:
        return {"state": "needs", "words": f"needs {prerequisite['words']} (Analysis)", "press": "with-prerequisites",
                "for": "match-classes", "label": prerequisite["words"], "reads": prerequisite.get("reads", "")}
    if not run:
        return {"state": "needs", "words": "needs Match data classes (Analysis)", "press": "match-classes"}
    n = run.get("privacy_relevant")
    if n is None:
        return {"state": "unknown", "words": "the last match did not count personal or sensitive columns"}
    return {"state": "measured", "count": int(n),
            "words": (f"{int(n):,} column{'' if n == 1 else 's'} matched a personal or sensitive data class"
                      f" · match of {str(run.get('ran_at') or '')[:10]}") if n else
            f"no column matched a personal or sensitive data class · match of {str(run.get('ran_at') or '')[:10]}"}


def egeria_reports_read_back(registry, slug: str) -> set[str]:
    """The GUIDs of Egeria's own survey reports RE has read back for this file system, each once. Two stores hold them:
    an Egeria-led Folder Survey's run, completed with its report read in (`native_survey_run`, what the folder-survey
    card and the stage header read), and a file-system survey row whose source is Egeria. Counting only the second
    said "none read back yet" beside a Folder Survey report read back minutes before (laz run of #1188, 2026-12-07)."""
    from resource_explorer import native_survey_run as nsr

    guids: set[str] = set()
    for run in registry.list_native_survey_runs("filesystem", slug, nsr.FOLDER_SURVEY_QN):
        report = run.get("survey_report_guid") or ""
        if report and nsr.derive_native_state(
                run, stored_annotation_count=registry.count_native_survey_annotations(report)).get("state") == nsr.COMPLETE:
            guids.add(report)
    for row in registry.list_filesystem_surveys(slug):
        if row.get("source") == "egeria":
            guids.add(row.get("egeria_report_guid") or f"row:{row.get('id')}")
    return guids


def known_lines(registry, slug: str) -> list[str]:
    """Discovery's "already known to the catalog" lines, from stored rows only (read only; nothing is asked of Egeria)."""
    out = []
    try:
        fs = registry.get_filesystem(slug)
        if fs is not None:
            out.append("the file system is cataloged in Egeria" if (getattr(fs, "egeria_asset_guid", "") or "").strip()
                       else "the file system is not cataloged in Egeria yet")
    except Exception:  # said on the line, never dropped
        log.warning("%s: could not read whether the file system is cataloged", slug, exc_info=True)
        out.append("whether the file system is cataloged in Egeria could not be read")
    try:
        n = len(egeria_reports_read_back(registry, slug))
        out.append(f"Egeria's own surveys: {n:,} report{'' if n == 1 else 's'} read back"
                   if n else "Egeria's own surveys: none read back yet")
    except Exception:
        log.warning("%s: could not read Egeria's own surveys", slug, exc_info=True)
        out.append("Egeria's own surveys: could not be read")
    return out


def start_lines(file_profiles: dict | None, class_match: dict | None) -> dict:
    """Start's card lines that need Analysis: "files with data read" and "kinds of data found" read "not looked at yet"
    until the Analysis step that answers each has run (never a zero standing in for not looked)."""
    fp_run = (file_profiles or {}).get("run") if isinstance(file_profiles, dict) else None
    counts = (fp_run or {}).get("counts") or {}
    files_read = counts.get("profiled") if fp_run else None
    cm_run = (class_match or {}).get("run") if isinstance(class_match, dict) else None
    kinds = None
    if cm_run:
        names = {m.get("matched_qualified_name") or m.get("matched_display_name")
                 for m in (cm_run.get("matches") or []) if m.get("established")}
        names.discard(None)
        names.discard("")
        kinds = len(names)
    return {"files_with_data_read": {"value": files_read,
                                     "words": f"{int(files_read):,}" if files_read is not None else NOT_LOOKED_AT_YET},
            "kinds_of_data_found": {"value": kinds,
                                    "words": f"{kinds:,}" if kinds is not None else NOT_LOOKED_AT_YET}}


#: What Run does on a step the whole survey would skip because a fresh stored walk is there.
ALONE_WORDS = {"walk": "Run lists the files again", "hashes": "Run hashes the files again"}


def _alone(registry, slug: str, step: Step, files: int | None, reuse_words: str, threshold: float, network) -> dict:
    """{words, cost, ask, ask_why?}: the step's line and cost when it is run on its own, which runs it although the survey
    would use what is there (walk_reuse.runs_anew_alone). It asks first by the same rule as a stage does."""
    est = estimate(registry, slug, step, files)
    ask_network = bool(network and not est["measured"] and short_caps_words(step))
    out = {"words": f"the survey {reuse_words.split(' · ')[0]} · {ALONE_WORDS[step.id]} ({est['words']})", "cost": est["words"],
           "ask": bool((est["measured"] and est["seconds"] > threshold) or ask_network)}
    if ask_network:
        out["ask_why"] = f"reads file contents over {network}; how long that takes here is not measured yet"
    return out


# ── The plan: every stage survey, its steps and their cost, for the card ───────────────────────────────────────────

def plan(registry, slug: str, fork, *, files: int | None = None, class_match: dict | None = None) -> dict:
    """{stages: [{stage, label, steps: [...], estimate, ask, ...}], threshold_minutes}. Registry-only."""
    from resource_explorer.stage_reference import cost_words

    catalog = _catalog()
    lead = _lead(fork)
    threshold = ask_threshold_seconds("filesystem")
    network = on_network_mount(registry, slug)
    from resource_explorer import walk_reuse

    out = []
    memo: dict = {}
    for stage in STAGES:
        steps, total, all_measured = [], 0.0, True
        caps: list[str] = []          # what the steps that open files, with no measured cost, read at most (S8g C1)
        for n, s in enumerate(steps_for(stage, lead), start=1):
            cc = s.cost_class or catalog.get(s.catalog_id, "")
            # T71 S8f: a walk or check the run would not repeat (a fresh stored one is used) costs nothing here, and says so.
            reuse = walk_reuse.plan_words(registry, slug, s.id, s.press, s.content, lead=lead,
                                          memo=memo)
            est = ({"measured": True, "seconds": 0.0, "words": reuse["words"], "reused": True}
                   if reuse and reuse.get("words") else estimate(registry, slug, s, files))
            if reuse and reuse.get("why"):
                est["walks_because"] = reuse["why"]
            if est.get("reused") and s.id in ALONE_WORDS:
                est["alone"] = _alone(registry, slug, s, files, reuse["words"], threshold, network)
            if est["seconds"] is None:
                all_measured = False
            else:
                total += est["seconds"]
            cap = "" if est.get("reused") else short_caps_words(s)
            if cap and not est["measured"]:
                caps.append(cap)
            steps.append({"id": s.id, "n": n, "label": s.label, "kind": s.kind, "press": s.press, "content": s.content,
                          "analysis_id": s.analysis_id, "catalog_id": s.catalog_id, "cost_class": cc,
                          "cost_words": cost_words(cc), "estimate": est})
            if s.kind == "analysis":
                steps[-1].update(_press_state(registry, slug, s.id, files))
        measured_any = any(st["estimate"]["measured"] for st in steps)
        words = (_minutes_words(total) + ("" if all_measured else " for the measured steps; the rest not measured yet")
                 if measured_any else NOT_MEASURED_YET)
        if caps:
            # S8g C1: with no measured history the line still says what the stage reads at most, never only
            # "not measured yet".
            words = f"{'; '.join(caps)} · {words}"
        # Above the threshold it asks once. A stage with a step that opens files over a network mount and has not been
        # measured asks too: its time there is not known, and a read over the network can take far longer than one on a
        # disk. Steps that read only stored rows do not count: they never touch the mount.
        ask_network = bool(network and caps)
        row = {"stage": stage, "label": STAGE_LABEL[stage], "default": stage == "scouting", "steps": steps,
               "estimate": {"seconds": total if measured_any else None, "words": words},
               "ask": bool((measured_any and total > threshold) or ask_network)}
        if ask_network:
            row["ask_why"] = f"reads file contents over {network}; how long that takes here is not measured yet"
        if stage == "discovery":
            row["known"] = known_lines(registry, slug)
            from resource_explorer import discovery_contents

            row["contents"] = discovery_contents.lines(registry, slug)
            # The line's own press, offered only when the server would run it (the same read): never offered, then refused.
            row["contents_press"] = discovery_contents.line_press(registry, slug)
            from resource_explorer import sub_resource_candidates

            # W2b part 6 (F-1): folders suggested as resources of their own live here, each with why and its press.
            row["sub_resources"] = sub_resource_candidates.section(registry, slug)
        if stage == "analysis":
            from resource_explorer import sub_resource_candidates

            # One line to Discovery, the one place they are listed.
            row["sub_resources_hint"] = sub_resource_candidates.pointer(registry, slug)
        if stage == "assessment":
            row["sensitive"] = sensitive_line(class_match, match_prerequisite(registry, slug, files))
        out.append(row)
    return {"lead": lead, "threshold_minutes": round(threshold / 60.0, 2), "stages": out,
            "rule": "The stage is a suggested order, not a gate: any survey can run at any stage."}


#: S8g B1: Match needs profiles, profiles need a walk, and no step can walk this file system here.
CANNOT_WALK_WORDS = "needs every file detailed first, and that cannot be done here"


def own_press(registry, slug: str, analysis_id: str, files: int | None = None) -> dict:
    """What the step list says about running one analysis on its own, for any other list that offers it: {stage, label,
    needs_first?, no_run?}, or {} when no stage survey has it. One rule, so no list offers a run another says is no use."""
    for stage, steps in STEPS.items():
        for s in steps:
            if s.kind == "analysis" and s.analysis_id == analysis_id:
                return {"stage": stage, "label": s.label, **_press_state(registry, slug, s.id, files)}
    return {}


def _press_state(registry, slug: str, step_id: str, files: int | None) -> dict:
    from resource_explorer import walk_mount as mounted

    out: dict = {}
    first = step_first(registry, slug, step_id, files)
    if first:
        out["needs_first"] = first
    if step_id == "permissions" and _checked_the_mount(registry, slug) and mounted.faked(registry, slug):
        out["no_run"] = mounted.SAME_AGAIN
    return out


def _checked_the_mount(registry, slug: str) -> bool:
    """Whether Permissions has run here with a version that read the mount."""
    from resource_explorer import walk_mount

    return walk_mount.read_the_mount(registry.query_step_annotations("filesystem", slug, "fs_permissions")[1], "fs_permissions")


def step_first(registry, slug: str, step: str, files: int | None = None) -> dict | None:
    """What a stage's own step needs run first: {for, label, words, reads}, {cannot} where nothing can run it here, or None
    when it needs nothing now. Duplicate files with no content hashes: its own Run could only say there are none."""
    from resource_explorer import step_prerequisites as sp

    if step not in sp.PREREQUISITES:
        return None
    try:
        need = sp.missing(registry, slug, step)
        if not need:
            return None
        steps = sp.chain_steps(registry, slug, step)
        return {"for": step, "label": steps[0]["label"], "words": sp.words(steps),
                "reads": sp.reads_words(registry, slug, steps, files)}
    except sp.CannotWalkHere as exc:
        return {"cannot": str(exc)}
    except Exception:
        log.warning("%s: could not read what %s needs first", slug, step, exc_info=True)
        return None


def match_prerequisite(registry, slug: str, files: int | None = None) -> dict | None:
    """T71-8a: Match data classes with its missing prerequisites first, when any is missing: {steps, words, reads}, else
    None (Match runs on its own). S8g B1: a missing walk is a prerequisite too; where no step can walk the file system
    here, {cannot: <words>} and no steps, so nothing is offered that would only be refused. A read that fails is None: the press then says the server's refusal, as before."""
    from resource_explorer import step_prerequisites as sp

    try:
        if not sp.missing(registry, slug, "match-classes"):
            return None
        steps = sp.chain_steps(registry, slug, "match-classes")
        return {"steps": steps, "words": sp.words(steps), "reads": sp.reads_words(registry, slug, steps, files)}
    except sp.CannotWalkHere as exc:
        # S8g B1: no step can walk here, so the chain's first step would refuse: no press, the reason instead.
        return {"steps": [], "words": "", "reads": "", "cannot": f"{CANNOT_WALK_WORDS} · {exc}"}
    except Exception:
        log.warning("%s: could not read Match's prerequisites", slug, exc_info=True)
        return None


def stage_of_run(detail: dict) -> str:
    """S8g B2: the stage a file system run belongs to, by T71-3, from its activity row's detail: the stage survey it was a
    step of (`chain`), the stage a chain recorded for its first failed step (`failed_stage`), else the stage that holds
    its step (by `step_id`, by press and content work, or by derived step). "" when none says: the caller keeps the row's
    own intent. Every press row is written with intent "discovery", so the intent alone sent a failed Profile to
    Discovery."""
    if not isinstance(detail, dict):
        return ""
    chain = detail.get("chain")
    if isinstance(chain, dict) and chain.get("stage") in STAGES:
        return chain["stage"]
    if detail.get("failed_stage") in STAGES:
        return detail["failed_stage"]
    step_id = str(detail.get("step_id") or "")
    press = str(detail.get("press_id") or "")
    content = str(detail.get("content") or "")
    aid = str(detail.get("analysis_id") or "")
    for stage, steps in STEPS.items():
        for s in steps:
            if step_id and s.id == step_id:
                return stage
            if not step_id and press and s.kind == "press" and s.press == press and s.content == content:
                return stage
            if not step_id and not press and aid and s.kind == "analysis" and s.analysis_id == aid:
                return stage
    return ""


def chain_label(stage: str, n: int, m: int) -> str:
    """The words a step's activity entry carries: "(Assessment survey, step 2 of 6)". No " · " inside: the entry's
    summary is split on it."""
    return f"({STAGE_LABEL.get(stage, stage)} survey, step {int(n)} of {int(m)})"


def chain_of(raw) -> dict | None:
    """A validated {stage, n, m} from a request, or None."""
    if not isinstance(raw, dict):
        return None
    stage = str(raw.get("stage") or "")
    try:
        n, m = int(raw.get("n")), int(raw.get("m"))
    except (TypeError, ValueError):
        return None
    if stage not in STAGES or not (1 <= n <= m <= 20):
        return None
    return {"stage": stage, "n": n, "m": m}


# ── Recording what a press cost ───────────────────────────────────────────────────────────────────────────────────

def _bytes_read(result) -> int | None:
    """The bytes the press read, when its answer says (hash bytes, profile bytes); None when it does not: never a zero."""
    if not isinstance(result, dict):
        return None
    for key in ("bytes_read", "re_bytes_read", "bytes_hashed"):
        v = result.get(key)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return int(v)
    for key in ("run", "view", "summary", "hashing"):
        v = _bytes_read(result.get(key))
        if v is not None:
            return v
    return None


def _files(result) -> int | None:
    if not isinstance(result, dict):
        return None
    for key in ("total_files", "files", "columns"):
        v = result.get(key)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return int(v)
    return None


def record_press_cost(registry, slug: str, press: str, seconds: float, result=None, *, content: str = "") -> None:
    """One `step_runs` row per press: wall time, the bytes it read (when its answer says) and the files it covered.
    Best effort: a press that happened is never turned into an error by its cost row."""
    try:
        metrics: dict = {"wall_ms": round(float(seconds) * 1000.0, 1)}
        b, f = _bytes_read(result), _files(result)
        metrics["bytes_read"] = b                      # None = not counted by this press, never 0
        if f is not None:
            metrics["files"] = f
        registry.record_step_run(slug, press_step_key(press, content),
                                 datetime.now(UTC).isoformat(timespec="seconds"),
                                 entity_type="filesystem", source="press", executor="local", metrics=metrics)
    except Exception:
        log.warning("%s: could not record what the '%s' press cost", slug, press, exc_info=True)


# ── The stored price line (the card's read serves it; the walk computes it) ───────────────────────────────────────

def store_price(registry, slug: str, fork=None) -> dict | None:
    """Compute the price lines from the newest walk and keep them, tagged with that walk's row. Called when a walk ends."""
    from resource_explorer import file_reach
    from resource_explorer.surveyors.filesystem import walk_derived

    try:
        if fork is None:
            fork = file_reach.fork_for(registry, registry.get_filesystem(slug))
        egeria_leads = fork.surveyor == file_reach.SURVEYOR_EGERIA
        stored = {"walk_id": registry.latest_filesystem_survey_id(slug), "egeria_leads": egeria_leads,
                  "price": walk_derived.price(registry, slug, egeria_leads=egeria_leads),
                  "measure_price": walk_derived.measure_price(registry, slug),
                  "computed_at": datetime.now(UTC).isoformat(timespec="seconds")}
        registry.set_setting(PRICE_KEY + slug, json.dumps(stored))
        return stored
    except Exception:
        log.warning("%s: could not store the price line", slug, exc_info=True)
        return None


def stored_price(registry, slug: str, fork) -> dict | None:
    """The stored price lines when they belong to the newest walk and the same lead, else None (the caller stores anew)."""
    from resource_explorer import file_reach

    try:
        raw = registry.get_setting(PRICE_KEY + slug)
        if not raw:
            return None
        stored = json.loads(raw)
        if stored.get("walk_id") != registry.latest_filesystem_survey_id(slug):
            return None
        if bool(stored.get("egeria_leads")) != (fork.surveyor == file_reach.SURVEYOR_EGERIA):
            return None
        return stored
    except Exception:
        log.warning("%s: could not read the stored price line", slug, exc_info=True)
        return None
