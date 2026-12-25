"""One read of a file system's folder survey, whoever led it (Files step 2).

The survey card and Understanding read ONE shape for both leads. This module picks the newest folder survey RE holds for
a file system and returns it as `read_folder_survey` does:

* **Egeria led:** the stored annotations of the newest COMPLETED native run of `FileSurvey::survey-folder` (the rows the
  native-survey port read back from Egeria's SurveyReport). "Complete" is `native_survey_run.derive_native_state`'s word,
  which needs the action's status, a stored report GUID and the stored annotation count to match.
* **Resource Explorer led:** the newest stored walk that carries `surveyed_by` (the walk's own `survey_data`), read through
  the SAME annotation specs it publishes (`folder_survey_annotations.folder_specs`), so what the screen shows is what
  Egeria is sent.

Words come from stored rows (the probe row, the run row, the walk's own limits), never from the branch a press took. A
file system with no survey is `state: "none"`: "no folder survey yet", not zeros.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from resource_explorer import file_reach
from resource_explorer.surveyors.filesystem.folder_survey_annotations import folder_specs, read_folder_survey

log = logging.getLogger(__name__)


def _reset_at(registry, slug: str) -> str:
    """The latest Egeria reset for this file system (its marker or the recorded reset), '' when none. A registry
    without the reader (a test double) claims none; a read that fails raises (it must not bring "published" back)."""
    fn = getattr(registry, "get_egeria_reset_at", None)
    return (fn(slug) if fn else "") or ""


def _pre_reset(publish: dict | None, reset_at: str, at: str) -> dict | None:
    """A publish proof read back before the latest Egeria reset is history (architect ruling (b), 2026-10-23; fix
    round 1): `published` False, `pre_reset` {at, words} with "published before the <date> reset · not in Egeria
    now". `at` is the proof's own time (its `at`, else the row's surveyed_at). Any other publish is unchanged."""
    from resource_explorer.catalogue_commit import pre_reset_claim

    if not publish or not publish.get("published"):
        return publish
    claim = pre_reset_claim(reset_at, at)
    return publish if claim is None else {**publish, "published": False, "pre_reset": claim}


def _when(text: str) -> datetime | None:
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _egeria_candidate(registry, slug: str) -> dict | None:
    """The newest completed Egeria Folder Survey run with its stored annotations, plus the state of the newest run."""
    from resource_explorer import native_survey_run as nsr

    runs = registry.list_native_survey_runs("filesystem", slug, nsr.FOLDER_SURVEY_QN)
    newest_state = ""
    # When the newest run was submitted: the card says "Surveying… (Egeria, since HH:MM)" from it while the run is in flight.
    newest_since = (runs[0].get("surveyed_at") or "") if runs else ""
    for i, run in enumerate(runs):
        report = run.get("survey_report_guid") or ""
        stored = registry.count_native_survey_annotations(report) if report else None
        state = nsr.derive_native_state(run, stored_annotation_count=stored).get("state", "")
        if i == 0:
            newest_state = state
        if state == nsr.COMPLETE and report:
            at = run.get("survey_report_at") or run.get("surveyed_at") or ""
            # Egeria's own report, read back before the latest reset: history, never "published" (fix round 1).
            from resource_explorer.catalogue_commit import pre_reset_claim

            pre = pre_reset_claim(_reset_at(registry, slug), at)
            return {"surveyor": file_reach.SURVEYOR_EGERIA, "at": at,
                    "report_guid": report, "annotations": registry.query_native_survey_annotations(report),
                    "run_state": newest_state, "run_since": newest_since, "limits": None, "published": pre is None,
                    "publish": None, "pre_reset": pre,
                    "report_sentence": _with_reach_headline(registry, slug, file_reach.EGERIA_REPORT_SENTENCE),
                    # Said on every Egeria-led report (design 2026-10-21 section 2, and the analysis level sent).
                    "detail_lines": [file_reach.analysis_level_line(), file_reach.EGERIA_CSV_LINE]}
    return {"none": True, "run_state": newest_state, "run_since": newest_since} if runs else None


