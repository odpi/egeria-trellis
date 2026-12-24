"""Which of Resource Explorer's own layout results go to Egeria with a file system's next Publish, and why not.

**Decision (project owner, 2026-12-23):** for a folder Egeria can't survey, the curator chooses: Keep in RE, a summary
(the default, no file names) or the findings with their paths. `layout_result_record` is what is written.

A result goes only when its check is of the walk being published. Nothing here writes; the reach is read as stored.
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field

from resource_explorer import file_reach
from resource_explorer import layout_result_record as record

ANALYSIS = record.STEP
#: The row's choices as they are stored. "publish" is what every other row's Publish is, so an earlier choice stands.
SUMMARY_CHOICE, PATHS_CHOICE, KEEP_CHOICE = "publish", "paths", "keep"
CHOICES = (
    {"value": SUMMARY_CHOICE, "label": "Summary", "help": "The layout, its score and the problems by kind. No file names"},
    {"value": PATHS_CHOICE, "label": "Findings with paths",
     "help": "File paths will be visible to anyone in Egeria who can see this result. Publishing a summary later takes them out of the "
             "current result, but not out of Egeria's history, where the same people can still read them."},
    {"value": KEEP_CHOICE, "label": "Keep in RE", "help": "Nothing about this check goes to Egeria"},
)

#: Reaches that say Egeria can't survey the folder and Resource Explorer does.
SENDS_FOR = frozenset({file_reach.RE_ONLY, file_reach.EGERIA_CANNOT, file_reach.REMOTE})

STORAGE_UNREACHABLE_WORDS = "Resource Explorer can't reach this storage now · check again who can read it"
EGERIA_SURVEYS_WORDS = "Egeria surveys this folder, so the layout result there is Egeria's own"
EGERIA_EXPECTED_WORDS = "Egeria is expected to survey this folder · run its folder survey for the layout result"
CONNECTION_BROKEN_WORDS = "Egeria's connection to this folder is broken · fix it, then run its folder survey"
NOT_KNOWN_WORDS = "Not known whether Egeria can survey this folder"
SET_MAPPING_WORDS = f"{NOT_KNOWN_WORDS} · set the folder mapping (mount_map) and check again"
CHECK_REACH_WORDS = f"{NOT_KNOWN_WORDS} · check again who can read it"
CHECK_AGAIN_WORDS = "Check the layout again"
OTHER_WALK_WORDS = f"the layout check is of another walk · {CHECK_AGAIN_WORDS}"
NO_WALK_WORDS = "there is no walk to publish it with"
NO_SCORE_WORDS = "no chosen layout has a score"
NOT_KEPT_WORDS = f"the findings were not kept · {CHECK_AGAIN_WORDS}"
#: Said once something of this check is in Egeria.
ONE_RESULT_WORDS = ("Each layout has one result in Egeria. Publishing updates it, and earlier reports show the newest. Paths already "
                    "published stay in Egeria's history.")
#: Said in its place once a summary has replaced paths, and was read back.
PATHS_IN_HISTORY_WORDS = ("This result no longer lists file paths. Earlier versions in Egeria's history still do, and anyone who can "
                          "see this result can read them.")
KEEP_AFTER_WORDS = ("What was already published stays. To take the paths out of the current result, choose Summary and publish "
                    "first.")


@dataclass
class Plan:
    #: Why nothing can go whatever is chosen, or "": then the row offers its choices.
    blocked: str = ""
    #: Why nothing goes for the choice in force, or "".
    why: str = ""
    walk_run: str = ""
    reach: str = ""
    detail: str = record.SUMMARY
    scope: str = record.SCOPE_NOT_RECORDED
    #: (the layout's block of the stored result, its kept findings or None, too many to list)
    sends: list[tuple[dict, list | None, bool]] = field(default_factory=list)
    #: Layouts that stay because their findings were not kept.
    held_back: list[str] = field(default_factory=list)

    def wanted(self) -> list[dict]:
        """What Egeria should hold of each layout that goes: compared with the proofs to say what a Publish would change."""
        return [{"id": b["profile_id"], "version": str(b.get("version") or ""), "detail": record.SUMMARY if too_many else self.detail,
                 "score": record.percent(float(b["score"]), int(b.get("findings_total") or 0))} for b, _f, too_many in self.sends]


def _walk_of(survey_data: dict) -> str:
    return str((survey_data.get("walk_extensions") or {}).get("run_id") or survey_data.get("surveyed_at") or "")


def newest_walk(registry, slug: str) -> tuple[str, str]:
    """(the walk's run, its report's GUID or "") of the newest walk Resource Explorer led: the one a Publish sends."""
    walks = [r for r in registry.list_filesystem_surveys(slug) if (r.get("survey_data") or {}).get("surveyed_by")]
    if not walks:
        return "", ""
    def at(r) -> str:
        return str(r["survey_data"].get("surveyed_at") or r.get("surveyed_at") or "")
    newest = max(map(at, walks))
    same = [r for r in walks if at(r) == newest]
    return _walk_of(same[0]["survey_data"]), next((r["egeria_report_guid"] for r in same if r.get("egeria_report_guid")), "")


def _blocked_by_reach(registry, fs) -> tuple[str, str]:
    """(why no result can go from this folder or "", the reach state)."""
    from resource_explorer.lab_mode import LAB_WORDS, is_lab

    if is_lab(fs, registry):
        return LAB_WORDS, file_reach.LAB
    fork = file_reach.fork_for(registry, fs)
    if fork.state in SENDS_FOR:
        return "", fork.state
    if fork.state == file_reach.REMOTE_UNREACHABLE:
        return STORAGE_UNREACHABLE_WORDS, fork.state
    egeria_leads = {file_reach.EGERIA: EGERIA_SURVEYS_WORDS, file_reach.EXPECTED: EGERIA_EXPECTED_WORDS,
                    file_reach.CONNECTION_BROKEN: CONNECTION_BROKEN_WORDS}
    if fork.state in egeria_leads:
        return egeria_leads[fork.state], fork.state
    if fork.state == file_reach.MOUNTS_UNKNOWN:
        return SET_MAPPING_WORDS, fork.state
    if fork.state in (file_reach.NOT_CHECKED, file_reach.UNDECIDED):
        return CHECK_REACH_WORDS, fork.state
    return file_reach.refusal_words(fork, for_egeria_lead=False) or CHECK_REACH_WORDS, fork.state


def _kept(registry, slug: str, walk: str) -> dict[str, dict]:
    """{profile id: its row} of the newest kept check of this walk."""
    for run in registry.layout_findings_runs(slug):
        rows = {r["profile_id"]: r for r in run["rows"] if (r.get("record") or {}).get("walk_run") == walk}
        if rows:
            return rows
    return {}


def _findings(row: dict | None, block: dict) -> tuple[list | None, bool]:
    """(the findings kept for exactly this result or None, too many to keep)."""
    rec = (row or {}).get("record") or {}
    same = (row and row.get("config_sha256") == (block.get("config_sha256") or "")
            and (rec.get("check") or {}).get("findings_total") == block.get("findings_total"))
    if not same:
        return None, False
    found = rec.get("findings")
    if not isinstance(found, list):
        return None, bool(rec.get("too_many"))
    # The parts it recognised are kept beside the problems (drift compares both): a part is not a problem.
    problems = [f for f in found if f.get("grain") == "conformance"]
    return (problems, False) if len(problems) == int(block.get("findings_total") or 0) else (None, False)


def plan(registry, slug: str, result: dict | None, choice: str, *, walk_run: str = "") -> Plan:
    """What the next Publish sends of this check. `result`: its newest stored result. `walk_run`: the walk being
    published, else the newest one."""
    fs = registry.get_filesystem(slug)
    blocked, reach = _blocked_by_reach(registry, fs)
    walk = walk_run or newest_walk(registry, slug)[0]
    out = Plan(walk_run=walk, reach=reach, detail=record.PATHS if choice == PATHS_CHOICE else record.SUMMARY)
    result = result if isinstance(result, dict) else {}
    if blocked:
        out.blocked = blocked
        return out
    if not walk:
        out.blocked = NO_WALK_WORDS
        return out
    try:
        blocks = json.loads(result.get("Profiles") or "[]")
    except (TypeError, ValueError):
        blocks = []
    scored = [b for b in blocks if isinstance(b, dict) and b.get("state") == "checked" and b.get("score") is not None]
    if not scored:
        out.blocked = NO_SCORE_WORDS
        return out
    if str(result.get("asOf") or "") != walk:
        out.blocked = OTHER_WALK_WORDS
        return out
    out.scope = {"yes": record.WALKED_PART, "no": record.WHOLE_FOLDER}.get(result.get("Walk Capped"), record.SCOPE_NOT_RECORDED)
    if choice == KEEP_CHOICE:
        return out
    kept = _kept(registry, slug, walk) if out.detail == record.PATHS else {}
    for b in scored:
        found, too_many = _findings(kept.get(b["profile_id"]), b) if out.detail == record.PATHS else (None, False)
        if out.detail == record.PATHS and found is None and not too_many:
            out.held_back.append(b["profile_id"])
        else:
            out.sends.append((b, found, too_many))
    if not out.sends:
        out.why = NOT_KEPT_WORDS
    return out


def measure_of(measure: str, profile_id: str) -> str:
    """One layout's own name among the measure proofs."""
    return f"{measure}#{profile_id}"


