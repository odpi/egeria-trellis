"""Resource Explorer's own layout check, as it is held in Egeria for a folder Egeria can't survey.

One `DirectoryStructureAnnotation` per layout, in Resource Explorer's own survey report, under a name of its own so
nobody takes it for Egeria's check. A summary (score, counts, problems by kind) names no file. The findings are the same
record with a `violations` list: at most MAX_PATHS, with the true total beside it. A missing `violations` key means "not
listed"; an empty list means "listed, and there are none".

Pure: a stored result in, an annotation out. Nothing here reads Egeria or the registry.
"""
from __future__ import annotations

from resource_explorer.surveyors.filesystem.walk_extensions import looks_secret
from resource_explorer.surveyors.survey_report import DirectoryStructureAnnotation

#: Never "Directory Layout Conformance": that is Egeria's own check.
ANNOTATION_TYPE_NAME = "Resource Explorer Layout Check"
STEP = "fs_layout_conformance"
SURVEYED_BY = "Resource Explorer"
MAX_PATHS = 100
#: How many rules that could not be checked the summary names; the rest are counted.
RULES_NAMED = 5

SUMMARY, PATHS = "summary", "paths"

WITHHELD_PATH = "(a path with a secret-looking name)"
PRIVATE_LAYOUT = "a private layout"
TOO_MANY_WORDS = "too many findings to list paths"
CANNOT_SURVEY_WORDS = "Egeria can't survey this folder"
#: Always sent: Egeria merges an update over the last one, so a scope left out would keep the one before.
#: The Portal reads these three sentences word for word (it says "Conforms" only for WHOLE_FOLDER): do not reword them.
WHOLE_FOLDER, WALKED_PART, SCOPE_NOT_RECORDED = ("the whole folder", "the walked part only: the walk was capped",
                                                 "not recorded whether the whole folder was walked")

#: The check's (kind, status) in Egeria's violation words where the meaning is the same. The check does not record
#: whether an unexpected item is a file or a folder, so it keeps a word of its own.
_KIND_WORDS = {("naming", "misnamed"): "MISNAMED", ("structure", "missing"): "MISSING_REQUIRED",
               ("structure", "unexpected"): "UNEXPECTED"}


def kind_word(kind: str, status: str) -> str:
    return _KIND_WORDS.get((kind, status)) or f"{kind}_{status}".upper()


def by_kind(by_kind_status: dict | None) -> dict[str, int]:
    out: dict[str, int] = {}
    for kind, statuses in sorted((by_kind_status or {}).items()):
        for status, n in sorted((statuses or {}).items()):
            word = kind_word(kind, status)
            out[word] = out.get(word, 0) + int(n)
    return out


def not_checked_words(block: dict, *, private: bool = False) -> str:
    """The rules no folder could be checked against, as one sentence for beside the score: '' when there are none. A
    private layout's rule ids are its own, so only their number is said."""
    ids = [str(r.get("rule_id") or "") for r in block.get("uncheckable_rules") or []]
    if not ids:
        return ""
    lead = f"{len(ids):,} rule{'' if len(ids) == 1 else 's'} couldn't be checked"
    if private:
        return lead
    more = f" and {len(ids) - RULES_NAMED:,} more" if len(ids) > RULES_NAMED else ""
    return f"{lead}: {', '.join(ids[:RULES_NAMED])}{more}"


def percent(score: float, findings_total: int) -> int:
    """The score as the check card shows it: rounded down, and 100 only with no finding."""
    return min(int(score * 100), 99) if findings_total else 100