def _with_reach_headline(registry, slug: str, sentence: str, *, stored: dict | None = None) -> str:
    """The report sentence with the reach record's headline (reach_provenance; design §1: a survey of a copy or a mount
    says so). The headline stored with the walk wins; else today's record. Unchanged when nothing is recorded."""
    from resource_explorer import reach_provenance

    if stored and "reach_headline" in stored:
        h = stored.get("reach_headline") or ""
        return f"{sentence} · {h}" if h else sentence
    get = getattr(registry, "get_filesystem", None)
    fs = get(slug) if get else None
    return reach_provenance.with_headline(sentence, fs) if fs is not None else sentence


def _latest_published(rows: list[dict], surveyed_at, *, source: str = "") -> dict | None:
    """The newest stored publish row of one walk: a resumable publish stores another row for the same run each time it
    adds something, and the card says what the LAST one left (the proof's own time), not the first."""
    mine = [r for r in rows if r.get("egeria_report_guid") and r.get("surveyed_at") == surveyed_at
            and (not source or r.get("source") == source)]
    return max(mine, key=lambda r: str((((r.get("survey_data") or {}).get("published_to_egeria")) or {}).get("at") or ""),
               default=None)


def _measures_pending(registry, slug: str, report_guid: str) -> int:
    """How many chosen measures the walk's published report does not hold yet (C3: the Survey card's Publish returns when
    this is above zero). A table that cannot be read says nothing is pending here and logs why: the press itself says so."""
    from resource_explorer import publish_table

    try:
        return len(publish_table.pending_for_report(registry, slug, report_guid))
    except RecursionError:   # a defect in the code, never "nothing is pending"
        raise
    except Exception:  # noqa: BLE001
        log.warning("%s: could not tell which chosen measures are not on the report yet", slug, exc_info=True)
        return 0


def published_walk(registry, slug: str, *, beside_egeria: bool) -> dict | None:
    """The walk a Publish sends, as {report_guid, at, published, measures_pending}: the newest walk beside Egeria's survey
    where that leads, else Resource Explorer's own. `at` is when its report was read back. None with no such walk."""
    if beside_egeria:
        view, source = extensions_view(registry, slug), "egeria-published"
    else:
        view, source = _re_candidate(registry, slug), ""
    if not view:
        return None
    guid = view.get("report_guid") or ""
    row = next((r for r in registry.list_filesystem_surveys(slug) if guid and r.get("egeria_report_guid") == guid
                and (not source or r.get("source") == source)), None)
    proof = ((row or {}).get("survey_data") or {}).get("published_to_egeria") or {}
    return {"report_guid": guid, "at": proof.get("at") or (row or {}).get("surveyed_at") or "",
            "published": bool(view.get("published")), "measures_pending": view.get("measures_pending") or 0}


def _re_candidate(registry, slug: str) -> dict | None:
    """The newest stored Resource Explorer walk (one that records who led it)."""
    rows = registry.list_filesystem_surveys(slug)
    walks = [r for r in rows if (r.get("survey_data") or {}).get("surveyed_by")]
    if not walks:
        return None
    newest = max(walks, key=lambda r: _when((r["survey_data"] or {}).get("surveyed_at") or r.get("surveyed_at")) or
                 datetime.min.replace(tzinfo=timezone.utc))
    sd = newest["survey_data"]
    at = sd.get("surveyed_at") or newest.get("surveyed_at") or ""
    # The published report is the row stored with the same run time and a report GUID (publish stores its own row, with
    # what landed: `published_to_egeria`, the count Egeria returned and the SurveyReport read-back).
    pub_row = _latest_published(rows, newest.get("surveyed_at"))
    guid = (pub_row or {}).get("egeria_report_guid") or ""
    proof = ((pub_row or {}).get("survey_data") or {}).get("published_to_egeria") or {}
    publish = _publish_words(proof) if guid else None
    publish = _pre_reset(publish, _reset_at(registry, slug) if publish else "",
                         proof.get("at") or (pub_row or {}).get("surveyed_at") or "")
    reach = (sd.get("surveyed_by") or {}).get("reach") or {}
    return {"surveyor": file_reach.SURVEYOR_RE, "at": at, "report_guid": guid, "published": bool(publish and publish["published"]),
            "publish": publish, "measures_pending": _measures_pending(registry, slug, guid) if guid else 0,
            "annotations": folder_specs(sd, include_paths=True), "limits": sd.get("walk_limits"), "run_state": "",
            "reach_at_run": reach,
            "report_sentence": _with_reach_headline(registry, slug,
                                                    reach.get("report_sentence") or "surveyed by Resource Explorer",
                                                    stored=sd.get("surveyed_by") or {}),
            "detail_lines": [], "broken_symlinks": sd.get("broken_symlinks") or [],
            "broken_symlink_count": sd.get("broken_symlink_count")}