def _paths_only_in_history(registry, slug: str, loc: str) -> bool:
    """Some layout's current result in Egeria listed paths once, and each such result was read back since as a summary. Only
    the result each layout's newest proof names counts: one removed for good and made again has a new GUID and no such past."""
    from resource_explorer import publish_table as pt

    had_paths, now, current = set(), {}, {}
    for p in registry.list_catalogue_commit_proofs(slug):          # oldest first
        layout = pt.locator(p["schema_name"], p["table_name"])
        if (p.get("node_kind") != pt.node_kind("filesystem") or p.get("proof") != pt.P_MEASURE_READ_BACK
                or not layout.startswith(f"{loc}#")):
            continue
        level = (p.get("detail") or {}).get("detail_level")
        now[p["element_guid"]] = level
        current[layout] = p["element_guid"]
        if level == record.PATHS:
            had_paths.add(p["element_guid"])
    had_paths &= set(current.values())
    return bool(had_paths) and all(now[g] == record.SUMMARY for g in had_paths)


def decorate(registry, slug: str, row: dict, result: dict | None, proofs: dict[str, dict], *, walk_run: str = "") -> None:
    """Make the check's row of the publish table the curator's three-way choice, in place."""
    choice = (row["choice"] or row["default"])["choice"]
    p = plan(registry, slug, result, choice, walk_run=walk_run)
    mine = {pid.rpartition("#")[2]: d for pid, d in proofs.items() if pid.startswith(f"{row['locator']}#")}
    why = p.blocked or p.why
    row.update(publishable=not why, why_not=why, why_not_short=why, sends=p.wanted(),
               goes=not why and choice != KEEP_CHOICE and bool(p.sends))
    if not p.blocked:
        row["choices"] = [dict(c) for c in CHOICES]
        row["choice_note"] = " · ".join(x for x in (
            (PATHS_IN_HISTORY_WORDS if _paths_only_in_history(registry, slug, row["locator"]) else
             KEEP_AFTER_WORDS if choice == KEEP_CHOICE else ONE_RESULT_WORDS) if mine else "",
            f"{len(p.held_back)} of {len(p.held_back) + len(p.sends)} layouts stay: {NOT_KEPT_WORDS}"
            if p.held_back and p.sends else "",
            record.TOO_MANY_WORDS if any(t for _b, _f, t in p.sends) else "") if x)
        row["writes_as"] = {"route": "native", "type": "DirectoryStructureAnnotation", "writable": True, "why": "",
                            "words": "Resource Explorer's own layout result", "shown": "Resource Explorer's own layout result"}


