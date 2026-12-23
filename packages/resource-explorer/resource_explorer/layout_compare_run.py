"""The "Compare with Egeria" press of a file system's layout (RE layout L5): gather `layout_compare.compare`'s inputs
from what Resource Explorer already holds, run it, and keep the result (`registry.record_layout_comparison`).

Every input comes from Resource Explorer's own registry, the profile files and RE's walk of the folder. Nothing here
calls Egeria, so the press needs no held Egeria session (`filesystem_press.NEEDS_SESSION` leaves it out):
  * published: RE's own record of the profile's layout publish (`layout_publish.last_records`), never Egeria's rules;
  * the bound layout's qualified name, the profile's translation today and what Egeria cannot check:
    `layout_publish.prepare` (the profile files);
  * reach: `file_reach.fork_for` (the newest stored probe row: registry-only);
  * Egeria's side: the newest completed folder survey report RE has read back (`folder_survey_view.newest_egeria_report`)
    and that ONE report's stored annotations (`registry.query_native_survey_annotations`), through
    `layout_compare.read_egeria`, so the fingerprint and the findings come from the same run;
  * RE's own kept findings: the newest kept layout check run for the profile (`registry.layout_findings_runs`, L3), for
    the older layout model only;
  * RE's full check of the profile, over the same walk (`layout_full_check`);
  * the misnamed hints: pyegeria `misnamed_hints` with the profile's own path and name grammars.

The stored row is a past result: the card says it is as of `compared_at`, never the folder's state now.
"""
from __future__ import annotations

from datetime import UTC, datetime

from resource_explorer import layout_compare as lc


class NotChosen(ValueError):
    """The profile is not a chosen layout profile of the file system."""


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _profile_entry(profile_id: str):
    from resource_explorer import layout_publish as lp

    return next((e for e in lp._entries() if e.ok and e.profile is not None and e.profile_id == profile_id), None)


def hints_for_profile(profile_id: str):
    """`hints_for(findings)` for `compare`: pyegeria's misnamed hints with the profile's path and name grammars and
    its allowed files. A profile that does not load gives no hints (a hint never changes a finding)."""
    from pyegeria.layout.egeria_check import misnamed_hints

    entry = _profile_entry(profile_id)
    if entry is None:
        return lambda findings: {}
    prof = entry.profile
    files = [f for a in (getattr(prof, "allowed_only", None) or ()) for f in (getattr(a, "files", None) or ())]
    path_grammar = tuple(getattr(prof, "path_grammar", None) or ())
    name_grammar = tuple(getattr(prof, "name_grammar", None) or ())
    return lambda findings: misnamed_hints(findings, path_grammar, name_grammar, files)


def full_check_for_profile(profile_id: str):
    """`full_check(entries)` for `compare`: the profile's own check, every rule, of the walk just made."""
    from resource_explorer import layout_full_check

    def check(entries):
        entry = _profile_entry(profile_id)
        if entry is None:
            raise layout_full_check.NotRun("the profile does not load")
        return layout_full_check.run(entry.profile, entries)
    return check


def patterns_of_profile(profile_id: str) -> dict:
    """The profile's path patterns (its bases' included) by id; {} when it does not load."""
    entry = _profile_entry(profile_id)
    return {p.id: p for p in (getattr(entry.profile, "path_grammar", None) or ())} if entry is not None else {}


def kept_findings(registry, slug: str, profile_id: str) -> tuple[list[dict], dict]:
    """RE's own findings for the profile from the newest kept layout check run (L3), with which run and whether it
    checked this profile (`layout_compare.re_check_of`)."""
    return lc.re_check_of(registry.layout_findings_runs(slug), profile_id)