def _publish_words(proof: dict) -> dict:
    """What landed in Egeria, from the stored proof of the publish (never from the fact that a publish was pressed):
    "N of M annotations in Egeria" uses the GUIDs Egeria returned, and "published" needs the SurveyReport to have read
    back and at least one annotation to have landed. Anything else reads "not published · <why>"."""
    landed, built = proof.get("annotations_in_egeria"), proof.get("annotation_count")
    if not proof:
        why = "the publish left no proof of what landed"
    elif proof.get("report_read_back") is not True:
        why = proof.get("read_back_why") or "the SurveyReport could not be read back from Egeria"
    elif not landed:
        why = "no annotation landed in Egeria" if landed == 0 else "Egeria did not say how many annotations landed"
    else:
        why = ""
    return {"published": not why, "not_published_why": why, "landed": landed, "built": built,
            "landed_words": (f"{landed} of {built} annotations in Egeria" if landed is not None and built is not None else "")}


NARRATIVES_SHOWN = 50


def _hashing(ext: dict, carriers: list[dict], registry, slug: str) -> dict | None:
    """The hashing summary to show: the newest walk's own when it hashed, else the newest earlier walk's that did and
    whose rows are still kept, with `from_walk` (that walk's time). A lighter walk never hides an earlier hash pass."""
    own = ext.get("hashing")
    if own and own.get("coverage"):
        return own
    kept = registry.newest_filesystem_hash_pass(slug)
    if own and not own.get("off"):
        return _covered(own, registry, slug, kept if kept and kept["is_newest"] else None)
    if kept is None:
        return own
    for r in carriers:
        sd = r["survey_data"]
        found = (sd.get("walk_extensions") or {})
        run = found.get("run_id") or sd.get("surveyed_at") or r.get("surveyed_at") or ""
        h = found.get("hashing")
        if run == kept["run_id"] and h and not h.get("off"):
            return {**_covered(h, registry, slug, kept), "from_walk": run}
    return own


def _covered(hashing: dict, registry, slug: str, run: dict | None) -> dict:
    """A hashing summary with its coverage. A pass stored before the coverage was (2026-12-15) has none, and the page would
    then say "0 files hashed" with no reason and never offer to go beyond the limits: it is counted from the pass's rows."""
    if hashing.get("coverage") or run is None:
        return hashing
    from resource_explorer.surveyors.filesystem import walk_extensions as we

    hashed_files, hashed = registry.filesystem_walk_state_totals(slug, run["run_id"], we.HASHED)
    return {**hashing, "coverage": we.coverage_of_totals(
        files=int(run["files"]), total=int(run["bytes"]), hashed_files=hashed_files, hashed=hashed,
        over_budget=int(run.get("over_budget") or 0),
        unreadable=registry.filesystem_walk_state_totals(slug, run["run_id"], we.UNREADABLE)[0])}