def _names(profile_id: str, version: str) -> tuple[str, bool]:
    """(the layout's qualifiedName in Egeria or "", private). Private: an install's own layout that is kept to zones, or one
    that can no longer be looked up, whose zones are then not known."""
    from resource_explorer import layout_publish as lp

    prep = lp.prepare(profile_id)
    if prep.state == lp.UNLOADABLE or prep.profile_zones:
        return "", True
    if prep.version != version:
        return "", False
    return (prep.specification_qn if prep.specification_publishable else prep.layout_qn if prep.state == lp.PUBLISHABLE else ""), False


PRIVATE_ID_KIND = "layout_private_id"


def _private_id(registry, slug: str, profile_id: str) -> str:
    """The random id that stands for this layout in Egeria, made once per file system and kept in Resource Explorer. Never
    made from the name: a hash of a name can be guessed back."""
    def kept() -> str:
        held = [e for e in registry.list_resource_scope_events("filesystem", slug)
                if e["kind"] == PRIVATE_ID_KIND and e["locator"] == profile_id]
        return min(held, key=lambda e: e["id"])["reason"] if held else ""       # the first one, should two presses race

    found = kept()
    if not found:
        registry.append_resource_scope_events("filesystem", slug, author="resource-explorer", events=[
            {"locator": profile_id, "kind": PRIVATE_ID_KIND, "choice": "kept", "reason": f"private-{uuid.uuid4().hex}",
             "action": "set"}])
        found = kept()
    return found


def annotations(registry, slug: str, row: dict, result: dict | None, *, walk_run: str = "") -> tuple[list[dict], list]:
    """(rows, annotations), index-aligned: one of each per layout that goes."""
    fs = registry.get_filesystem(slug)
    root = (getattr(fs, "canonical_mount_point", "") or fs.local_mount_point or "").rstrip("/")
    p = plan(registry, slug, result, (row["choice"] or row["default"])["choice"], walk_run=walk_run)
    if p.blocked or p.why:
        raise ValueError(p.blocked or p.why)
    rows, anns = [], []
    for block, found, too_many in p.sends:
        qualified_name, private = _names(block["profile_id"], str(block.get("version") or ""))
        a = record.annotation(block, detail=p.detail, findings=found, too_many=too_many, cannot_survey=p.reach,
                              as_of=p.walk_run, root_path=root, layout_qualified_name=qualified_name,
                              private_id=_private_id(registry, slug, block["profile_id"]) if private else "",
                              scope=p.scope)
        measure = measure_of(row["measure"], block["profile_id"])
        rows.append({**row, "measure": measure, "locator": f"{row['analysis_id']}/{measure}", "value": a.conformance_score,
                     "unit": "score", "as_of": p.walk_run, "detail_level": a.json_properties["detail"],
                     "layout_version": str(block.get("version") or "")})
        anns.append(a)
    return rows, anns