def gather_and_compare(registry, slug: str, profile_id: str, *, walker=lc.walk, progress=None, hints_for=None,
                       prepared=None) -> dict:
    """The comparison of one chosen profile of one file system, kept; returns the stored row (with `counts` and
    `result`). Raises NotChosen for a profile that is not chosen, LookupError for an unknown file system."""
    from resource_explorer import file_reach
    from resource_explorer import layout_profile_choice as lpc
    from resource_explorer import layout_publish as lp
    from resource_explorer.folder_survey_view import newest_egeria_report

    say = progress or (lambda words: None)
    fs = registry.get_filesystem(slug)
    if fs is None:
        raise LookupError(f"FileSystem '{slug}' not found.")
    if profile_id not in lpc.chosen(registry, slug):
        raise NotChosen(f"{profile_id} is not a chosen layout profile of {slug}")
    prep = prepared if prepared is not None else lp.prepare(profile_id)
    layout_qn = prep.layout_qn if prep.version else ""
    record = lp.last_records(registry, slug).get(profile_id) or {}
    published = record.get("choice") == lp.RECORD_PUBLISHED
    reach = file_reach.fork_for(registry, fs).state
    newest = newest_egeria_report(registry, slug)
    report_guid = (newest or {}).get("report_guid") or ""
    report_at = (newest or {}).get("at") or ""

    row = {"profile_version": prep.version, "layout_qualified_name": layout_qn, "report_guid": report_guid,
           "report_time": report_at, "egeria_fingerprint": "", "re_fingerprint": ""}
    egeria = None
    result = None
    if newest and published:
        say("reading Egeria's survey report")
        try:
            egeria = lc.read_egeria(registry.query_native_survey_annotations(report_guid), report_guid=report_guid,
                                    report_at=report_at, layout_qualified_name=layout_qn)
        except lc.TwoLayoutChecks as exc:
            result = lc.two_layout_checks(exc)
        if egeria is not None:
            row["egeria_fingerprint"] = egeria.fingerprint

    walked: dict = {}

    def walk_and_keep(root: str):
        say("reading the folder's names")
        here = walker(root)
        walked["fingerprint"] = here.fingerprint
        return here

    if result is None:
        kept, re_check = kept_findings(registry, slug, profile_id)
        result = lc.compare(
            published=published, reach=reach, egeria=egeria, has_survey=newest is not None,
            root=getattr(fs, "local_mount_point", "") or "", layout_qualified_name=layout_qn,
            template_now=prep.template, re_kept_findings=kept, re_check=re_check,
            not_carried=prep.not_carried, hints_for=hints_for or hints_for_profile(profile_id), walker=walk_and_keep,
            full_check=full_check_for_profile(profile_id), specification_not_carried=prep.specification_not_carried(),
            patterns=patterns_of_profile(profile_id), profile_id=profile_id, required_folders=prep.required_folders())
    row["re_fingerprint"] = walked.get("fingerprint", "")
    row.update(state=result["state"], compared_at=_now_iso(), counts=result.get("counts") or {}, result=result)
    registry.record_layout_comparison(slug, profile_id, {**row, "counts_json": row["counts"],
                                                         "result_json": row["result"]})
    return {"slug": slug, "profile_id": profile_id, **row}


def outcome_words(r: dict) -> tuple[str, str]:
    """The activity row's words for a comparison: its counts when it ran, else the state's own words."""
    result = r.get("result") or {}
    if result.get("compared"):
        c = result.get("counts") or {}
        gap = (f"{c['known_gap']} known gap" if c.get("known_gap") is not None
               else (result.get("re_check") or {}).get("words") or lc.RE_NOT_RUN_WORDS)
        only = f" · {c['egeria_only']} only Egeria reports" if c.get("egeria_only") else ""
        if c.get("not_listed"):
            only += f" · {c['not_listed']} not in the part of the list Egeria kept"
        unchecked = " · full check not run" if "egeria_only" in c and c["egeria_only"] is None else ""
        return "ok", (f"{r.get('profile_id')}: {c.get('agree', 0)} agree · {gap} · "
                      f"{c.get('disagreement', 0)} disagreement{only}{unchecked}")
    return "ok", f"{r.get('profile_id')}: {result.get('words') or r.get('state') or 'not compared'}"[:200]