def _newest_extensions(rows: list[dict]) -> tuple[list[dict], dict | None]:
    """(the stored walks that carry extensions, the newest of them), from a file system's survey rows."""
    carriers = [r for r in rows if (r.get("survey_data") or {}).get("walk_extensions") and r.get("source") != "egeria-published"]
    return carriers, max(carriers, key=lambda r: _when(r["survey_data"].get("surveyed_at") or r.get("surveyed_at"))
                         or datetime.min.replace(tzinfo=timezone.utc), default=None)


def walk_folders(registry, slug: str) -> dict:
    """{surveyed_at, folders} of the newest walk's extensions, {} with none. For the readers of the inventory: they may not
    read `extensions_view`, whose `measures_pending` reads every measure, the inventory's own among them."""
    _, newest = _newest_extensions(registry.list_filesystem_surveys(slug))
    if newest is None:
        return {}
    sd = newest["survey_data"]
    return {"surveyed_at": sd.get("surveyed_at") or newest.get("surveyed_at") or "", "folders": sd["walk_extensions"].get("folders") or {}}


def extensions_view(registry, slug: str) -> dict | None:
    """The newest walk's extensions (Files build step 1), whoever led the folder survey, or None when no walk measured them.

    What the screen says about the per-file rows comes from the registry's own count of the stored rows for THAT run (not from
    the fact that a walk ran): "kept" means rows are there. What it says about publishing comes from the stored publish proof
    ("N of M annotations in Egeria" from the GUIDs Egeria returned). Paths and narrative text are in this view because it is
    Resource Explorer's own screen; the publish carries counts only."""
    rows = registry.list_filesystem_surveys(slug)
    carriers, newest = _newest_extensions(rows)
    if newest is None:
        return None
    sd = newest["survey_data"]
    ext = sd["walk_extensions"]
    run_id = ext.get("run_id") or sd.get("surveyed_at") or newest.get("surveyed_at") or ""
    walk_runs = registry.list_filesystem_walk_runs(slug)
    stored = next((r for r in walk_runs if r["run_id"] == run_id), None)
    rows_kept = {
        "kept": stored is not None, "files": (stored or {}).get("files", 0), "hashed": (stored or {}).get("hashed", 0) or 0,
        "runs_kept": len(walk_runs),
        "egeria_report_guid": (stored or {}).get("egeria_report_guid", ""),
        "error": (ext.get("rows_kept") or {}).get("error", ""),
    }
    pub_row = _latest_published(rows, newest.get("surveyed_at"), source="egeria-published")
    proof = ((pub_row or {}).get("survey_data") or {}).get("published_to_egeria") or {}
    publish = _publish_words(proof) if pub_row else None
    publish = _pre_reset(publish, _reset_at(registry, slug) if publish else "",
                         proof.get("at") or (pub_row or {}).get("surveyed_at") or "")
    narratives = sd.get("folder_narratives") or []
    from resource_explorer import walk_mount
    from resource_explorer.surveyors.filesystem.walk_extensions import folder_pair

    # D2/D7: owners, groups and modes read on an SMB or NFS mount are the mount's: the card says so instead of the counts.
    reported = ext.get("owners") is not None or ext.get("modes") is not None
    ownership = walk_mount.ownership(walk_mount.of_walk(sd, registry, slug)) if reported else None
    shown = ownership is None or ownership["measured"]
    return {
        "run_id": run_id, "surveyed_at": sd.get("surveyed_at") or newest.get("surveyed_at") or "",
        "led_by": ext.get("led_by", ""), "capped_words": ext.get("capped_words") or (sd.get("walk_limits") or {}).get("capped_words", ""),
        "limits": sd.get("walk_limits"),
        "report_sentence": sd.get("report_sentence") or ((sd.get("surveyed_by") or {}).get("reach") or {}).get("report_sentence")
        or "surveyed by Resource Explorer",
        "folders": ext.get("folders"),
        # S8g A follow-up: the walk's folders as one pair, the same words as Curate's Publish table (directories).
        "folder_pair": folder_pair(ext.get("folders"), sd.get("total_directories"),
                                   capped=bool((sd.get("walk_limits") or {}).get("capped"))),
        "owners": ext.get("owners") if shown else None, "modes": ext.get("modes") if shown else None,
        "ownership": ownership, "hashing": _hashing(ext, carriers, registry, slug),
        "narratives_summary": ext.get("narratives"), "narratives": narratives[:NARRATIVES_SHOWN],
        "narratives_not_shown": max(0, len(narratives) - NARRATIVES_SHOWN),
        "not_walked_by_name": (sd.get("walk_limits") or {}).get("not_walked_by_name") or {},
        "rows": rows_kept,
        "report_guid": (pub_row or {}).get("egeria_report_guid", ""), "published": bool(publish and publish["published"]),
        "publish": publish,
        "measures_pending": _measures_pending(registry, slug, (pub_row or {}).get("egeria_report_guid", "")),
    }