def violation(finding: dict, *, private: bool = False) -> dict:
    """One problem. A name that looks secret in ANY part of the path withholds the whole path. A missing item is said as
    Egeria says it: the folder it is missing from, and the name expected there."""
    path = str(finding.get("path") or "")
    word = kind_word(str(finding.get("kind") or ""), str(finding.get("status") or ""))
    out = {"violationType": word}
    if any(looks_secret(part) for part in path.split("/")):
        out["offendingPath"] = WITHHELD_PATH
    elif word == "MISSING_REQUIRED":
        folder, _, name = path.rpartition("/")
        out["offendingPath"] = folder
        if not private:                            # the name expected is the layout's own
            out["expectedPattern"] = name
    else:
        out["offendingPath"] = path
    if finding.get("rule_id") and not private:
        out["ruleId"] = str(finding["rule_id"])
    return out


def annotation(block: dict, *, detail: str, findings: list[dict] | None, too_many: bool, cannot_survey: str, as_of: str,
               root_path: str, layout_qualified_name: str = "", private_id: str = "", scope: str = SCOPE_NOT_RECORDED) -> DirectoryStructureAnnotation:
    """The record of one checked layout. `block`: its part of the check's stored result. `detail`: SUMMARY or PATHS.
    `findings`: every kept problem (needed for PATHS unless `too_many`). `cannot_survey`: the reach state that says why
    Egeria can't survey the folder (a code, never a sentence: a sentence can name a path). `private_id`: for a layout whose name must not leave, the random
    id Resource Explorer keeps for it: its only identity in Egeria.

    One layout has one result per folder in Egeria, updated by each publish, so no time is in `json_properties`: Egeria
    compares them to say whether a result changed."""
    private = bool(private_id)
    if block.get("score") is None:
        raise ValueError("this layout has no score")
    if detail == PATHS and findings is None and not too_many:
        raise ValueError("the findings were not kept")
    total = int(block.get("findings_total") or 0)
    counts = by_kind(block.get("by_kind_status"))
    name = PRIVATE_LAYOUT if private else f"{block['profile_id']} {block.get('version', '')}".strip()
    props: dict = {
        "surveyedBy": SURVEYED_BY, "cannotSurveyReason": cannot_survey, "cannotSurveyWords": CANNOT_SURVEY_WORDS,
        "detail": SUMMARY, "checkedCount": int(block.get("checked") or 0), "conformingCount": int(block.get("conformant") or 0),
        "violationCount": total, "violationsByKind": counts}
    if isinstance(block.get("not_checked_files"), int):
        props["uncheckedCount"] = block["not_checked_files"]
    if private:
        props["layoutPrivate"] = True
    else:
        props.update({"layoutId": block["profile_id"], "layoutVersion": str(block.get("version") or "")})
        if layout_qualified_name:
            props["layoutQualifiedName"] = layout_qualified_name
    if detail == PATHS and too_many:
        props["violationsNotListed"] = TOO_MANY_WORDS
    elif detail == PATHS:
        props["detail"] = PATHS
        props["violations"] = [violation(f, private=private) for f in findings[:MAX_PATHS]]
    score = percent(float(block["score"]), total)
    unchecked = not_checked_words(block, private=private)
    kinds = ", ".join(f"{n:,} {w.replace('_', ' ').lower()}" for w, n in counts.items())
    key = private_id or block["profile_id"]             # without the version: a new version updates the same result
    return DirectoryStructureAnnotation(
        summary=(f"{SURVEYED_BY}'s layout check · {name}: score {score} · {props['checkedCount']:,} checked, "
                 f"{total:,} problem{'' if total == 1 else 's'}{f' ({kinds})' if kinds else ''}"
                 f"{f' · {unchecked}' if unchecked else ''}"
                 f"{f' · {scope}' if scope == WALKED_PART else ''} · {CANNOT_SURVEY_WORDS}"),
        analysis_step=STEP, annotation_type_name=ANNOTATION_TYPE_NAME, conformance_score=score,
        explanation="Checked by Resource Explorer from file names and sizes. This is not Egeria's own layout check.",
        json_properties=props, check_name=f"layout_check:{key}", measured_path=root_path, measurement_time=as_of,
        measurement_scope=scope)
