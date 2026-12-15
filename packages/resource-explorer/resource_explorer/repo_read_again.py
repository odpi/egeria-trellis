"""Survey again for a repository whose code changed: read the code again, not only its GitHub figures.

A repository's quick overview (the Scouting scan) asks GitHub's API and downloads no code, so it does not renew the
commit a Check for changes compares with (`repo_branch_runs`). When a check found that the code changed, the card's
"Survey again" runs this instead: the survey steps that have read this repository's code before, in one run, so the code
is downloaded once and the findings taken from the old commit are taken again from the new one. A repository with no
recorded step that read code gets the file inventory, the step every other one builds on.

What it reads and how long the same steps last took (`plan`, from `step_runs`) is said before it starts. It runs as the
queue's existing `stage_batch` kind; nothing is published.
"""
from __future__ import annotations

import json

RUN = "repo_read_code_again"
STAGE_WORD = "code-reading"
DEFAULT_STEP = "repo_file_inventory"


def plan(registry, slug: str) -> dict:
    """`{steps, seconds, timed, words}`: the steps to run in the survey's own order, the seconds they last took (None
    when none was timed), how many of them were timed, and the line said before the run starts."""
    from resource_explorer.surveyors.repo_survey_definition_adapter import STEP_REGISTRY

    with registry._conn() as conn:
        rows = conn.execute(
            "SELECT step_key, metrics FROM step_runs WHERE slug = ? AND entity_type = 'repo' "
            "AND survey_commit_sha IS NOT NULL AND survey_commit_sha <> '' ORDER BY surveyed_at DESC, id DESC",
            (slug,)).fetchall()
    last: dict[str, float | None] = {}
    for r in rows:
        key = r["step_key"]
        if key not in last and key in STEP_REGISTRY and STEP_REGISTRY[key].requires_resources:
            last[key] = _seconds(r["metrics"])
    if not last:
        last[DEFAULT_STEP] = None
    steps = [k for k in STEP_REGISTRY if k in last]
    timed = [last[k] for k in steps if last[k] is not None]
    seconds = sum(timed) if timed else None
    return {"steps": steps, "seconds": seconds, "timed": len(timed), "words": _words(len(steps), seconds, len(timed))}


def _seconds(metrics) -> float | None:
    """A step's own time plus the download it was charged with, or None when it was not timed."""
    try:
        m = json.loads(metrics) if isinstance(metrics, str) else (metrics or {})
    except ValueError:
        return None
    wall = m.get("wall_ms")
    if not isinstance(wall, (int, float)):
        return None
    got = m.get("acquisition_ms")
    return (wall + (got if isinstance(got, (int, float)) else 0)) / 1000.0


def _words(n: int, seconds: float | None, timed: int) -> str:
    from resource_explorer.quality_batch import _duration_words

    what = ("Downloads the code again and reruns the survey step that reads it." if n == 1
            else f"Downloads the code again and reruns the {n} survey steps that read it.")
    if seconds is None:
        return f"{what} How long it takes has not been measured yet."
    part = "" if timed == n else f" ({timed} of {n} steps timed)"
    return f"{what} Last time: about {_duration_words(seconds)}{part}."


def start(registry, project, *, requested_by: str = "") -> dict:
    """Queue it: `{activity_id, run_id, words}`."""
    from resource_explorer.activity_logger import log_survey

    p = plan(registry, project.slug)
    activity_id = log_survey(
        registry, entity_type="repo", entity_slug=project.slug, entity_name=project.display_name,
        entity_location=project.github_url, intent="scouting", status="running",
        summary=f"Reading the code of {project.display_name} again…")
    run_id = registry.enqueue_run("stage_batch", {"slug": project.slug, "stage": STAGE_WORD, "step_keys": p["steps"]},
                                  result_ref=activity_id, requested_by=requested_by)
    return {"activity_id": activity_id, "run_id": run_id, "words": p["words"]}