def _egeria_counts_only(file_profiles: dict, egeria: dict | None) -> None:
    """W51: an Egeria-led Folder Survey ran but RE has walked nothing, so there is no file list to profile. "no walk yet ·
    run it first" was false (it ran); the prerequisite is Measure beside, and the card points at it."""
    from resource_explorer.surveyors.filesystem.file_profiles import EGERIA_COUNTS_ONLY_WORDS

    price = (file_profiles or {}).get("price")
    if price and price.get("walk") is False and egeria and not egeria.get("none"):
        price.update(words=EGERIA_COUNTS_ONLY_WORDS, needs="measure_beside")


def _file_profiles(registry, slug: str) -> dict:
    """The file_profiles step's cost line and newest run (Files build step 5); a failed read is said, never an empty run."""
    from resource_explorer.surveyors.filesystem.file_profiles import profiles_view

    try:
        return profiles_view(registry, slug)
    except Exception as exc:  # noqa: BLE001 -- the folder survey card still renders
        log.warning("%s: the file profiles could not be read", slug, exc_info=True)
        return {"error": f"could not read the data-file profiles: {type(exc).__name__}: {exc}"}


def _walk_derived(registry, slug: str, fork) -> tuple[dict, dict]:
    """(price, derived): the price line before the Survey press (F12) and the derived steps' stored results (Files build
    step 6). A failed read of either is said on its own line; the card still renders."""
    from resource_explorer.surveyors.filesystem import walk_derived

    try:
        price = _stored_prices(registry, slug, fork)["price"]
    except Exception as exc:  # noqa: BLE001
        log.warning("%s: the price line could not be read", slug, exc_info=True)
        price = {"priced": False, "words": f"not priced · could not read the last run: {type(exc).__name__}: {exc}"}
    try:
        derived = walk_derived.derived_view(registry, slug)
    except Exception as exc:  # noqa: BLE001
        log.warning("%s: the derived steps could not be read", slug, exc_info=True)
        derived = {"error": f"could not read the derived steps: {type(exc).__name__}: {exc}"}
    return price, derived


def _stored_prices(registry, slug: str, fork) -> dict:
    """The price lines the newest walk computed and stored when it ended (the card's read serves them from that one row,
    never computing them on the read). A walk that stored none (one walked before the lines were stored) has them computed
    once here and stored, so the next read is served from the row."""
    from resource_explorer import filesystem_stage_surveys as stage

    stored = stage.stored_price(registry, slug, fork) or stage.store_price(registry, slug, fork)
    if stored is None:
        raise RuntimeError("the price line could not be computed")
    return stored


def _measure_price(registry, slug: str, fork=None) -> dict:
    """The price line of the "Measure beside" press (D13). A failed read is said on its own line; the card still renders."""
    try:
        if fork is None:
            fork = file_reach.fork_for(registry, registry.get_filesystem(slug))
        return _stored_prices(registry, slug, fork)["measure_price"]
    except Exception as exc:  # noqa: BLE001
        log.warning("%s: the measure-beside price could not be read", slug, exc_info=True)
        return {"priced": False, "words": f"not priced · could not read the last run: {type(exc).__name__}: {exc}"}


def _narrative_docs(registry, slug: str) -> dict:
    """The narrative files read in full (Files build step 7, F11's long form): the price before the press and the newest
    run. A failed read is said on its own line; the card still renders."""
    from resource_explorer.surveyors.filesystem import narrative_docs

    try:
        return narrative_docs.view(registry, slug)
    except Exception as exc:  # noqa: BLE001
        log.warning("%s: the narrative files' run could not be read", slug, exc_info=True)
        return {"error": f"could not read the narrative files' run: {type(exc).__name__}: {exc}"}


def _class_match(registry, slug: str) -> dict:
    """data_class_match over the file profiles (Files build step 8, F7): the price before the press and the newest run.
    A failed read is said on its own line; the card still renders."""
    from resource_explorer.surveyors.filesystem import file_class_match

    try:
        return file_class_match.view(registry, slug)
    except Exception as exc:  # noqa: BLE001
        log.warning("%s: the data-class match could not be read", slug, exc_info=True)
        return {"error": f"could not read the data-class match: {type(exc).__name__}: {exc}"}


def _stage_surveys(registry, slug: str, fork, base: dict) -> dict:
    """The four stage surveys, their steps and what each costs before it starts. A failed read is said; the card renders."""
    from resource_explorer import filesystem_stage_surveys as stage

    price = base.get("price") or {}
    files = price.get("files") if isinstance(price.get("files"), int) else None
    try:
        return stage.plan(registry, slug, fork, files=files, class_match=base.get("class_match"))
    except Exception as exc:  # noqa: BLE001
        log.warning("%s: the stage surveys could not be read", slug, exc_info=True)
        return {"error": f"could not read the stage surveys: {type(exc).__name__}: {exc}"}


def _discovery_contents(registry, slug: str) -> dict:
    from resource_explorer import discovery_contents

    ready = discovery_contents.ready(registry, slug)        # guarded where it is read
    try:
        kept = discovery_contents.view(registry, slug) or {}
    except Exception as exc:  # noqa: BLE001 -- the folder survey card still renders
        log.warning("%s: the kinds of content could not be read", slug, exc_info=True)
        return {"ready": ready, "at": "", "error": f"could not read the kinds of content: {type(exc).__name__}: {exc}"}
    return {"ready": ready, "at": kept.get("at") or "", **({"files": kept["files"]} if "files" in kept else {})}


def _narrative_heads(registry, slug: str) -> dict | None:
    """The newest walk that read narrative heads and what it found, None when none has: a later walk that read none does not
    stand for it. A failed read is said on its own line; the card still renders."""
    from resource_explorer.surveyors.filesystem import narrative_docs

    try:
        found = narrative_docs.newest_narratives(registry, slug)
        if found is None:
            return None
        run, entries = found
        row = (registry.newest_narratives_survey(slug) or {}).get("survey_data") or {}
        stopped = bool(((row.get("walk_extensions") or {}).get("narratives") or {}).get("stopped_at_read_cap"))
        return {"at": run, "stopped": stopped, "files_read": len(narrative_docs._files(entries)),
                "folders": len({str(e.get("folder") or "") for e in entries if e.get("file")}),
                "entries": entries[:NARRATIVES_SHOWN], "not_shown": max(0, len(entries) - NARRATIVES_SHOWN)}
    except Exception as exc:  # noqa: BLE001
        log.warning("%s: the narrative heads could not be read", slug, exc_info=True)
        return {"error": f"could not read the narrative heads: {type(exc).__name__}: {exc}"}


def folder_survey_view(registry, slug: str) -> dict:
    """The newest folder survey, whoever led it, with the probe state and who leads NOW."""
    fs = registry.get_filesystem(slug)
    fork = file_reach.fork_for(registry, fs)
    egeria = _egeria_candidate(registry, slug)
    re_walk = _re_candidate(registry, slug)
    candidates = [c for c in (egeria, re_walk) if c and not c.get("none")]
    base = {"slug": slug, "reach": fork.as_dict(), "leads": fork.surveyor,
            "egeria_run_state": (egeria or {}).get("run_state", ""),
            "egeria_run_since": (egeria or {}).get("run_since", ""),
            "egeria_asset": bool((getattr(fs, "egeria_asset_guid", "") or "").strip()), "extensions": extensions_view(registry, slug),
            "file_profiles": _file_profiles(registry, slug), "narrative_docs": _narrative_docs(registry, slug),
            "class_match": _class_match(registry, slug),
            # T71-8d: whether "Kinds of content and layouts" can run: the server's own read, so the card's press matches it.
            "discovery_contents": _discovery_contents(registry, slug), "narrative_heads": _narrative_heads(registry, slug)}
    base["price"], base["derived"] = _walk_derived(registry, slug, fork)
    base["measure_price"] = _measure_price(registry, slug, fork)
    base["stage_surveys"] = _stage_surveys(registry, slug, fork, base)
    from resource_explorer.filesystem_stage_surveys import start_lines

    base["start_lines"] = start_lines(base.get("file_profiles"), base.get("class_match"))
    from resource_explorer import reach_provenance

    if fs is not None and (fidelity := reach_provenance.fidelity_table(fs)):
        # "as seen through <kind>" per signal, only when the recorded reach labels one (else the view is unchanged).
        base["fidelity"] = fidelity
    from resource_explorer.stored_key import uses_stored_key

    if fs is not None and uses_stored_key(fs):
        base["uses_stored_key"] = True      # the card asks whether the key may be typed in again (only when set: else unchanged)
    if getattr(fs, "lab_no_egeria", False) is True:
        base["lab_no_egeria"] = True        # the card draws its Egeria presses off (only when set: else unchanged)
    _egeria_counts_only(base["file_profiles"], egeria)
    if not candidates:
        return {**base, "state": "none", "surveyor": "", "surveyed_at": "", "report_guid": "", "published": False,
                "publish": None, "pre_reset": None, "report_sentence": "", "results": None, "limits": None, "detail_lines": []}
    best = max(candidates, key=lambda c: _when(c["at"]) or datetime.min.replace(tzinfo=timezone.utc))
    return {**base, "state": "measured", "surveyor": best["surveyor"], "surveyed_at": best["at"],
            "report_guid": best["report_guid"], "published": best["published"],
            "publish": best.get("publish"), "pre_reset": best.get("pre_reset"),
            "measures_pending": best.get("measures_pending", 0),
            "report_sentence": best["report_sentence"],
            "detail_lines": best.get("detail_lines", []), "results": read_folder_survey(best["annotations"]),
            "limits": best["limits"], "broken_symlinks": best.get("broken_symlinks", []),
            "broken_symlink_count": best.get("broken_symlink_count")}


def newest_egeria_report(registry, slug: str) -> dict | None:
    """The newest completed Egeria Folder Survey whose report RE has read back: {at, report_guid, published}, or None.

    The stage header's "surveyed" date and "published" word come from this when it is newer than the file system's own
    `last_surveyed_at` (which only an RE-led walk moves). Read-only and light: no annotations are loaded. `published` is
    False for a report read back before the latest Egeria reset (history, as in the card)."""
    from resource_explorer import native_survey_run as nsr
    from resource_explorer.catalogue_commit import pre_reset_claim

    for run in registry.list_native_survey_runs("filesystem", slug, nsr.FOLDER_SURVEY_QN):
        report = run.get("survey_report_guid") or ""
        if not report:
            continue
        stored = registry.count_native_survey_annotations(report)
        if nsr.derive_native_state(run, stored_annotation_count=stored).get("state") != nsr.COMPLETE:
            continue
        at = run.get("survey_report_at") or run.get("surveyed_at") or ""
        return {"at": at, "report_guid": report, "published": pre_reset_claim(_reset_at(registry, slug), at) is None}
    return None
