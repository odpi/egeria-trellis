"""Filesystem management endpoints — list, get, register, survey, remove."""
from __future__ import annotations

import asyncio
import logging
from typing import Any
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, model_serializer

from resource_explorer import decision_log
from resource_explorer.web.routes._annotation_items import build_annotation_items
from resource_explorer.mount_source import SourceChanged
from resource_explorer.registry import FileSystemEntity, ProjectRegistry

log = logging.getLogger(__name__)
router = APIRouter()


class FileSystemSummary(BaseModel):
    """Summary information for a filesystem entity."""
    slug: str
    display_name: str
    local_mount_point: str
    canonical_mount_point: str
    description: str
    status: str
    last_surveyed_at: str
    egeria_asset_guid: str
    file_count: int | None          # None: not counted yet (never 0 for a count no survey took)
    data_file_count: int | None
    egeria_url: str = ""
    egeria_server: str = ""
    group_slug: str = ""
    # 'undecided' when nobody has ever decided — see DatabaseSummary's own
    # comment (databases.py) for why this field exists now.
    disposition: str = "undecided"
    # egeria_asset_guid set AND the linkage is not recorded stale — see
    # `egeria_linkage.describe_publish_status`. Boolean only, not the raw
    # GUID, same convention as `ProjectSummary.is_published` (projects.py).
    # Lets /next's shared `lifecycleMark()` render the same "published to
    # Egeria" mark for a filesystem row it already renders for a repo row.
    is_published: bool = False
    # Non-empty only when a GUID IS cached but the linkage is stale — see
    # `DatabaseSummary.egeria_publish_note` (databases.py) for the full
    # rationale; the same gap existed here.
    egeria_publish_note: str = ""
    # Personal view filter, separate axis from disposition — see
    # `ProjectSummary.working_set_hidden` (projects.py) and
    # `registry.py`'s `resource_working_set` table. Needed so /next's
    # select-mode "hide" bulk action and "Show hidden" toggle work for
    # filesystems the same way they do for repos.
    working_set_hidden: bool = False
    # Remote reach (outcome 3). No secret is ever in a summary: only who RE is to the bucket, by name.
    protocol: str = "local"
    location: str = ""
    credential_name: str = ""
    # Reach provenance and the lab flag (BRIEF-RE-REACH-PROVENANCE-2026-11-30). As stored: '' is "not recorded".
    reach_mode: str = ""
    reach_host: str = ""
    mount_kind: str = ""
    copied_at: str = ""
    copy_source: str = ""
    lab_no_egeria: bool = False
    # Detected, not typed (mount_source): "on fileserver · SMB" or "local disk". Left out of the JSON when not recorded,
    # so a row with nothing recorded answers the same bytes as before (the reach-bytes rule).
    mount_source: str = ""

    @model_serializer(mode="wrap")
    def _drop_unrecorded_mount_source(self, handler):
        out = handler(self)
        if isinstance(out, dict) and not out.get("mount_source"):
            out.pop("mount_source", None)
        return out


def _provenance_summary(fs) -> dict:
    """The six reach-provenance keys of a summary, as stored."""
    from resource_explorer import mount_source
    from resource_explorer.reach_provenance import TEXT_FIELDS, _text

    out = {**{k: _text(fs, k) for k in TEXT_FIELDS}, "lab_no_egeria": getattr(fs, "lab_no_egeria", False) is True}
    # Detected, not typed (mount_source): where the path comes from, for the header. Absent until recorded, so a row
    # with nothing recorded answers the same bytes as before.
    if (where := mount_source.describe(fs)):
        out["mount_source"] = where
    return out


class S3Fields(BaseModel):
    """The S3 registration fields (D-S3 §3). The key's secret is accepted only to be held in the secrets store (or, for
    "Check reach", in memory for that one call); it is never stored in the registry, logged or answered."""
    endpoint_url: str = ""
    region: str = ""
    bucket: str = ""
    root_prefix: str = ""
    path_style: bool = False
    tls_verify: bool = True
    credential_kind: str = "none"       # none | secret_ref | profile
    credential_ref: str = ""            # a profile's name; for a stored key, filled in by the server
    access_key_id: str = ""
    secret_access_key: str = ""
    session_token: str = ""


class FileSystemRegistration(S3Fields):
    """Request body for registering a new filesystem."""
    slug: str
    display_name: str
    local_mount_point: str = ""
    protocol: str = "local"
    canonical_mount_point: str = ""
    description: str = ""
    egeria_url: str = ""
    egeria_server: str = ""
    #: Ignored (owner, 2026-10-09): accepted only so an older caller is not refused; logged.
    egeria_user: str = ""
    egeria_password: str = ""
    group_slug: str = ""
    # Reach provenance and the lab flag, all optional (reach_provenance validates; IP literals are refused).
    reach_mode: str = ""
    reach_host: str = ""
    mount_kind: str = ""
    copied_at: str = ""
    copy_source: str = ""
    lab_no_egeria: bool = False


def _provenance_fields(body) -> dict:
    """The validated reach fields and the lab flag of a registration, as FileSystemEntity keywords (400 with the
    form's words when one cannot be stored)."""
    from resource_explorer import reach_provenance as rp

    try:
        fields = rp.validate({k: getattr(body, k) for k in rp.TEXT_FIELDS})
        description = rp.validate_description(body.description, strip=False)
    except rp.ReachProvenanceError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {**fields, "description": description, "lab_no_egeria": bool(body.lab_no_egeria)}


class FileSystemSurveyRequest(BaseModel):
    """Request body for running a filesystem survey."""
    mode: str = "hybrid"  # "local" | "hybrid" | "egeria"
    egeria_url: str | None = None
    egeria_server: str | None = None
    #: Ignored (owner, 2026-10-09): accepted only so an older caller is not refused; logged.
    egeria_user: str | None = None
    egeria_password: str | None = None
    force_publish: bool = False
    #: Publish to Egeria (Brief I round 4: an explicit choice). Also chosen by SENDING mode
    #: "hybrid" or "egeria"; the default mode alone never publishes.
    publish: bool = False


def _publish_chosen(req: "FileSystemSurveyRequest") -> bool:
    """Whether the caller chose to publish this survey to Egeria: `publish`/`force_publish`, or an
    explicitly sent mode "hybrid"/"egeria" (not the field's default)."""
    sent_mode = "mode" in req.model_fields_set and req.mode in ("hybrid", "egeria")
    return bool(req.publish or req.force_publish or sent_mode)


def _refuse_lab(fs, what: str) -> None:
    """409 with the lab words when `fs` is a lab file system (lab_mode): checked after the route's own permission check,
    before anything is asked of Egeria. The surveyor's write methods check again (Layer 2)."""
    from resource_explorer.lab_mode import LabNoEgeria, is_lab

    if is_lab(fs):
        raise HTTPException(status_code=409, detail=str(LabNoEgeria(what, fs.slug)))


# ── One Activity row per press on the file-system card (TR-70) ────────────────────────────────────────────────────

def _press_row(slug: str, what: str, *, status: str, outcome: str, publish: bool = False,
               detail: dict | None = None) -> None:
    """Write the press's one row: what was pressed, by whom, how it came out. Best effort: a row that could not be
    written is logged and never turns a press that happened into an error."""
    try:
        from resource_explorer.activity_logger import log_press
        from resource_explorer.run_queue import requested_by

        registry = ProjectRegistry()
        fs = registry.get_filesystem(slug)
        log_press(registry, "filesystem", slug, fs.display_name if fs else slug, what=what, outcome=outcome,
                  by=requested_by() or "", status=status, publish=publish, detail=detail)
    except Exception:  # noqa: BLE001
        log.warning("%s: could not write the activity row for '%s'", slug, what, exc_info=True)


def _press_chain(args, kwargs) -> dict | None:
    """The stage-survey step a press was asked as ({stage, n, m}, from its request body's `chain`), or None."""
    from resource_explorer.filesystem_stage_surveys import chain_of

    req = kwargs.get("req") if "req" in kwargs else (args[1] if len(args) > 1 else None)
    return chain_of(getattr(req, "chain", None))


def _press_content(args, kwargs) -> str:
    """The walk's content work a press asked for ("heads" | "hashes" | ""), from its request body."""
    req = kwargs.get("req") if "req" in kwargs else (args[1] if len(args) > 1 else None)
    return str(getattr(req, "content", "") or "")


def record_press_cost(slug: str, press: str, seconds: float, result, *, content: str = "") -> None:
    """What a press cost (wall time, bytes read when its answer says): kept so the next press can say it before it
    starts. Not for an Egeria-led Survey, which only submits Egeria's run (its time is Egeria's)."""
    if isinstance(result, dict) and result.get("led_by") == "egeria" and "run" in result:
        return
    from resource_explorer.filesystem_stage_surveys import record_press_cost as record

    record(ProjectRegistry(), slug, press, seconds, result, content=content)


def _logged_press(what: str, *, publish: bool = False, outcome=None, cost_press: str = ""):
    """Decorator for a press route: the route's own answer says how it came out (`outcome(result)` -> words, or
    (status, words)); a press the route refused (409/422/502...) is an error row with the refusal. A request that was not
    allowed to start (401/403/404) leaves no row: nothing was pressed. `cost_press` names the press whose wall time and
    bytes read are recorded when it ran here (a queued press records its own, in the run)."""
    import functools
    import time

    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            slug = kwargs.get("slug") or (args[0] if args else "")
            started = time.monotonic()
            # A step of a stage survey run inside the request (Check again, an Egeria-led Survey): its one row says
            # "(<Stage> survey, step n of m)" and carries the chain, as a queued step's row does (filesystem_press).
            chain = _press_chain(args, kwargs)
            if chain:
                from resource_explorer.filesystem_stage_surveys import chain_label

                label = f"{what} {chain_label(chain['stage'], chain['n'], chain['m'])}"
                row = {"detail": {"chain": chain}}
            else:
                label, row = what, {}
            try:
                result = fn(*args, **kwargs)
            except HTTPException as exc:
                if exc.status_code not in (401, 403, 404):
                    _press_row(slug, label, status="error", outcome=f"refused · {str(exc.detail)[:200]}", publish=publish, **row)
                raise
            except PermissionError:
                raise
            except SourceChanged as exc:
                # The path now comes from another source (mount_source): refused with its own words, nothing read.
                _press_row(slug, label, status="error", outcome=f"refused · {exc}", publish=publish, **row)
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            except Exception as exc:  # noqa: BLE001
                _press_row(slug, label, status="error", outcome=f"failed · {type(exc).__name__}: {str(exc)[:160]}",
                           publish=publish, **row)
                raise
            if isinstance(result, dict) and result.get("status") == "started" and result.get("activity_id") and result.get("press"):
                return result      # TR-71: a queued press (its answer carries `press`; the Derive run route answers `analysis_id` and is not decorated): its one row was opened at enqueue and the run closes it
            if cost_press:
                record_press_cost(slug, cost_press, time.monotonic() - started, result, content=_press_content(args, kwargs))
            try:
                said = outcome(result) if outcome else "done"
            except Exception:  # noqa: BLE001 -- the words are best effort
                said = "done"
            status, words = said if isinstance(said, tuple) else ("ok", said)
            _press_row(slug, label, status=status, outcome=words, publish=publish, **row)
            return result
        wrapper.press_meta = (what, outcome, publish)       # TR-71: the queued run reads the words from here
        wrapper.cost_press = cost_press
        return wrapper
    return deco


#: A publish press that finds its report already holds everything chosen: answered 200, creating nothing (C3).
NOTHING_NEW_WORDS = "already published · nothing new to send"


def _published_words(r: dict) -> tuple[str, str]:
    """A publish press's outcome from the answer: what landed, or why nothing was sent."""
    if r.get("publish_refused") or r.get("publish_error"):
        return "error", f"not published · {r.get('publish_refused') or r.get('publish_error')}"[:200]
    if r.get("published") and r.get("nothing_new"):
        return "ok", f"{NOTHING_NEW_WORDS} · report {str(r.get('report_guid') or '')[:8]}"
    if r.get("published"):
        added = f" · added {r['added']}" if r.get("report_reused") and r.get("added") else ""
        return "ok", f"published · {r.get('landed_words') or 'report ' + str(r.get('report_guid') or '')[:8]}{added}"
    return "error", f"not published · {r.get('not_published_why') or 'nothing landed in Egeria'}"[:200]


def _folder_survey_words(r: dict) -> tuple[str, str]:
    if r.get("led_by") == "egeria":
        return "triggered", "submitted to Egeria's Folder Survey · its report is read back when it finishes"
    files = r.get("total_files")
    return "ok", (f"detailed by Resource Explorer · {files if files is not None else 'an unknown number of'} files"
                  + (" · capped" if r.get("capped") else "") + (" · published" if r.get("published") else ""))


#: T71-6 wording (g): what a Run press answers with, beside the `view`: the counts its callers read and what its cost
#: line is priced from (`filesystem_stage_surveys._bytes_read`/`_files`). The rest of a run's metrics (the machine's
#: name, paths, per-file notes and errors, mount errors) stays in the stored run, where the card reads it.
PROFILE_ANSWER_KEYS = ("run_id", "data_files", "egeria_files", "re_files", "re_bytes_read", "re_seconds", "rows")
NARRATIVE_ANSWER_KEYS = ("ran_at", "files", "outcomes", "sections", "chunks", "stored", "files_not_shown")


def _press_answer(summary: dict, keys: tuple[str, ...], view: dict) -> dict:
    return {**{k: summary[k] for k in keys if k in summary}, "view": view}


def _run_words(r: dict) -> str:
    """The run's own words from the view the route answered with (the stored counts), else 'done'."""
    return str((((r.get("view") or {}).get("run") or {}).get("words")) or "done")[:200]


class EgeriaSurveyReportRow(BaseModel):
    """A SurveyReport as it actually exists in Egeria right now (live read via
    the real ReportSubject relationship). See databases.py's identical model
    and resource_explorer/surveyors/egeria_survey_reader.py."""
    guid: str
    qualified_name: str
    display_name: str
    surveyed_at: str
    #: None = not counted (an Egeria-written report states no count and RE holds none): never drawn as 0.
    annotation_count: int | None = None
    schema_count: int
    table_count: int
    column_count: int
    description: str


class EgeriaAnnotationItem(BaseModel):
    guid: str
    annotation_type: str
    summary: str
    confidence: int | None
    analysis_step: str
    explanation: str
    expression: str
    json_properties: dict
    #: Egeria's `contentStatus` — "DRAFT" marks an unconfirmed PROPOSAL
    #: (Phase 1 slice 10). Declared here too even though no filesystem
    #: analysis proposes anything yet: the three copies of this model are read
    #: by ONE frontend renderer, so a field present in two of them and absent
    #: from the third shows a badge on two tabs and silently not on the
    #: third — the exact failure this whole chain exists to avoid.
    content_status: str = ""


@router.get("/by-passages")
def find_filesystems_by_passages(q: str) -> dict:
    """The Resource Locator's passage search: file systems whose pressed narrative files say something about `q`, ranked
    by best passage, each cited and labelled a proposal. File systems never pressed are counted, not searched."""
    from resource_explorer.narrative_context import locate

    if not q.strip():
        raise HTTPException(status_code=422, detail="q is empty.")
    return locate(ProjectRegistry(), q.strip())


@router.get("/", response_model=list[FileSystemSummary])
def list_filesystems():
    """List all registered filesystems."""
    from resource_explorer.egeria_linkage import describe_publish_status

    registry = ProjectRegistry()
    filesystems = registry.list_filesystems()

    result = []
    for fs in filesystems:
        latest = registry.get_latest_filesystem_survey(fs.slug)
        disp = registry.get_disposition_for_entity("filesystem", fs.slug) or {}
        publish_status = describe_publish_status(
            registry, "filesystem", fs.slug, fs.egeria_asset_guid or "")
        last_surveyed, is_published, publish_note = _header_survey_words(
            registry, fs, publish_status["is_published"], publish_status["note"])
        result.append(
            FileSystemSummary(
                slug=fs.slug,
                display_name=fs.display_name,
                local_mount_point=fs.local_mount_point,
                canonical_mount_point=fs.canonical_mount_point or "",
                description=fs.description,
                status=fs.status.value,
                last_surveyed_at=last_surveyed,
                egeria_asset_guid=fs.egeria_asset_guid or "",
                file_count=fs.file_count,
                data_file_count=fs.data_file_count,
                egeria_url=fs.egeria_url or "",
                egeria_server=fs.egeria_server or "",
                group_slug=getattr(fs, "group_slug", "") or "",
                disposition=disp.get("disposition", "undecided"),
                is_published=is_published,
                egeria_publish_note=publish_note,
                working_set_hidden=registry.is_working_set_hidden("filesystem", fs.slug),
                **_remote_summary(fs),
                **_provenance_summary(fs),
            )
        )
    return result


def _header_survey_words(registry, fs, is_published: bool, note: str) -> tuple[str, bool, str]:
    """(last_surveyed_at, is_published, note) for the stage header. `file_systems.last_surveyed_at` is moved only by an
    RE-led walk, and `is_published` reads only the cached asset GUID, so an Egeria-led Folder Survey that was read back
    left the header at "surveyed 24d ago · not published to Egeria". When the newest completed native Folder Survey is
    newer, its date is the header's, and a report read back after the latest reset is "published". Derived on read from
    the native-survey rows (no writer), so every route that moves a run reads the same answer."""
    from resource_explorer.folder_survey_view import _when, newest_egeria_report

    last = fs.last_surveyed_at or ""
    is_published, note = _folder_cataloged(registry, fs, is_published, note)
    try:
        rep = newest_egeria_report(registry, fs.slug)
    except Exception:  # noqa: BLE001 -- the header keeps what the registry row says
        log.warning("%s: the newest Egeria folder survey could not be read for the header", fs.slug, exc_info=True)
        return last, is_published, note
    if not rep:
        return last, is_published, note
    at, kept = _when(rep["at"]), _when(last)
    if at is not None and (kept is None or at > kept):
        last = rep["at"]
    if rep["published"]:
        is_published, note = True, ""
    return last, is_published, note


def _folder_cataloged(registry, fs, is_published: bool, note: str) -> tuple[bool, str]:
    """Whether the heading says the folder is in Egeria. The newest read-back of the folder itself (the Publish section's
    own source) wins over the cached GUID, unless a later check of that GUID found it stale."""
    from resource_explorer.catalogue_commit import _ts

    proof = registry.latest_filesystem_root_proof(fs.slug)
    if not proof or proof.get("proof") != registry.FS_ROOT_ATTACHED:
        return is_published, note
    linkage = registry.get_egeria_linkage("filesystem", fs.slug) or {}
    if linkage.get("status") == "stale" and _ts(linkage.get("last_checked_at")) > _ts(proof.get("read_at")):
        return is_published, note
    return True, ""


def _remote_summary(fs) -> dict:
    from resource_explorer import reach_mechanisms

    if not reach_mechanisms.is_remote(fs):
        return {"protocol": "local", "location": "", "credential_name": ""}
    from resource_explorer.reach_mechanisms.s3 import S3Settings

    st = S3Settings.from_filesystem(fs)
    return {"protocol": fs.protocol, "location": st.location, "credential_name": st.credential_name()}


#: The refusal for a host profile given with an endpoint.
PROFILE_HAS_ITS_ENDPOINT = ("A host profile is used only with AWS, or with the endpoint_url set in that profile on this server: "
                            "leave the endpoint URL blank. For another store (MinIO), set endpoint_url in the profile, or "
                            "give a key.")


def _s3_settings(slug: str, f: S3Fields):
    """The mechanism settings a form describes. A typed key is named by the ref it WILL be held under. A host profile's
    endpoint comes from the host (boto3 reads `endpoint_url` from the profile), never from the form."""
    from resource_explorer.reach_mechanisms import CREDENTIAL_PROFILE, CREDENTIAL_SECRET_REF, ReachError
    from resource_explorer.reach_mechanisms.s3 import S3Settings, secret_ref

    kind = (f.credential_kind or "none").strip()
    ref = (f.credential_ref or "").strip()
    if kind == CREDENTIAL_PROFILE and f.endpoint_url.strip():
        raise HTTPException(status_code=400, detail=PROFILE_HAS_ITS_ENDPOINT)
    if kind == CREDENTIAL_SECRET_REF:
        ref = secret_ref(ProjectRegistry._normalize_slug(slug) if slug else "new")
    try:
        return S3Settings(bucket=f.bucket.strip(), endpoint_url=f.endpoint_url.strip(), region=f.region.strip(),
                          root_prefix=f.root_prefix.strip(), path_style=f.path_style, tls_verify=f.tls_verify,
                          credential_kind=kind, credential_ref=ref,
                          access_key_id=f.access_key_id.strip()).validate()
    except ReachError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


class S3ReachCheck(S3Fields):
    slug: str = ""


@router.get("/reach-mechanisms")
def list_reach_mechanisms() -> dict:
    """The installed reach mechanisms' manifests, and every entry point that was skipped, by name with its error."""
    from resource_explorer import reach_mechanisms
    from resource_explorer.reach_mechanisms.s3 import secrets_store_configured

    found = reach_mechanisms.discover_mechanisms()
    return {"mechanisms": [cls.manifest.as_dict() for cls in found.values()],
            "skipped": reach_mechanisms.mechanism_load_failures(),
            "secrets_store_configured": secrets_store_configured()}


@router.post("/check-reach")
def check_s3_reach(req: S3ReachCheck) -> dict:
    """"Check reach" on the register form, before Register: one ListObjectsV2 with MaxKeys=1 under the root, answered
    with the outcome-3 sentence or the source's refusal. Nothing is stored: a typed key is used for this one call and
    dropped. Gated like registration (it reaches out from this server)."""
    from resource_explorer.reach_mechanisms import CREDENTIAL_SECRET_REF, ReachError
    from resource_explorer.reach_mechanisms.s3 import S3Mechanism, re_host, unreachable_sentence

    _require_registration_right(ProjectRegistry())
    settings = _s3_settings(req.slug, req)
    key = None
    if settings.credential_kind == CREDENTIAL_SECRET_REF:
        if not (req.access_key_id.strip() and req.secret_access_key.strip()):
            raise HTTPException(status_code=400, detail="a stored key is checked with the key typed on the form: "
                                                        "give its access key id and secret access key")
        key = (req.access_key_id.strip(), req.secret_access_key.strip(), req.session_token.strip())
    try:
        return S3Mechanism(settings, key=key).check_reach()
    except ReachError as exc:
        from datetime import datetime, timezone

        return {"reachable": False, "error": str(exc), "host": re_host(), "credential_name": settings.credential_name(),
                "location": settings.location, "protocol": "s3",
                "sentence": unreachable_sentence(re_host(), settings.credential_name(), str(exc),
                                                 datetime.now(timezone.utc).isoformat())}


def _mount_source_fields(path: str) -> dict:
    """Where a local path comes from now (mount_source), recorded at registration: the mount holding it, its type, and a
    network mount's server and share (never the user part). Nothing when the mount table cannot be read here: the
    first walk records it then."""
    from datetime import UTC, datetime

    from resource_explorer import mount_source

    try:
        src = mount_source.source_of(path)
    except Exception:
        log.warning("could not read where %s is mounted from", path, exc_info=True)
        return {}
    return src.record(datetime.now(UTC).isoformat(timespec="seconds")) if src else {}


@router.post("/", response_model=FileSystemSummary)
def register_filesystem(registration: FileSystemRegistration):
    """Register a new filesystem connection."""
    from resource_explorer.web.routes._validation import ignore_egeria_credentials

    ignore_egeria_credentials(registration, where="register filesystem")

    registry = ProjectRegistry()
    _require_registration_right(registry)
    protocol = (registration.protocol or "local").strip().lower()
    if protocol == "s3":
        return _register_s3(registry, registration)
    if protocol != "local":
        raise HTTPException(status_code=400, detail=f"No reach mechanism speaks {protocol!r} on this server.")
    if not registration.local_mount_point.strip():
        raise HTTPException(status_code=400, detail="A local file system needs its mount point.")
    # A leading ~ is refused here, with the full-path words: stored as typed it is never a folder at survey time, and
    # paths are taken as typed (check-mount does not expand one either).
    from resource_explorer.file_reach import refuse_home

    try:
        refuse_home(registration.local_mount_point)
        refuse_home(registration.canonical_mount_point)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    for what, mount in (("local mount point", registration.local_mount_point),
                        ("canonical mount point", registration.canonical_mount_point)):
        if mount.strip() and not mount.strip().rstrip("/"):
            raise HTTPException(
                status_code=400,
                detail=f"The {what} is the root of the file system ('/'). Register the folder to catalog, not the root.")

    if registry.filesystem_exists(registration.slug):
        raise HTTPException(
            status_code=400,
            detail=f"FileSystem '{registration.slug}' already registered."
        )

    # Create filesystem entity
    fs = FileSystemEntity(
        slug=registration.slug,
        display_name=registration.display_name,
        local_mount_point=registration.local_mount_point,
        canonical_mount_point=registration.canonical_mount_point,
        egeria_url=registration.egeria_url,
        egeria_server=registration.egeria_server,
        group_slug=registration.group_slug,
        **_provenance_fields(registration),
        **_mount_source_fields(registration.local_mount_point),
    )
    
    try:
        registry.register_filesystem(fs)
    except Exception as exc:
        log.exception("Failed to register filesystem")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to write to registry: {exc}"
        )

    # The answer is the STORED row (a slug is stored with dashes as underscores), so a caller that selects the
    # new file system by the slug it gets back finds the row the list shows.
    stored = registry.get_filesystem(fs.slug) or fs
    return FileSystemSummary(
        slug=stored.slug,
        display_name=stored.display_name,
        local_mount_point=stored.local_mount_point,
        canonical_mount_point=stored.canonical_mount_point or "",
        description=stored.description,
        status=stored.status.value,
        last_surveyed_at="",
        egeria_asset_guid="",
        file_count=stored.file_count,           # None until a survey counts (review of #1209), not 0
        data_file_count=stored.data_file_count,
        egeria_url=stored.egeria_url or "",
        egeria_server=stored.egeria_server or "",
        group_slug=getattr(stored, "group_slug", "") or "",
        **_provenance_summary(stored),
    )


def _register_s3(registry: ProjectRegistry, registration: FileSystemRegistration) -> FileSystemSummary:
    """An S3 file system. A key is always typed, and goes to the secrets store FIRST (refused when none is configured, before any
    row is written); the registry keeps only its reference and the key id's last four characters (W42). Then the reach check
    runs and is recorded."""
    from resource_explorer import file_reach
    from resource_explorer.reach_mechanisms import CREDENTIAL_SECRET_REF, ReachError
    from resource_explorer.reach_mechanisms.s3 import key_tail, store_key

    if registry.filesystem_exists(registration.slug):
        raise HTTPException(status_code=400, detail=f"FileSystem '{registration.slug}' already registered.")
    provenance = _provenance_fields(registration)       # refused before a key is stored
    settings = _s3_settings(registration.slug, registration)
    if settings.credential_kind == CREDENTIAL_SECRET_REF:
        try:
            store_key(ProjectRegistry._normalize_slug(registration.slug), registration.access_key_id,
                      registration.secret_access_key, registration.session_token)
        except ReachError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    fs = FileSystemEntity(
        slug=registration.slug, display_name=registration.display_name,
        local_mount_point=settings.location, canonical_mount_point=settings.location,
        egeria_url=registration.egeria_url,
        egeria_server=registration.egeria_server, group_slug=registration.group_slug,
        protocol="s3", endpoint_url=settings.endpoint_url, region=settings.region, bucket=settings.bucket,
        root_prefix=settings.root, path_style=settings.path_style, tls_verify=settings.tls_verify,
        credential_kind=settings.credential_kind, credential_ref=settings.credential_ref,
        # W42: only the id's tail is stored (the reach line reads "key …XXXX (<ref>)" from it); the whole id goes to
        # the secrets store with the secret, by reference, and nowhere else.
        access_key_id=key_tail(settings.access_key_id), **provenance)
    try:
        registry.register_filesystem(fs)
    except Exception as exc:
        log.exception("Failed to register filesystem")
        raise HTTPException(status_code=500, detail=f"Failed to write to registry: {type(exc).__name__}")
    stored = registry.get_filesystem(fs.slug) or fs
    # One list call, recorded as the outcome-3 row (a refusal is recorded too: probe_remote catches ReachError).
    file_reach.probe_filesystem(stored.slug, registry)
    return FileSystemSummary(
        slug=stored.slug, display_name=stored.display_name, local_mount_point=stored.local_mount_point,
        canonical_mount_point=stored.canonical_mount_point or "", description=stored.description,
        status=stored.status.value, last_surveyed_at="", egeria_asset_guid="", file_count=None, data_file_count=None,
        egeria_url=stored.egeria_url or "", egeria_server=stored.egeria_server or "",
        group_slug=stored.group_slug or "", **_remote_summary(stored), **_provenance_summary(stored))


class MountCheckRequest(BaseModel):
    path: str = ""


def _require_registration_right(registry: ProjectRegistry) -> None:
    """Who may register a file system, and probe a path on this server's disk: the person who may CREATE a file
    system's asset in Egeria, the write registering exists to make. The database registration route checks
    nothing (it has no element to judge); this reuses the one decision every resource write calls
    (`workflows.curate.resource_access`, the `publish` write for an element not in Egeria yet): not signed in is
    refused, a Portal curator/admin is allowed, zones not in use is open, zones in use is Egeria's own answer."""
    from resource_explorer.web.routes.curate import require_resource_write

    require_resource_write(registry, "filesystem", "", "publish", element_guid="")


@router.post("/check-mount")
def check_mount(req: MountCheckRequest) -> dict:
    """Can THIS server read a mount path? A warning for the register form, never a gate: the server may see the
    file system at a different path than the person (or Egeria) does. Answers one of `readable`,
    `not_a_folder`, `not_readable`, `empty` (nothing typed). Reads nothing inside the folder beyond opening it,
    and takes the path as typed (no `~` expansion). Gated like registration: it tells the caller what exists on
    this server's disk."""
    import os

    _require_registration_right(ProjectRegistry())
    path = (req.path or "").strip()
    if not path:
        return {"state": "empty"}
    if os.path.isdir(path):
        if os.access(path, os.R_OK | os.X_OK):
            return {"state": "readable"}
        return {"state": "not_readable"}
    if os.path.exists(path):
        return {"state": "not_a_folder"}
    return {"state": "not_readable"}


@router.get("/{slug}/survey-results/boards")
async def get_filesystem_survey_results_boards(slug: str, stage: str = "") -> dict:
    """The By-analysis contents board's cheap half for filesystems — see
    `projects.py`'s identically-shaped route and `workflows.analysis.
    list_survey_result_boards`'s docstring."""
    from resource_explorer.workflows.analysis import list_survey_result_boards

    registry = ProjectRegistry()
    if not registry.get_filesystem(slug):
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")

    return await asyncio.to_thread(list_survey_result_boards, registry, "filesystem", slug, stage)


@router.get("/{slug}/survey-results")
async def get_filesystem_survey_results(
    slug: str, stage: str = "", include_empty: bool = False, board_id: str = "",
) -> dict:
    """The filesystem equivalent of `projects.py`'s `GET /{slug}/survey-
    results` ("By analysis" in /next) and `databases.py`'s identically-shaped
    route. See `workflows.analysis.build_survey_results`'s docstring — a
    filesystem gets one synthesized dashboard, since `FILESYSTEM_ANALYSIS_
    RESULTS_MAP` has exactly the one entry filesystem has an analysis for.

    `board_id` (optional): one board only, for the /next By-analysis pane's
    progressive fetch — see `projects.py`'s `get_survey_results` docstring."""
    from resource_explorer.workflows.analysis import build_survey_results

    registry = ProjectRegistry()
    if not registry.get_filesystem(slug):
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")

    return await asyncio.to_thread(
        build_survey_results, registry, "filesystem", slug, stage, include_empty, board_id,
    )


@router.get("/{slug}/questions")
async def get_filesystem_questions(
    slug: str,
    phase: str = "scouting",
    perspectives: str | None = None,
    purposes: str | None = None,
) -> dict:
    """The filesystem equivalent of `projects.py`'s `GET /{slug}/scouting-
    questions` and `databases.py`'s identically-shaped route — see that
    route's docstring, including why this is now off the event loop
    (BY-ANALYSIS-PROGRESSIVE-AND-GRAPH, 2026-09-28: `question_has_data`
    reaches the same expensive readers `/survey-results` already
    off-loads)."""
    from resource_explorer.workflows.scouting import build_question_checklist

    registry = ProjectRegistry()
    if not registry.get_filesystem(slug):
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")

    persp_list = [p.strip() for p in (perspectives or "").split(",") if p.strip()]
    purp_list = [p.strip() for p in (purposes or "").split(",") if p.strip()]
    return await asyncio.to_thread(
        build_question_checklist, registry, "filesystem", slug, phase, persp_list, purp_list,
    )


@router.delete("/{slug}/")
@decision_log.route("remove", "remove", entity_type="filesystem",
                    choice=lambda kw, r: {"removed": True, "children": kw.get("children") or "keep"})
def delete_filesystem(slug: str, children: str = "keep"):
    """Remove a filesystem registration and all its surveys from the registry.

    P1: a file system with sub-resources keeps them as top-level resources (`children=keep`, the default: the parent
    link is cleared), or removes them too (`children=remove`). Removing a sub-resource never touches its parent.

    Who may (``resource_rights``): 403 with words, before anything changes. With `children=remove` the parent AND every
    part that would go are checked first; if any is refused, the whole request is refused, naming them."""
    from resource_explorer import resource_rights

    registry = ProjectRegistry()
    if not registry.filesystem_exists(slug):
        raise HTTPException(
            status_code=404,
            detail=f"FileSystem '{slug}' not found."
        )
    if children not in ("keep", "remove"):
        raise HTTPException(status_code=422, detail="children is keep (the default) or remove.")
    resource_rights.require_removal(registry, "filesystem", slug)
    going = []
    if children == "remove":
        going = [c["entity_slug"] for c in registry.list_resource_children("filesystem", slug)
                 if c["entity_type"] == "filesystem" and registry.filesystem_exists(c["entity_slug"])]
        refused = resource_rights.removal_refusals(registry, [("filesystem", s) for s in going])
        if refused:
            raise HTTPException(status_code=403, detail=resource_rights.WORDS["children"].format(
                names=", ".join(refused), words=next(iter(refused.values()))))
    try:
        gone = []
        for kid in going:
            registry.remove_filesystem(kid)
            gone.append(kid)
        kept = [c["entity_slug"] for c in registry.list_resource_children("filesystem", slug)]
        registry.remove_filesystem(slug)
        return {"status": "ok", "message": f"FileSystem '{slug}' removed.", "children_removed": gone,
                "children_kept": kept}
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to delete filesystem '{slug}': {exc}"
        )


class SubResourcePress(BaseModel):
    """P1's "Make it a resource": the folder (relative to the file system's root), its name, and where it goes:
    {"mode": "existing", "slug": <investigation>} or {"mode": "new", "name": <title>}."""
    locator: str
    name: str = ""
    investigation: dict = {}


@router.get("/{slug}/sub-resources")
def list_sub_resources(slug: str) -> list[dict]:
    """The folders of this file system made resources of their own (P1): [{slug, name, locator, found}]. `found` is
    False when the folder is not in this file system's newest walk, None when no walk kept rows."""
    from resource_explorer import sub_resources

    registry = ProjectRegistry()
    if not registry.filesystem_exists(slug):
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    return sub_resources.children_view(registry, slug)


@router.get("/{slug}/sub-resources/options")
def sub_resource_options(slug: str, locator: str, current: str = "") -> dict:
    """What the confirm offers for this folder: the default name and the investigations (the parent's first; `current`,
    the one open in the browser, is the default when it holds the parent). `refusal` is why the press would be refused
    ("" when it would not); the press asks again, on the server."""
    from resource_explorer import sub_resources
    from resource_explorer.a2a_auth import caller

    try:
        return sub_resources.options(ProjectRegistry(), slug, locator, caller(), current=current)
    except sub_resources.Refused as exc:
        raise HTTPException(status_code=exc.status, detail=exc.words)


@router.post("/{slug}/sub-resources")
@decision_log.route("scope", "confirm", entity_type="filesystem", stage="scouting",
                    choice=lambda kw, r: {"locator": kw["req"].locator, "made": decision_log.refs(r, "slug", "entity_type")})
def make_sub_resource(slug: str, req: SubResourcePress) -> dict:
    """Make one folder of this file system a file system of its own (P1, `sub_resources.promote`). 403 with words for
    anyone but the owner of an investigation holding the file system, or an admin or curator; 400 for a folder
    outside its root; 409 for a folder already made one. Every check is made before anything is written."""
    from resource_explorer import sub_resources
    from resource_explorer.a2a_auth import caller

    registry = ProjectRegistry()
    identity = caller()
    if not registry.filesystem_exists(slug):
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    refusal = sub_resources.press_refusal(registry, slug, identity)
    if refusal:
        raise HTTPException(status_code=403, detail=refusal)
    _require_registration_right(registry)        # it registers a file system: the same gate as registering one
    try:
        return sub_resources.promote(registry, slug, req.locator, identity, name=req.name,
                                     investigation=req.investigation)
    except sub_resources.Refused as exc:
        raise HTTPException(status_code=exc.status, detail=exc.words)


@router.get("/{slug}/surveys/latest")
def get_latest_survey(slug: str):
    """Retrieve the latest complete survey for a filesystem."""
    registry = ProjectRegistry()
    survey = registry.get_latest_filesystem_survey(slug)
    if not survey:
        raise HTTPException(
            status_code=404,
            detail=f"No survey history found for filesystem '{slug}'."
        )
    return survey


@router.get("/{slug}/egeria-surveys", response_model=list[EgeriaSurveyReportRow])
def get_filesystem_egeria_surveys(slug: str) -> list[EgeriaSurveyReportRow]:
    """List SurveyReports that actually exist in Egeria right now for this
    filesystem (a live read via the real ReportSubject relationship)."""
    from resource_explorer.surveyors.filesystem.egeria_filesystem_surveyor import (
        EgeriaFileSystemSurveyor,
        EgeriaFileSystemSurveyorError,
    )

    registry = ProjectRegistry()
    fs = registry.get_filesystem(slug)
    if not fs:
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    if not fs.egeria_asset_guid:
        return []  # not yet cataloged in Egeria — nothing to walk from

    surveyor = EgeriaFileSystemSurveyor()
    try:
        reports = surveyor.get_survey_reports_by_guid(fs.egeria_asset_guid)
    except EgeriaFileSystemSurveyorError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    stored = _stored_report_counts(registry, slug)
    for r in reports:
        # A count the report did not state is RE's stored count of that report, else "not counted" (None), never 0.
        if not r.get("annotation_count_stated", True):
            r["annotation_count"] = stored.get(r.get("guid"))
    return [EgeriaSurveyReportRow(**{k: v for k, v in r.items() if k != "annotation_count_stated"}) for r in reports]


def _stored_report_counts(registry, slug: str) -> dict[str, int]:
    """{report guid: annotations RE stored from it}: the native run's `report_annotation_count` (step_runs), else the rows in
    the native annotations table. A report RE never read in has no entry."""
    from resource_explorer import native_survey_run as nsr

    out: dict[str, int] = {}
    for run in registry.list_native_survey_runs("filesystem", slug, nsr.FOLDER_SURVEY_QN):
        guid = run.get("survey_report_guid") or ""
        if not guid or guid in out:
            continue
        n = run.get("report_annotation_count")
        if n is None:
            n = registry.count_native_survey_annotations(guid) or None
        if n is not None:
            out[guid] = int(n)
    return out


@router.get("/{slug}/egeria-surveys/{report_guid}/annotations", response_model=list[EgeriaAnnotationItem])
def get_filesystem_egeria_annotations(slug: str, report_guid: str) -> list[EgeriaAnnotationItem]:
    """Fetch all annotations for a specific live Egeria SurveyReport, by the
    report's own GUID."""
    from resource_explorer.surveyors.filesystem.egeria_filesystem_surveyor import (
        EgeriaFileSystemSurveyor,
        EgeriaFileSystemSurveyorError,
    )

    registry = ProjectRegistry()
    fs = registry.get_filesystem(slug)
    if not fs:
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")

    surveyor = EgeriaFileSystemSurveyor()
    try:
        annotations = surveyor.get_annotations_by_report_guid(report_guid)
    except EgeriaFileSystemSurveyorError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    return build_annotation_items(EgeriaAnnotationItem, annotations)


# ── Attach the root folder (Files step 1) ────────────────────────────────

def _root_folder_view(registry: ProjectRegistry, slug: str) -> dict:
    """The root folder's state, derived from the NEWEST live proof row (one read since Egeria's last reset) and
    the GUID RE holds: `attached` only when the newest row says a read-back by GUID matched; `not_confirmed` when
    it says it did not (with the words); `held` when a GUID is held (the survey path published the folder) but no
    read-back was recorded yet, which is "not measured", never "not attached"; `not_attached` when there is
    neither. `reset_at` is the reset time when one exists."""
    proof = registry.latest_filesystem_root_proof(slug)
    reset_at = registry.filesystem_reset_at(slug)
    if not proof:
        fs = registry.get_filesystem(slug)
        held = ((fs.egeria_asset_guid if fs else "") or "").strip()
        return {"state": "held" if held else "not_attached", "guid": held, "read_back_at": "", "by": "",
                "why": "", "reset_at": reset_at}
    attached = proof["proof"] == registry.FS_ROOT_ATTACHED
    detail = proof.get("detail") or {}
    return {
        "state": "attached" if attached else "not_confirmed",
        "guid": proof.get("element_guid", ""),
        "read_back_at": proof.get("read_at", ""),
        "by": proof.get("recorded_by", ""),
        "why": "" if attached else str(detail.get("why", "")),
        "note": str(detail.get("note", "")) if attached else "",
        "reset_at": reset_at,
    }


@router.get("/{slug}/root-folder")
def get_root_folder(slug: str) -> dict:
    """Whether this file system's root folder is attached in Egeria, from the proof row (see `_root_folder_view`), and
    what the signed-in person's Publish sends with it (`goes_out`; None when signed out)."""
    registry = ProjectRegistry()
    fs = registry.get_filesystem(slug)
    if not fs:
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    from resource_explorer import file_reach
    from resource_explorer.egeria_identity import caller_user_id
    from resource_explorer.single_publish import goes_out

    viewer = caller_user_id()
    beside = file_reach.fork_for(registry, fs).surveyor == file_reach.SURVEYOR_EGERIA
    return {**_root_folder_view(registry, slug),
            "survey": _survey_goes(registry, slug, beside_egeria=beside),
            "goes_out": goes_out(registry, "filesystem", slug, viewer) if viewer else None}


def _survey_goes(registry, slug: str, *, beside_egeria: bool) -> dict:
    """What the next Publish does with the stored survey's report: {exists, sends, state, word}. `sends` False only for a
    report read back in Egeria with no chosen measure waiting, which Egeria still holds or could not be asked about."""
    from resource_explorer import report_held
    from resource_explorer.folder_survey_view import published_walk

    if _stored_measures(registry, slug, beside_egeria=beside_egeria) is None:
        return {"exists": False}
    goes = {"exists": True, "sends": True, "state": "saved", "word": "will publish"}
    try:
        walk = published_walk(registry, slug, beside_egeria=beside_egeria)
    except Exception:  # noqa: BLE001 -- the press itself reads it again; the line keeps what it always said
        log.warning("%s: could not read whether the survey's report is published", slug, exc_info=True)
        return goes
    if not walk or not walk["report_guid"] or not walk["published"]:
        return goes
    held = report_held.held(registry, "filesystem", slug, walk["report_guid"], walk["at"])
    if held == report_held.GONE:
        return {**goes, "word": "will publish again · Egeria no longer holds it"}
    if walk["measures_pending"]:
        n = walk["measures_pending"]
        return {**goes, "word": f"published · {n} result{'' if n == 1 else 's'} will be added"}
    if held == report_held.UNREAD:
        return {"exists": True, "sends": False, "state": held, "word": "published · couldn't check that Egeria still holds it"}
    return {"exists": True, "sends": False, "state": held, "word": "published · nothing new to send"}


def _stored_measures(registry, slug: str, *, beside_egeria: bool) -> dict | None:
    """The newest stored run whose measures a Publish sends: the run beside Egeria's own folder survey where that leads,
    else Resource Explorer's own walk. None when there is none."""
    surveys = registry.list_filesystem_surveys(slug)
    if beside_egeria:
        runs = [r for r in surveys if r.get("source") == "walk-extensions"]
        return max(runs, key=lambda r: r.get("surveyed_at") or "") if runs else None
    walks = [r for r in surveys if (r.get("survey_data") or {}).get("surveyed_by")]
    return max(walks, key=lambda r: (r["survey_data"].get("surveyed_at") or r.get("surveyed_at") or "")) if walks else None


def _publish_the_rest(registry, slug: str, root_guid: str, who: str) -> dict:
    """The parts of a file system's one Publish that follow its root folder, each on its own: the survey report with its
    chosen measures, the confirmed data classes and glossary terms, the links to the columns Egeria lists, then what is saved
    on the page. A part that fails is said and the next
    one is still tried. Answers `sent_state`, `sent_words`, `sent_failures` and `sent_parts` (one row per part)."""
    from resource_explorer import file_reach, fs_review, single_publish

    parts: list[dict] = []
    failed: list[dict] = []

    def measures() -> tuple[str, str]:
        beside = file_reach.ensure_checked(slug, registry).surveyor == file_reach.SURVEYOR_EGERIA
        run = _stored_measures(registry, slug, beside_egeria=beside)
        if run is None:
            return "skipped", "no stored survey to publish"
        res = _publish_walk(registry, registry.get_filesystem(slug), run["survey_data"], slug, check_reach=not beside)
        status, words = _published_words(res)
        if status == "error":
            return single_publish.PARTLY_SENT, words
        if res.get("nothing_new"):
            return "done", "already in Egeria · nothing new"
        chosen = (res.get("declared_measures") or {}).get("words")
        return "done", words + (f" · {chosen}" if chosen else "")

    def classes() -> tuple[str, str]:
        run, confirmed = fs_review.confirmed_classes(registry, slug)
        if not confirmed:
            return "skipped", "none confirmed"
        proof = _send_data_classes(registry, registry.get_filesystem(slug), run, confirmed)
        kept_back = proof.get("not_sent") or []
        words = ("already in Egeria · nothing new" if proof.get("nothing_new")
                 else f"{proof.get('added') or 0} confirmed match{'es' if proof.get('added') != 1 else ''} published")
        if kept_back:
            return single_publish.PARTLY_SENT, f"{len(kept_back)} not published: {kept_back[0]['why']} · {words}"
        return "done", words

    def terms() -> tuple[str, str]:
        from resource_explorer import glossary_terms

        if not glossary_terms.to_note(registry, slug):
            return "skipped", "no new confirmed glossary term"
        fs = registry.get_filesystem(slug)
        return glossary_terms.publish_outcome(glossary_terms.publish_files(_file_surveyor(fs), fs, registry))

    def columns() -> tuple[str, str]:
        from resource_explorer import file_column_links

        fs = registry.get_filesystem(slug)
        return file_column_links.outcome(file_column_links.publish(_file_surveyor(fs), fs, registry))

    def saved() -> tuple[str, str]:
        res = single_publish.send_with_publish(registry, "filesystem", slug, root_guid, who)
        failed.extend(single_publish.failures(res))
        return single_publish.outcome(res)

    from resource_explorer.filesystem_press import say_progress

    for what, send in (("survey report", measures), ("data classes", classes), ("glossary terms", terms), ("links to columns", columns), ("saved items", saved)):
        say_progress(f"sending the {what}")
        said = len(failed)
        try:
            state, words = send()
        except Exception as exc:  # noqa: BLE001 - the attach itself is done and the next part is still tried
            log.warning("Publishing the %s of %s failed", what, slug, exc_info=True)
            why = exc.detail if isinstance(exc, HTTPException) else f"{type(exc).__name__}: {exc}"
            state, words = single_publish.PARTLY_SENT, f"not sent · {why}"[:300]
        if state == single_publish.PARTLY_SENT and len(failed) == said:
            failed.append({"what": what, "word": words})
        parts.append({"what": what, "state": state, "words": words})
    did = [p for p in parts if p["state"] != "skipped"]
    return {"sent_state": single_publish.PARTLY_SENT if failed else "done" if did else "skipped",
            "sent_words": " · ".join(p["words"] if p["what"] == "saved items" else f"{p['what']}: {p['words']}"
                                     for p in did) or parts[-1]["words"],
            "sent_failures": failed, "sent_parts": parts}


def _attach_words(r: dict) -> str:
    folder = "created the root folder in Egeria" if r.get("created") else "root folder already in Egeria · read back"
    return f"{folder} · {r['sent_words']}"[:400] if r.get("sent_words") else folder


class AttachRootRequest(BaseModel):
    #: Only Curate's Publish asks for this: the survey report with its measures, the confirmed data classes and the items
    #: saved on the page go too. Scouting's press and the survey card's attach the folder and nothing else.
    send_saved_items: bool = False
    #: Curate's Publish as one queued run that outlives the page. Ignored without `send_saved_items`.
    queued: bool = False


@router.post("/{slug}/attach-root")
@_logged_press("Attach root folder", publish=True, outcome=lambda r: _attach_words(r))
def attach_root_folder(slug: str, req: AttachRootRequest | None = None) -> dict:
    """Attach the file system's ROOT FOLDER as an Egeria asset, as the signed-in person, and read it back by GUID.

    With `send_saved_items` (Curate's one Publish) the rest of the page goes too, in this order, once the read-back
    confirmed the folder: the stored survey's report with its chosen measures, the confirmed data classes, then the tags
    and group, documentation sources and the person's own rating and notes (`_publish_the_rest`). Without it nothing else
    is sent. A part that does not go never stops the others or fails the attach: it is in the answer's `sent_failures`. The
    survey-driven publish above (`/publish`) is unchanged. A press with a GUID already held reads that element back and
    creates nothing. The proof row records the GUID Egeria's read-back returned and when.

    `queued` (Curate's Publish) answers at once with the run's activity id; a second press while it is going answers that
    run. Where the person's session cannot be held here it runs inside the request, as before."""
    registry = ProjectRegistry()
    fs_entity = registry.get_filesystem(slug)
    if not fs_entity:
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")

    from resource_explorer.web.routes.curate import require_resource_write
    require_resource_write(registry, "filesystem", slug, "publish")
    _refuse_lab(fs_entity, "attach root folder")
    if req is not None and req.queued and req.send_saved_items:
        from resource_explorer import filesystem_press

        queued = filesystem_press.enqueue(registry, slug, "publish")   # None = cannot hold the session here
        if queued is not None:
            return queued

    try:
        from resource_explorer.egeria_clients import Caller
        from resource_explorer.egeria_identity import caller_user_id
        from resource_explorer.surveyors.filesystem.egeria_filesystem_surveyor import EgeriaFileSystemSurveyor

        surveyor = EgeriaFileSystemSurveyor(
            platform_url=fs_entity.egeria_url or None, view_server=fs_entity.egeria_server or None,
            identity=Caller())
        out = surveyor.attach_root_folder(fs_entity, registry=registry)
        who = caller_user_id()
        registry.append_filesystem_root_proof(
            slug,
            proof=registry.FS_ROOT_ATTACHED if out["matched"] else "folder_not_confirmed",
            element_guid=out["guid"], qualified_name=out.get("qualified_name", ""),
            detail={"why": out.get("why", ""), "type_name": out.get("type_name", ""), "created": out["created"],
                    **({"note": out["note"]} if out.get("note") else {})},
            recorded_by=who)
        reach = None
        reach_error = ""       # set when the probe could not run: the attach itself still succeeded
        if out["matched"]:
            # Files step 2: the reachability probe runs at registration (here, where the file system first has an
            # Egeria element to ask about) and before each survey. It never fails the attach.
            try:
                from resource_explorer import file_reach

                reach = file_reach.probe_filesystem(slug, registry).as_dict()
            except Exception as exc:  # noqa: BLE001
                log.warning("Reachability probe after attaching %s failed", slug, exc_info=True)
                reach_error = f"{type(exc).__name__}: {str(exc)[:200]}"
        sent: dict = {}
        if req is not None and req.send_saved_items:
            sent = (_publish_the_rest(registry, slug, out["guid"], who) if out["matched"]
                    else {"sent_state": "skipped", "sent_failures": [], "sent_parts": [],
                          "sent_words": "the root folder was not confirmed, so nothing else was sent"})
        return {**_root_folder_view(registry, slug), **sent, "created": out["created"],
                "qualified_name": out.get("qualified_name", ""), "type_name": out.get("type_name", ""),
                "reach": reach, "reach_error": reach_error}
    except PermissionError:
        raise      # no caller / expired sign-in: the app's 401 handler, never a 500
    except Exception as exc:
        from resource_explorer.egeria_clients import refusal

        refused = refusal(exc)
        if refused is not None:
            raise refused from exc
        log.exception("Attaching the root folder failed for %s", slug)
        raise HTTPException(status_code=500, detail=f"Publish failed: {exc}")


class ReachabilityResultModel(BaseModel):
    """One reachability probe result, past or just-run — Phase 1 slice #13.
    Mirrors resource_reachability's columns; see reachability.py's module
    docstring for the outcome vocabulary and how each maps to Egeria's raw
    CHECK_ASSET response."""
    resource_type: str = "filesystem"
    filesystem_slug: str
    probed_at: str
    probed_from: str = ""
    outcome: str
    error_code: str = ""
    error_detail: str = ""
    latency_ms: int | None = None
    engine_action_guid: str = ""


@router.get("/{slug}/reachability/history", response_model=list[ReachabilityResultModel])
def get_filesystem_reachability_history(slug: str, limit: int = 20):
    """Reachability probe history for this filesystem, most recent first."""
    registry = ProjectRegistry()
    if not registry.filesystem_exists(slug):
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    rows = registry.list_reachability_history(slug, limit=limit)
    return [ReachabilityResultModel(**r) for r in rows]


# ── Edit details (BRIEF-RE-REACH-PROVENANCE-2026-11-30 (d)): the registry only, nothing is sent to Egeria ──────────

class FileSystemDetailsEdit(BaseModel):
    """A partial edit: only the keys sent change."""
    description: str | None = None
    reach_mode: str | None = None
    reach_host: str | None = None
    mount_kind: str | None = None
    copied_at: str | None = None
    copy_source: str | None = None
    lab_no_egeria: bool | None = None


#: R2: setting the lab flag never cancels anything already sent; the answer says where to cancel it.
LAB_SET_WHILE_RUNNING = "an Egeria action is still running ({what}); cancel it from the survey tab"


def _egeria_actions_running(registry, slug: str) -> list[str]:
    """The Egeria surveys of this file system still in flight (newest run per process, derived from stored proof)."""
    from resource_explorer import native_survey_run as nsr

    newest: dict[str, dict] = {}
    for run in registry.list_native_survey_runs("filesystem", slug):
        newest.setdefault(run.get("step_key") or "", run)
    running = []
    for key, run in newest.items():
        stored = (registry.count_native_survey_annotations(run["survey_report_guid"])
                  if run.get("survey_report_guid") else None)
        if nsr.derive_native_state(run, stored_annotation_count=stored)["state"] in nsr.IN_FLIGHT_STATES:
            running.append(key.split(":", 1)[-1] if ":" in key else key)
    return running


@router.post("/{slug}/mount-source/accept")
@decision_log.route("proposal", "confirm", entity_type="filesystem", stage="discovery")
def accept_mount_source(slug: str) -> dict:
    """Accept the path's current source as this file system's source from now on (mount_source.accept): for when the path
    now comes from another server or disk on purpose. The same rights as editing its details; one activity row says from
    what to what. Remounting the old source instead needs nothing here: the next walk finds it unchanged."""
    from resource_explorer import mount_source
    from resource_explorer.run_queue import requested_by
    from resource_explorer.web.routes.curate import require_resource_write

    registry = ProjectRegistry()
    fs = registry.get_filesystem(slug)
    if not fs:
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    if (fs.protocol or "local") != "local":
        raise HTTPException(status_code=400, detail="Only a local path has a mount source to accept.")
    require_resource_write(registry, "filesystem", slug, "decision")
    try:
        return mount_source.accept(registry, fs, requested_by() or "")
    except LookupError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.patch("/{slug}")
def edit_filesystem_details(slug: str, body: FileSystemDetailsEdit) -> dict:
    """Edit a file system's description, reach record and lab flag (only the keys sent). Validated as at registration;
    one activity row names each change ("field old → new"; a description without its text). Writes the registry only.
    Setting the lab flag while an Egeria survey runs succeeds and says so: nothing is cancelled for the person."""
    from resource_explorer import reach_provenance as rp
    from resource_explorer.run_queue import requested_by
    from resource_explorer.web.routes.curate import require_resource_write

    registry = ProjectRegistry()
    fs = registry.get_filesystem(slug)
    if not fs:
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    require_resource_write(registry, "filesystem", slug, "decision")
    sent = body.model_dump(exclude_unset=True)
    try:
        fields = rp.validate({k: v for k, v in sent.items() if k in rp.TEXT_FIELDS})
        if "description" in sent:
            fields["description"] = rp.validate_description(sent["description"])
    except rp.ReachProvenanceError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if sent.get("lab_no_egeria") is not None:
        fields["lab_no_egeria"] = bool(sent["lab_no_egeria"])
    changed = registry.update_filesystem_details(fs.slug, by=requested_by() or "", **fields)
    stored = registry.get_filesystem(fs.slug) or fs
    note = ""
    if changed.get("lab_no_egeria", (False, False))[1]:
        running = _egeria_actions_running(registry, stored.slug)
        if running:
            note = LAB_SET_WHILE_RUNNING.format(what=", ".join(running))
    return {"slug": stored.slug, "description": stored.description, "changed": sorted(changed),
            "reach": rp.as_dict(stored), "note": note, **_provenance_summary(stored)}


# ── Who can read the path, and so who leads the folder survey (Files step 2) ──────────────────────────────────────

@router.get("/{slug}/reach")
def get_filesystem_reach(slug: str) -> dict:
    """The probe's state from the stored rows (no Egeria call): `egeria`, `re_only`, `undecided` or `not_checked`, with
    the one sentence, the date and who leads. "Not checked yet" is its own state, never either outcome."""
    from resource_explorer import file_reach

    registry = ProjectRegistry()
    fs = registry.get_filesystem(slug)
    if not fs:
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    from resource_explorer import reach_provenance

    # The recorded reach ("not recorded" when unset) rides with the probe's state (owner's ruling, POINT 1).
    return {**file_reach.fork_for(registry, fs).as_dict(), "provenance": reach_provenance.as_dict(fs)}


class ReachCheckRequest(BaseModel):
    #: A step of a stage survey: {stage, n, m}. Its activity entry then says "(<Stage> survey, step n of m)". No body
    #: (the card's own Check again) is the same press with no chain.
    chain: dict | None = None


@router.post("/{slug}/reach")
@_logged_press("Check again", outcome=lambda r: f"still verified by the {r.get('checked_date')} survey · kept" if r.get("kept") else str(r.get("sentence") or "checked"))
def check_filesystem_reach(slug: str, req: ReachCheckRequest = ReachCheckRequest()) -> dict:
    """Run the mounted-prefix check now ("Check again": asks Egeria nothing; is the canonical mount under one of the
    container's mounted paths?), record the outcome with the path checked, and return the state the stored rows then
    prove. Needs the same authorisation as the survey run."""
    from resource_explorer import file_reach

    from resource_explorer.web.routes.curate import require_resource_write

    registry = ProjectRegistry()
    if not registry.filesystem_exists(slug):
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    require_resource_write(registry, "filesystem", slug, "start_action")
    return file_reach.probe_filesystem(slug, registry).as_dict()


class StoredKey(BaseModel):
    """A key typed in again. Nothing else is read: the address, bucket and root are the registered ones."""
    access_key_id: str = ""
    secret_access_key: str = ""
    session_token: str = ""


@router.get("/{slug}/stored-key")
def get_filesystem_stored_key(slug: str) -> dict:
    """Whether the caller may type this file system's key in again, why not, and whose key it is when it is another file
    system's. Never the key."""
    from resource_explorer import stored_key

    registry = ProjectRegistry()
    fs = registry.get_filesystem(slug)
    if not fs:
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    return stored_key.offer(registry, fs)


@router.put("/{slug}/stored-key")
def put_filesystem_stored_key(slug: str, req: StoredKey) -> dict:
    """Type an S3 file system's key in again: tried against the registered address first, and stored only if it works."""
    from resource_explorer import stored_key
    from resource_explorer.run_queue import requested_by
    from resource_explorer.web.routes.curate import require_resource_write

    registry = ProjectRegistry()
    fs = registry.get_filesystem(slug)
    if not fs:
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    require_resource_write(registry, "filesystem", slug, "decision")
    try:
        return stored_key.replace_key(registry, fs, req.access_key_id, req.secret_access_key, req.session_token,
                                      by=requested_by() or "")
    except stored_key.Refused as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from None


@router.get("/{slug}/folder-survey")
def get_filesystem_folder_survey(slug: str) -> dict:
    """The newest folder survey, whoever led it, in one shape (file types, counts, the inaccessible files, the walk's
    limits and whether it was capped), with the probe state. Registry-only."""
    from resource_explorer.folder_survey_view import folder_survey_view
    from resource_explorer.survey_memo import SurveyMemo

    registry = ProjectRegistry()
    if not registry.filesystem_exists(slug):
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    # TR-107 P1: the survey rows are read once for this request (survey_memo), not once per caller
    return folder_survey_view(SurveyMemo(registry), slug)


class QueuedPress(BaseModel):
    #: TR-71: queue the press as one run and answer `{status: started, activity_id, run_id}` at once. Absent or false = the
    #: press runs inside the request and answers as it always did.
    queued: bool = False
    #: A step of a stage survey: {stage, n, m}. Its activity entry then says "(<Stage> survey, step n of m)".
    chain: dict | None = None


class ProfileInAChain(QueuedPress):
    """The Profile press as one step of a queued chain (a stage survey, or a step's prerequisite): it waits for Egeria's
    reports, because the next step reads the columns. Built by the queue only; a request body is never one."""


#: The walk's content work a walk press may ask for: "" the default walk (names, sizes and times), "heads" the narrative
#: file heads (Discovery), "hashes" the content hashes within the walk's budget (Assessment).
WALK_CONTENT = ("", "heads", "hashes")


def _content_work(content: str):
    """The ContentWork for a walk press's `content`; None (the default walk) for ""; 422 for anything else."""
    from resource_explorer.surveyors.filesystem import walk_extensions as we

    if content not in WALK_CONTENT:
        raise HTTPException(status_code=422, detail=f"content must be one of: heads, hashes (or none); not {content!r}")
    if content == "heads":
        return we.ContentWork(heads=True)
    if content == "hashes":
        return we.ContentWork(hash=True)
    return None


def _walk_bytes_read(blob, depth: int = 0) -> int | None:
    """The bytes the walk's hashing read (the hashed files' bytes in its `hashing` summary, or `bytes_hashed` in a budget
    record), or None when it did not hash: a metadata-only walk counts no bytes, never 0."""
    if not isinstance(blob, dict) or depth > 3:
        return None
    hashing = blob.get("hashing")
    if isinstance(hashing, dict) and "hashed_bytes" in hashing:
        return None if hashing.get("off") else int(hashing.get("hashed_bytes") or 0)
    if isinstance(blob.get("bytes_hashed"), int):
        return blob["bytes_hashed"]
    for v in blob.values():
        found = _walk_bytes_read(v, depth + 1)
        if found is not None:
            return found
    return None


class FolderSurveyRequest(BaseModel):
    queued: bool = False
    chain: dict | None = None
    #: The walk's content work (WALK_CONTENT). Only where Resource Explorer leads; beside Egeria's survey, Measure beside
    #: takes the same choice.
    content: str = ""
    #: Publish Resource Explorer's walk as a SurveyReport after it runs (only where the probe proves Egeria could not
    #: reach the path). An Egeria-led survey is Egeria's own report and needs no publish.
    publish: bool = False


@router.post("/{slug}/folder-survey")
@_logged_press("Survey", outcome=_folder_survey_words, cost_press="survey")
def run_filesystem_folder_survey(slug: str, req: FolderSurveyRequest = FolderSurveyRequest()) -> dict:
    """The folder survey, led by whoever can read the path. The probe runs first (before each survey) and its stored
    outcome decides: Egeria's Folder Survey is submitted through the native-survey port (it takes minutes: the answer
    is the submitted run, read back by the survey card), or Resource Explorer's walk runs here (names, sizes and times
    only) and is stored, and published when asked. A path nobody could be shown to read is refused with the probe's
    words, never surveyed by guess."""
    from resource_explorer import file_reach
    from resource_explorer import native_survey_run as nsr
    from resource_explorer.run_queue import requested_by
    from resource_explorer.web.routes.curate import require_resource_write

    registry = ProjectRegistry()
    fs = registry.get_filesystem(slug)
    if not fs:
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    require_resource_write(registry, "filesystem", slug, "start_action")
    submitted_by = requested_by()
    content_work = _content_work(req.content)

    fork = file_reach.ensure_checked(slug, registry)
    if req.content and fork.state in (file_reach.EGERIA, file_reach.EXPECTED):
        raise HTTPException(status_code=409, detail=(
            "Egeria's Folder Survey leads this file system: Detail every file reads the "
            f"{'narrative heads' if req.content == 'heads' else 'content hashes'} here."))
    if fork.state in (file_reach.EGERIA, file_reach.EXPECTED):
        from resource_explorer.web.routes.native_surveys import _port, _technology_type

        try:
            with nsr.port_session(_port()) as port:
                run = nsr.submit_native_survey(
                    registry, port, "filesystem", slug, nsr.FOLDER_SURVEY_QN,
                    technology_type=_technology_type("filesystem"), submitted_by=submitted_by)
        except nsr.NativeSurveyBusy as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        except nsr.NativeSurveyCannotRun as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        except nsr.NativeSurveyError as exc:
            raise HTTPException(status_code=502, detail=str(exc))
        return {"led_by": "egeria", "surveyor": file_reach.SURVEYOR_EGERIA, "reach": fork.as_dict(), "run": run}

    if fork.surveyor != file_reach.SURVEYOR_RE:
        raise HTTPException(status_code=409, detail=file_reach.refusal_words(fork, for_egeria_lead=True))

    if req.queued:
        from resource_explorer import filesystem_press

        return filesystem_press.enqueue(registry, slug, "survey", publish=req.publish, content=req.content,
                                        chain=req.chain)     # TR-71: Egeria-led stays as it is (above)

    from resource_explorer.surveyors.filesystem.survey_definition_adapter import _run_filesystem_inventory

    from resource_explorer.surveyors.filesystem.survey_definition_adapter import FolderSurveyNotRunHere

    try:
        out = _run_filesystem_inventory(fs, registry, fork=fork, content_work=content_work)
    except (FileNotFoundError, FolderSurveyNotRunHere) as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    sd = out.get("survey_data") or {}
    from resource_explorer.filesystem_stage_surveys import store_price

    store_price(registry, slug, fork)          # the card's price line is computed here, by the walk, not on its read
    limits = sd.get("walk_limits") or {}
    reach_refresh_error = ""
    try:
        file_reach.record_walk_read(registry, slug, sd.get("surveyed_at") or "")   # the reach line says "checked <today>"
    except Exception as exc:  # noqa: BLE001 -- the walk stands; the reach line keeps its date, and the answer says so
        log.warning("%s: the walk could not refresh the reach line", slug, exc_info=True)
        reach_refresh_error = f"{type(exc).__name__}: {str(exc)[:160]}"
    result: dict = {"reach_refresh_error": reach_refresh_error, "led_by": "resource_explorer", "surveyor": file_reach.SURVEYOR_RE, "reach": fork.as_dict(),
                    "surveyed_at": sd.get("surveyed_at", ""), "total_files": sd.get("total_files"),
                    "capped": bool(limits.get("capped")), "capped_reasons": limits.get("capped_reasons", []),
                    "capped_words": limits.get("capped_words", ""),
                    "rows_kept": (sd.get("walk_extensions") or {}).get("rows_kept"),
                    "persisted": out.get("persisted", False), "published": False, "report_guid": "",
                    "content": req.content, "bytes_read": _walk_bytes_read(sd.get("walk_extensions"))}
    if req.publish:
        result.update(_publish_walk(registry, fs, sd, slug))
    return result


def _publish_walk(registry, fs, sd: dict, slug: str, *, check_reach: bool = True) -> dict:
    """Publish a stored Resource Explorer walk as its own SurveyReport under Egeria's folder-survey annotation types,
    as the signed-in person. Only where the stored probe row proves Egeria could not reach the path (the report says
    so). Returns the publish words to add to an answer; never raises for a refusal (it says why)."""
    from resource_explorer import file_reach
    from resource_explorer.surveyors.survey_definition_executor import NothingToPublish
    from resource_explorer.web.routes.curate import require_resource_write

    require_resource_write(registry, "filesystem", slug, "publish")
    out: dict = {"published": False, "report_guid": ""}
    from resource_explorer.lab_mode import LabNoEgeria, is_lab

    if is_lab(fs):
        out["publish_refused"] = str(LabNoEgeria("survey annotations", fs.slug))
        return out
    try:
        from resource_explorer.egeria_clients import Caller
        from resource_explorer.surveyors.filesystem.egeria_filesystem_surveyor import EgeriaFileSystemSurveyor

        # A walk that stands in for the folder survey is published only where the probe proves Egeria could not reach the
        # path. RE's extensions BESIDE Egeria's own survey (`check_reach=False`) are measures Egeria does not keep, so
        # that proof is not what they wait for.
        refusal = file_reach.refusal_words(file_reach.fork_for(registry, fs), for_egeria_lead=False) if check_reach else ""
        if refusal:
            raise NothingToPublish(f"not published · {refusal}")
        surveyor = EgeriaFileSystemSurveyor(
            platform_url=fs.egeria_url or None, view_server=fs.egeria_server or None, identity=Caller())
        # The measures chosen Publish on Curate's table ride inside this report (the owner's ruling, 2026-10-28), each
        # read back by name; a table that could not be read sends nothing and says so (`state: not_read`).
        from resource_explorer import publish_table

        # The walk this report is of: a layout result of any other walk stays (`layout_result`).
        walk = (sd.get("walk_extensions") or {}).get("run_id") or sd.get("surveyed_at") or ""
        declared = publish_table.annotations_for(registry, slug, "filesystem", walk_run=walk)
        published = surveyor.publish_step_annotations(fs, sd, registry, declared_measures=declared)
        out["declared_measures"] = _record_declared_proofs(registry, slug, published, _publisher())
        from resource_explorer.folder_survey_view import _publish_words

        out.update(report_guid=published.get("report_guid", ""), annotation_count=published.get("annotation_count"),
                   annotations_in_egeria=published.get("annotations_in_egeria"), derived=published.get("derived"),
                   report_reused=bool(published.get("report_reused")), nothing_new=bool(published.get("nothing_new")),
                   added=published.get("added"), **_publish_words(published))
        if out["nothing_new"]:
            out["words"] = NOTHING_NEW_WORDS
    except NothingToPublish as exc:
        out["publish_refused"] = str(exc)
    except PermissionError:
        raise
    except Exception as exc:  # noqa: BLE001 -- the walk stands; the publish failure is said
        from resource_explorer.egeria_clients import refusal as egeria_refusal

        refused = egeria_refusal(exc)
        if refused is not None:
            raise refused from exc
        log.exception("Publishing the folder survey failed for %s", slug)
        out["publish_error"] = str(exc)
    return out


def _publisher() -> str:
    """Who is publishing, for the proof rows: the signed-in person the Egeria call was made as."""
    from resource_explorer.run_queue import requested_by

    return requested_by() or ""


def _record_declared_proofs(registry, slug: str, published: dict, author: str) -> dict:
    """One proof row per chosen measure, from the report's read (`publish_table.record_proofs`), never from the send.
    Returns the words for the answer; a proof that could not be written is said, the publish having happened."""
    from resource_explorer import publish_table

    declared = published.get("declared_measures") or {}
    sent = declared.get("sent") or []
    out: dict = {"state": declared.get("state", ""), "sent": len(sent)}
    if declared.get("state") == "not_read":
        out["words"] = "declared measures not sent · the publish table could not be read"
    if not (sent or declared.get("not_built")):
        return out
    try:
        counts = publish_table.record_proofs(registry, slug, sent, report_guid=published.get("report_guid", ""),
                                             recorded_by=author, entity_type="filesystem")
    except Exception as exc:  # noqa: BLE001 -- the report is in Egeria; the missing proof is said, not hidden
        log.exception("recording the declared-measure proofs of %s failed", slug)
        out["words"] = f"{len(sent)} declared measures sent · their read-back could not be recorded: {exc}"
        return out
    out.update(read_back=counts["read_back"], words=publish_table.step_words(counts, declared.get("not_built")))
    return out


class WalkExtensionsRequest(BaseModel):
    queued: bool = False
    chain: dict | None = None
    #: "heads" (the default here: Measure beside is Discovery's press) or "hashes" (the Assessment hash pass beside
    #: Egeria's survey).
    content: str = "heads"
    #: Publish the extensions as a SurveyReport of Resource Explorer's own after they are measured.
    publish: bool = False


@router.post("/{slug}/walk-extensions")
@_logged_press("Detail every file", outcome=lambda r: f"measured {r.get('files')} files · {r.get('run_id', '')[:10]}",
               cost_press="measure")
def run_filesystem_walk_extensions(slug: str, req: WalkExtensionsRequest = WalkExtensionsRequest()) -> dict:
    """Resource Explorer's measures BESIDE an Egeria-led folder survey (Files build step 1): per-folder bytes and depth,
    owner, group and mode, content hashes under a size limit, and the folders' README-type narratives, with the per-file rows
    kept for this run. Only for a file system Egeria's Folder Survey leads; where Resource Explorer leads, the folder-survey
    press already measures all of this in the same walk (409 says so). Writes nothing into the path."""
    from resource_explorer import file_reach
    from resource_explorer.folder_survey_view import _egeria_candidate
    from resource_explorer.surveyors.filesystem import walk_extensions as we
    from resource_explorer.web.routes.curate import require_resource_write

    registry = ProjectRegistry()
    fs = registry.get_filesystem(slug)
    if not fs:
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    require_resource_write(registry, "filesystem", slug, "start_action")
    if not req.content:
        raise HTTPException(status_code=422, detail="content must be one of: heads, hashes")
    content_work = _content_work(req.content)
    fork = file_reach.ensure_checked(slug, registry)
    if fork.state not in (file_reach.EGERIA, file_reach.EXPECTED):
        if fork.surveyor == file_reach.SURVEYOR_RE:
            why = "Resource Explorer leads this file system's folder survey, and it already measures these. Press Detail every file on Scouting."
        else:
            why = file_reach.refusal_words(fork, for_egeria_lead=True)
        raise HTTPException(status_code=409, detail=why)
    if req.queued:
        from resource_explorer import filesystem_press

        return filesystem_press.enqueue(registry, slug, "measure", publish=req.publish, content=req.content,
                                        chain=req.chain)     # TR-71
    egeria = _egeria_candidate(registry, slug) or {}
    guid = egeria.get("report_guid", "") if not egeria.get("none") else ""
    try:
        # Measure beside is the Discovery press (T71-3a): it reads the narrative heads. Asked for "hashes", it is the
        # Assessment hash pass beside Egeria's survey (no heads).
        out = we.run_alongside_egeria(fs, registry, egeria_report_guid=guid, content_work=content_work)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    ext = out["walk_extensions"]
    result: dict = {"led_by": "egeria", "surveyor": file_reach.SURVEYOR_RE, "surveyed_at": out["surveyed_at"],
                    "run_id": ext["run_id"], "files": ext["files"], "capped": bool(out["walk_limits"].get("capped")),
                    "capped_words": ext.get("capped_words", ""), "rows_kept": ext.get("rows_kept"),
                    "beside_egeria_report": guid, "published": False, "report_guid": "",
                    "content": req.content, "bytes_read": _walk_bytes_read(ext)}
    from resource_explorer.filesystem_stage_surveys import store_price

    store_price(registry, slug, fork)
    if req.publish:
        result.update(_publish_walk(registry, fs, out, slug, check_reach=False))
    return result


@router.post("/{slug}/walk-extensions/publish")
@decision_log.route("publish", "publish", entity_type="filesystem", stage="analysis")
@_logged_press("Publish measures", publish=True, outcome=_published_words)
def publish_filesystem_walk_extensions(slug: str) -> dict:
    """Publish the newest stored beside-Egeria extensions run (nothing is walked again). 409 when there is none."""
    registry = ProjectRegistry()
    fs = registry.get_filesystem(slug)
    if not fs:
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    from resource_explorer import file_reach

    _refuse_lab(fs, "measures")
    newest = _stored_measures(registry, slug, beside_egeria=True)
    if newest is None:
        raise HTTPException(status_code=409, detail="No Resource Explorer extensions run to publish. Run it first.")
    # Who leads NOW: if Resource Explorer leads, its own folder survey carries these measures; this beside-Egeria run is stale.
    fork = file_reach.ensure_checked(slug, registry)
    if fork.state not in (file_reach.EGERIA, file_reach.EXPECTED) and fork.surveyor == file_reach.SURVEYOR_RE:
        raise HTTPException(status_code=409, detail="Resource Explorer now leads this file system's folder survey, "
                            "so these beside-Egeria measures are out of date. Run the survey and publish that.")
    # No 409 for a run already published (C3): the publish is resumable. It reads this run's report by name, adds only
    # what is chosen and not on it yet, and says "already published · nothing new to send" when there is none.
    return _publish_walk(registry, fs, newest["survey_data"], slug, check_reach=False)


@router.post("/{slug}/folder-survey/publish")
@decision_log.route("publish", "publish", entity_type="filesystem", stage="discovery")
@_logged_press("Publish survey", publish=True, outcome=_published_words)
def publish_filesystem_folder_survey(slug: str) -> dict:
    """Publish the newest stored Resource Explorer walk (nothing is walked again). 409 when there is none."""
    registry = ProjectRegistry()
    fs = registry.get_filesystem(slug)
    if not fs:
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    _refuse_lab(fs, "walk")
    newest = _stored_measures(registry, slug, beside_egeria=False)
    if newest is None:
        raise HTTPException(status_code=409, detail="Nothing to publish yet. Detail every file first.")
    return _publish_walk(registry, fs, newest["survey_data"], slug)


# ── Curate's review of a file system's proposals (C3): verdicts on folder descriptions and data-class matches ────────

class ReviewVerdictBody(BaseModel):
    kind: str
    key: str
    verdict: str


@router.get("/{slug}/review")
def get_filesystem_review(slug: str) -> dict:
    """The proposals Curate reviews, each with its signed verdict (`fs_review.build_review`). RE's own rows: no Egeria call."""
    from resource_explorer import fs_review
    from resource_explorer.survey_memo import SurveyMemo

    registry = ProjectRegistry()
    if not registry.filesystem_exists(slug):
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    # TR-107 P1: the survey rows are read once for this request (survey_memo)
    return fs_review.build_review(SurveyMemo(registry), slug)


@router.put("/{slug}/review/verdict")
@decision_log.route("proposal", lambda kw: decision_log.verdict_action(kw["body"].verdict),
                    entity_type="filesystem", stage="review", choice=lambda kw, r: decision_log.body_of(kw))
def put_filesystem_review_verdict(slug: str, body: ReviewVerdictBody, request: Request) -> dict:
    """One signed confirm or reject on one proposal. Nothing leaves Resource Explorer."""
    from resource_explorer import fs_review
    from resource_explorer.web.routes.catalogue_scope import _require_author
    from resource_explorer.web.routes.curate import require_resource_write

    author = _require_author(request, "confirm or reject a proposal")
    registry = ProjectRegistry()
    if not registry.filesystem_exists(slug):
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    require_resource_write(registry, "filesystem", slug, "decision")
    try:
        return fs_review.save_verdict(registry, slug, kind=body.kind, key=body.key, verdict=body.verdict, author=author)
    except fs_review.ReviewRefused as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _file_surveyor(fs):
    """The file system's Egeria surveyor, as the signed-in person."""
    from resource_explorer.egeria_clients import Caller
    from resource_explorer.surveyors.filesystem.egeria_filesystem_surveyor import EgeriaFileSystemSurveyor

    return EgeriaFileSystemSurveyor(platform_url=fs.egeria_url or None, view_server=fs.egeria_server or None, identity=Caller())


def _send_data_classes(registry, fs, run: str, confirmed: list[dict]) -> dict:
    """The confirmed data-class matches, written as the signed-in person: the one Publish and the route below."""
    return _file_surveyor(fs).publish_confirmed_data_classes(fs, run, confirmed, registry)


@router.post("/{slug}/review/publish-data-classes")
@decision_log.route("publish", "publish", entity_type="filesystem", stage="review")
@_logged_press("Publish data classes", publish=True,
               outcome=lambda r: (NOTHING_NEW_WORDS if r.get("nothing_new") else f"published {r.get('sent')} confirmed data-class matches"))
def publish_filesystem_data_classes(slug: str) -> dict:
    """Publish the data-class matches a person confirmed, one DataClassAnnotation each (`publish_confirmed_data_classes`)."""
    from resource_explorer import fs_review
    from resource_explorer.web.routes.curate import require_resource_write

    registry = ProjectRegistry()
    fs = registry.get_filesystem(slug)
    if not fs:
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    require_resource_write(registry, "filesystem", slug, "publish")
    _refuse_lab(fs, "data classes")
    run, confirmed = fs_review.confirmed_classes(registry, slug)
    if not confirmed:
        raise HTTPException(status_code=409, detail="No data-class match is confirmed on the newest run. Confirm one on Curate first.")
    if not fs.egeria_asset_guid:      # TR-128(c): a conflict the person can resolve, not a server fault (was a 502)
        raise HTTPException(status_code=409, detail="publish the file system to Egeria first")
    from resource_explorer.egeria_clients import refusal as egeria_refusal

    try:
        proof = _send_data_classes(registry, fs, run, confirmed)
    except PermissionError:
        raise
    except Exception as exc:  # noqa: BLE001 -- the verdicts stand; the publish failure is said
        refused = egeria_refusal(exc)
        if refused is not None:
            raise refused from exc
        log.exception("Publishing the confirmed data classes failed for %s", slug)
        raise HTTPException(status_code=502, detail=f"not published · {exc}")
    return proof


@router.post("/{slug}/walk-extensions/publish-fingerprints")
@decision_log.route("publish", "publish", entity_type="filesystem", stage="analysis")
@_logged_press("Publish fingerprints", publish=True,
               outcome=lambda r: NOTHING_NEW_WORDS if r.get("nothing_new") else r.get("words", ""),
               cost_press="fingerprints")
def publish_filesystem_fingerprints(slug: str, req: QueuedPress = QueuedPress()) -> dict:
    """Publish the newest walk's SHA-256 hashes of catalogued data files, one FingerprintAnnotation each, at most
    `walk_fingerprints.MAX_PER_PRESS` per press (`EgeriaFileSystemSurveyor.publish_fingerprints`). Its Egeria look-ups are
    bounded to the files this press will create; the rest are counted "not looked at this press". Queued as the other
    presses are (`queued: true`), in the person's own Egeria session."""
    from resource_explorer.web.routes.curate import require_resource_write

    registry = ProjectRegistry()
    fs = registry.get_filesystem(slug)
    if not fs:
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    require_resource_write(registry, "filesystem", slug, "publish")
    _refuse_lab(fs, "fingerprints")
    if not registry.list_filesystem_walk_runs(slug):
        raise HTTPException(status_code=409, detail="No per-file hashes are kept yet. Run Content hashes on Assessment first.")
    if not fs.egeria_asset_guid:
        raise HTTPException(status_code=409, detail="publish the file system to Egeria first")
    if req.queued:
        from resource_explorer import filesystem_press

        queued = filesystem_press.enqueue(registry, slug, "fingerprints", chain=req.chain)   # None = cannot hold the session here
        if queued is not None:
            return queued
    from resource_explorer.egeria_clients import Caller
    from resource_explorer.egeria_clients import refusal as egeria_refusal
    from resource_explorer.surveyors.filesystem.egeria_filesystem_surveyor import EgeriaFileSystemSurveyor

    surveyor = EgeriaFileSystemSurveyor(platform_url=fs.egeria_url or None, view_server=fs.egeria_server or None,
                                        identity=Caller())
    try:
        return surveyor.publish_fingerprints(fs, registry)
    except PermissionError:
        raise
    except Exception as exc:  # noqa: BLE001 -- the hashes stay in Resource Explorer; the publish failure is said
        refused = egeria_refusal(exc)
        if refused is not None:
            raise refused from exc
        log.exception("Publishing the fingerprints failed for %s", slug)
        raise HTTPException(status_code=502, detail=f"not published · {exc}")


# ── TR-87: "Request action" on a file-system finding (a person's press; nothing files one by itself) ────────────────

class FindingRequestBody(BaseModel):
    step: str = ""
    finding: str = ""
    run_id: str = ""


def _request_action_words(r: dict) -> str:
    return "already requested · nothing new" if r.get("nothing_new") else f"requested · RFA {str(r.get('annotation_guid') or '')[:8]}"


def _local_rfa_row_exists(registry: ProjectRegistry, slug: str, key: str) -> bool:
    """Whether a local RFA row for this finding key is already in the Activity log (deduped by key, never by summary)."""
    return registry.rfa_row_exists_for_finding_key(slug, key)


# ── The layout profiles a file system's owner chose (F1 step 2, stage A) ───────────────────────────────────────────

class LayoutProfilesBody(BaseModel):
    profile_ids: list[str]


@router.get("/{slug}/layout-profiles")
def get_filesystem_layout_profiles(slug: str, request: Request) -> dict:
    """The profiles available (trellis-layout's shipped ones and the install's own, each with `source`, `ok` and its
    `reason` when it does not load), the state of the install's own profiles folder in words (`profiles_dir`), and the ones
    chosen for this file system. RE's own rows and settings: no Egeria call. Only an admin reads the folder's host path
    (W2b part 5, G-6: `layout_profile_choice.for_viewer`)."""
    from resource_explorer import layout_profile_choice as lpc
    from resource_explorer.config import get_config
    from resource_explorer.web.admin_auth import is_admin_request

    registry = ProjectRegistry()
    if not registry.filesystem_exists(slug):
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    state = lpc.profiles_dir_state()
    state, available = lpc.for_viewer(state, lpc.available_profiles(state["path"]),
                                      admin=is_admin_request(request, get_config().feedback))
    return {"slug": slug, "chosen": lpc.chosen(registry, slug), "available": available,
            "profiles_dir": state, "changed_at": lpc.last_change(registry, slug), "browse_url": _all_layouts_url()}


def _all_layouts_url() -> str:
    """The Portal's list of every layout; "" when nobody set EGERIA_PORTAL_URL: its default is this machine's own address,
    a dead link for anyone on another one."""
    from resource_explorer.config import get_config

    egeria = get_config().egeria
    if "portal_url" not in egeria.model_fields_set or not egeria.portal_url:
        return ""
    return f"{egeria.portal_url.rstrip('/')}/tech-catalog?view=layouts#data-assets"


@router.get("/{slug}/layout-drift")
def get_filesystem_layout_drift(slug: str) -> dict:
    """Drift between the two newest layout conformance checks kept for this file system (RE layout L3): per profile of
    the newest check, new, resolved, unchanged and changed findings (lists capped, secret-looking names withheld), or in
    words why it is not compared. RE's own rows: no Egeria call, no file of the tree opened."""
    from resource_explorer import layout_drift

    registry = ProjectRegistry()
    if not registry.filesystem_exists(slug):
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    return layout_drift.compare(registry, slug)


@router.get("/{slug}/layout-units")
def get_filesystem_layout_units(slug: str, limit: int | None = Query(default=None, ge=0)) -> dict:
    """The units (campaigns, design points, packages) the newest kept layout check recognised, per profile, with the
    walk they came from; or in words why there are none to list. Every unit unless `limit` is given (`more` counts the
    rest); secret-looking names withheld. RE's own rows: no Egeria call, no file of the tree opened."""
    from resource_explorer import layout_units

    registry = ProjectRegistry()
    if not registry.filesystem_exists(slug):
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    return layout_units.units_of(registry, slug, limit)


@router.put("/{slug}/layout-profiles")
def put_filesystem_layout_profiles(slug: str, body: LayoutProfilesBody, request: Request) -> dict:
    """Replace the chosen set (an empty list clears it). Signed out is 401, then an unknown file system 404, then no write
    permission 403, then the ids are validated against the list as it is now: an unknown id (or a composed one), or one
    whose profile does not load, is a 400 that lists every id that can be chosen and every one that cannot, with its reason;
    nothing is stored. Nothing leaves Resource Explorer."""
    from resource_explorer import layout_profile_choice as lpc
    from resource_explorer.web.routes.catalogue_scope import _require_author
    from resource_explorer.web.routes.curate import require_resource_write

    author = _require_author(request, "choose layout profiles")
    registry = ProjectRegistry()
    if not registry.filesystem_exists(slug):
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    require_resource_write(registry, "filesystem", slug, "decision")
    try:
        saved = lpc.save(registry, slug, body.profile_ids, author=author)
    except lpc.ChoiceRefused as exc:
        if exc.kind in ("unknown_profile_ids", "unavailable_profile_ids"):
            listed = lpc.available_profiles()
            bare = lpc.without_folders
            raise HTTPException(status_code=400, detail={
                "error": exc.kind, "message": bare(str(exc)), "unknown": exc.unknown,
                "reasons": {k: bare(v) for k, v in exc.reasons.items()},
                "available": sorted({p["id"] for p in listed if p["ok"]}),
                "unavailable": [{"id": p["id"], "source": p["source"], "reason": bare(p["reason"])} for p in listed if not p["ok"]]}) from exc
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"slug": slug, **saved}


# ── Publish a chosen layout profile to Egeria and bind the root folder to it (RE layout L4) ────────────────────────

class LayoutPublishBody(BaseModel):
    profile_id: str
    mode: str = "advisory"
    #: Queue the publish as one run in the person's session (the card always does); false runs it in the request.
    queued: bool = False


class LayoutWithdrawBody(BaseModel):
    profile_id: str


#: Said before the press, beside a layout that Resource Explorer found does not start at this folder.
LAYOUT_NOT_HERE_WARNING = ("Resource Explorer's newest check found that this layout doesn't start at this folder. Egeria would "
                           "check it from the same folder, so its result would not be useful.")


#: Before the reach's own words, where a folder is in Egeria but nothing shows that Egeria can read it.
LAYOUT_REACH_NOT_SHOWN = ("A layout rule is only useful where Egeria can survey the folder, and Resource Explorer can't show that "
                          "it can read this one: {why}")


def _layout_publish_blocked(registry: ProjectRegistry, fs) -> str:
    """Why a layout rule cannot be published for this file system, or '': what linking folders is refused for, and any
    reach that does not show Egeria reading the folder (nobody can, undecided, not checked, a bucket that cannot be
    reached), even where Egeria holds the root folder: the rule would sit there and never be checked."""
    from resource_explorer import file_reach

    blocked = _folder_links_blocked(registry, fs)
    if blocked:
        return blocked
    why = file_reach.refusal_words(file_reach.fork_for(registry, fs), for_egeria_lead=True)
    return LAYOUT_REACH_NOT_SHOWN.format(why=why) if why else ""


def _layout_withdraw_blocked(registry: ProjectRegistry, fs) -> str:
    """Why a layout cannot be withdrawn here, or ''. Never the reach: a rule must come off after Egeria loses the folder."""
    from resource_explorer.lab_mode import LAB_WORDS, is_lab
    from resource_explorer.native_survey_run import FS_NEEDS_ROOT_ASSET

    if is_lab(fs, registry):
        return LAB_WORDS
    return "" if (getattr(fs, "egeria_asset_guid", "") or "").strip() else FS_NEEDS_ROOT_ASSET


def _folder_links_blocked(registry: ProjectRegistry, fs) -> str:
    """Why this folder has nothing for Egeria's folder survey to check, in #1219's words, or '': Lab, a reach that
    Resource Explorer leads, or no root folder in Egeria."""
    from resource_explorer import file_reach
    from resource_explorer.lab_mode import LAB_WORDS, is_lab
    from resource_explorer.native_survey_run import FS_NEEDS_ROOT_ASSET, folder_survey_re_led_words

    if is_lab(fs, registry):
        return f"{LAB_WORDS} · a layout is not published for Egeria to check"
    re_led = folder_survey_re_led_words(file_reach.fork_for(registry, fs))
    if re_led:
        return re_led
    if not (getattr(fs, "egeria_asset_guid", "") or "").strip():
        return FS_NEEDS_ROOT_ASSET
    return ""


def _layout_folder_zones(folder_guid: str, reader=None) -> list[str]:
    """The root folder's zones as Egeria holds them (`zone_access`); raises AccessUnreadable when they cannot be read,
    never "no zones"."""
    from resource_explorer.zone_access import EgeriaAccessReader

    return list((reader or EgeriaAccessReader()).element(folder_guid).zones or [])


@router.get("/{slug}/layout-publish")
def get_filesystem_layout_publish(slug: str) -> dict:
    """Per chosen profile: whether it can be published, what Egeria will not check (`not_carried`), the names that
    would be written and their zones, and its state in Egeria (not published, published with mode, when and by whom,
    withdrawn, two rules, not publishable). `warning` when Resource Explorer's newest check found that the layout does
    not start at this folder: Egeria would check it from the same place. It never blocks. Reads Egeria; writes nothing."""
    from resource_explorer import layout_drift
    from resource_explorer import layout_profile_choice as lpc
    from resource_explorer import layout_publish as lp

    registry = ProjectRegistry()
    if not registry.filesystem_exists(slug):
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    fs = registry.get_filesystem(slug)
    blocked = _layout_publish_blocked(registry, fs)
    # Read even when Publish is blocked: a rule already there can still be withdrawn, so the card must show it.
    folder_guid = "" if _layout_withdraw_blocked(registry, fs) else (fs.egeria_asset_guid or "").strip()
    preps = [lp.prepare(pid) for pid in lpc.chosen(registry, slug)]
    gateway, folder_zones, read_error = None, None, ""
    if folder_guid and any(p.can_publish for p in preps):
        try:
            gateway = lp.egeria_gateway()
            folder_zones = _layout_folder_zones(folder_guid)
        except Exception as exc:  # noqa: BLE001 - said on every row, never "not published"
            read_error = f"Egeria could not be read ({type(exc).__name__}: {' '.join(str(exc).split())[:200]})"
    spec_model = None              # whether this Egeria has folder layout specifications (0583): the names "will write" shows
    if gateway is not None:
        try:
            spec_model = gateway.has_specification()
        except lp.LayoutGatewayError:
            spec_model = None
    records = lp.last_records(registry, slug)
    elsewhere = layout_drift.not_here(registry, slug)
    rows = []
    for p in preps:
        if read_error and p.can_publish:
            row = {"profile_id": p.profile_id, "version": p.version, "state": lp.UNREADABLE, "words": read_error,
                   "not_carried": lp.will_not_check(p, spec_model), "segments": p.segment_count()}
        else:
            row = lp.profile_state(p, folder_guid=folder_guid, gateway=gateway, record=records.get(p.profile_id))
        if not blocked and p.can_publish and row.get("state") != lp.NOT_PUBLISHABLE:
            if p.state == lp.PUBLISHABLE and not (spec_model and p.specification_publishable):
                row["will_write"] = {
                    "layout": p.layout_qn, "segments": p.segment_count(), "layout_zones": p.profile_zones,
                    "rules": {m: p.rule_qn(m, folder_zones or []) for m in lp.MODES} if folder_zones is not None else {},
                    "rule_zones": folder_zones}
            else:   # a folder layout specification is what is written (0583): its names, not the old template's
                row["will_write"] = {
                    "layout": p.specification_qn, "segments": len(p.specification.segments),
                    "layout_zones": p.profile_zones,
                    "rules": ({m: lp.specification_rule_qualified_name(p.profile_id, p.version, m, folder_zones or [])
                               for m in lp.MODES} if folder_zones is not None else {}),
                    "rule_zones": folder_zones}
            if p.profile_id in elsewhere:
                row["warning"] = LAYOUT_NOT_HERE_WARNING
        rows.append(row)
    return {"slug": slug, "blocked": blocked, "folder_guid": folder_guid, "folder_zones": folder_zones,
            "modes": list(lp.MODES), "default_mode": lp.DEFAULT_MODE, "profiles": rows}


def _layout_publish_words(r: dict) -> tuple[str, str]:
    return ("ok" if r.get("state") == "published" else "error"), str(r.get("words") or "")[:200]


def _layout_publish_checked(registry: ProjectRegistry, slug: str, body: LayoutPublishBody, author: str):
    """Every refusal of a layout publish, before anything is written; the same checks when the press is made and
    again when its queued run starts. Answers (prep, folder_guid, folder_zones)."""
    from resource_explorer import layout_profile_choice as lpc
    from resource_explorer import layout_publish as lp
    from resource_explorer.web.routes.curate import require_resource_write
    from resource_explorer.zone_access import AccessUnreadable, EgeriaAccessReader

    if not registry.filesystem_exists(slug):
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    require_resource_write(registry, "filesystem", slug, "decision")
    fs = registry.get_filesystem(slug)
    blocked = _layout_publish_blocked(registry, fs)
    if blocked:
        raise HTTPException(status_code=409, detail=blocked)
    if body.profile_id not in lpc.chosen(registry, slug):
        raise HTTPException(status_code=400, detail=f"{body.profile_id} is not a chosen layout profile of {slug}")
    if body.mode not in lp.MODES:
        raise HTTPException(status_code=400, detail=f"mode must be one of {', '.join(lp.MODES)}")
    prep = lp.prepare(body.profile_id)
    refused = HTTPException(status_code=422, detail={"state": lp.NOT_PUBLISHABLE, "kind": prep.state,
                                                     "words": prep.reason, "not_carried": prep.not_carried_words()})
    if not prep.can_publish:
        raise refused
    if prep.state != lp.PUBLISHABLE:
        # Only a folder layout specification can say it: refused here on an Egeria without 0583, as before. An Egeria
        # that cannot say which model it has goes on to the press, which sends nothing and says so.
        try:
            model = lp.egeria_gateway().has_specification()
        except lp.LayoutGatewayError:
            model = None
        if model is False:
            raise refused
    folder_guid = fs.egeria_asset_guid.strip()
    reader = EgeriaAccessReader()
    try:
        folder_zones = _layout_folder_zones(folder_guid, reader)
    except AccessUnreadable as exc:
        raise HTTPException(status_code=409, detail=f"the folder's zones could not be read ({exc}); nothing was written") from exc
    for zones, what in ((prep.profile_zones, f"the layout of {prep.profile_id}"),
                        (folder_zones, "the folder's layout-standard rule")):
        refused = lp.zone_refusal(author, zones, what=what, control_for=reader.control,
                                  account_for=lambda: reader.account(author))
        if refused:
            raise HTTPException(status_code=403, detail=refused)
    return prep, folder_guid, folder_zones


def _layout_publish_run(registry: ProjectRegistry, slug: str, body: LayoutPublishBody, author: str,
                        progress=None) -> dict:
    from resource_explorer import layout_publish as lp

    prep, folder_guid, folder_zones = _layout_publish_checked(registry, slug, body, author)
    try:
        out = lp.publish(prep, mode=body.mode, folder_guid=folder_guid, folder_zones=folder_zones,
                         gateway=lp.egeria_gateway(), progress=progress)
    except lp.Busy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if out.state == lp.PUBLISHED:
        lp.record(registry, slug, prep.profile_id, lp.RECORD_PUBLISHED, author=author)
    return {"slug": slug, **out.as_dict()}


@router.post("/{slug}/layout-publish")
@decision_log.route("publish", "publish", entity_type="filesystem", stage="layout")
@_logged_press("Publish layout to Egeria", publish=True, outcome=_layout_publish_words)
def publish_filesystem_layout(slug: str, body: LayoutPublishBody, request: Request) -> dict:
    """WRITES TO EGERIA, on the person's press only: the profile's layout (shared), the layout-standard rule for this
    mode and the folder's zones, ImplementedBy, and the root folder's GovernedBy, each found before it is created (a
    second press creates nothing). Signed out 401, unknown 404, no write permission 403; then 409 when publishing cannot
    help (#1219's refusal) or a press of this profile is running, 400 for a profile that is not chosen or a mode that is
    not one, 422 for a profile that cannot be published (with why), 403 when a zone would hide what is written, the
    person could not see it, or Egeria would add the person's default zones (nothing is created). A press that stops
    part way answers its state, "partly published", and which parts exist.

    `queued: true` (the card's press): every check above runs now, then the publish is ONE queued run in the person's
    own Egeria session (a large profile is hundreds of Egeria calls), answering `{status: started, activity_id}`; its
    activity row says how far it has got. Where this process cannot hold the session it runs here, as before."""
    from resource_explorer.web.routes.catalogue_scope import _require_author

    author = _require_author(request, "publish a layout to Egeria")
    registry = ProjectRegistry()
    if body.queued:
        from resource_explorer import filesystem_press

        _layout_publish_checked(registry, slug, body, author)
        queued = filesystem_press.enqueue(registry, slug, "layout-publish",
                                          extra={"profile_id": body.profile_id, "mode": body.mode})
        if queued is not None:
            return queued
    return _layout_publish_run(registry, slug, body, author)


def queued_layout_publish(slug: str, req: LayoutPublishBody) -> dict:
    """The queued run of a layout publish (`filesystem_press.run`), as the person who pressed, inside their held
    session: the checks again (anything may have changed since the press), then the publish, its progress said on
    the run's activity row."""
    from resource_explorer import filesystem_press
    from resource_explorer.run_queue import requested_by

    return _layout_publish_run(ProjectRegistry(), slug, req, requested_by(), progress=filesystem_press.say_progress)


queued_layout_publish.press_meta = ("Publish layout to Egeria", _layout_publish_words, True)


# ── Link nested folders in Egeria, so a survey of the outer one also checks the inner one ─────────────────────────

class FolderLinkStep(BaseModel):
    kind: str
    path: str
    parent: str = ""
    #: For an entry that is already in Egeria and will be used: which one.
    guid: str = ""
    name: str = ""


class FolderLinksBody(BaseModel):
    #: The list the person was shown (`GET /folder-links/plan`) and agreed to. Anything else needed by now adds nothing.
    steps: list[FolderLinkStep]


#: Said with the list, before the press: Egeria never shows a person what they may not see.
FOLDER_LINKS_HIDDEN_NOTE = ("Egeria shows you only what you may see. An entry for one of these folders that someone else made and "
                            "you can't see would not appear here, and neither would a link from one of them to a folder you can't see.")


@router.get("/{slug}/folder-links")
def get_filesystem_folder_links(slug: str) -> dict:
    """How this file system's folder stands to the registered folder it is inside (`inside`), to the registered ones
    inside it (`nested`), and which of those with a layout Egeria's newest survey of it checked (`survey`). Local
    folders only. A folder this person cannot see in Egeria is not named. Reads Egeria; writes nothing."""
    from resource_explorer import folder_links as fl
    from resource_explorer.folder_survey_view import newest_egeria_report

    registry = ProjectRegistry()
    if not registry.filesystem_exists(slug):
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    fs = registry.get_filesystem(slug)
    out = {"slug": slug, "checked_kind": fl.is_local(fs), "blocked": "", "inside": None, "nested": [], "survey": None}
    if not out["checked_kind"]:
        return out
    outer, nested = fl.neighbours(registry, fs)
    if outer is None and not nested:
        return out
    out["blocked"] = _folder_links_blocked(registry, fs)
    if out["blocked"]:
        return out
    try:
        gateway = fl.egeria_gateway()
    except Exception as exc:  # said, never "not linked"
        raise HTTPException(status_code=502, detail=f"The links couldn't be read: Egeria could not be reached "
                                                    f"({type(exc).__name__})") from exc

    def row(inner, outer_, other) -> dict:
        state = fl.pair_state(inner, outer_, gateway, seen_from=fs)
        named = state.state not in (fl.HIDDEN, fl.UNREADABLE)
        return {**state.as_dict(), **({"slug": other.slug, "name": other.display_name or other.slug} if named else {}),
                "link_slug": inner.slug if state.state == fl.NOT_LINKED else ""}

    out["inside"] = row(fs, outer, outer) if outer is not None else None
    out["nested"] = [row(inner, fs, inner) for inner in nested]
    if nested:
        report = newest_egeria_report(registry, slug)
        try:
            out["survey"] = ({"at": report["at"], **fl.nested_checks(registry, fs, gateway, report["report_guid"])}
                             if report else {"at": "", "folders": [], "hidden": 0})
        except fl.FolderGatewayError as exc:
            out["survey"] = {"at": report["at"], "folders": [], "hidden": 0, "error": f"Egeria's results couldn't be read: {exc}"}
    return out


def _folder_links_checked(registry: ProjectRegistry, slug: str, author: str):
    """Every refusal of linking this file system's folder to the one it is inside, before anything is written:
    (inner, outer, paths, gateway, plan, the inner folder's zones). The same right as publishing a layout, on both."""
    from resource_explorer import folder_links as fl
    from resource_explorer import layout_publish as lp
    from resource_explorer.web.routes.curate import require_resource_write
    from resource_explorer.zone_access import AccessUnreadable, EgeriaAccessReader

    if not registry.filesystem_exists(slug):
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    require_resource_write(registry, "filesystem", slug, "decision")
    inner = registry.get_filesystem(slug)
    blocked = _folder_links_blocked(registry, inner)
    if blocked:
        raise HTTPException(status_code=409, detail=blocked)
    outer, _ = fl.neighbours(registry, inner)
    if outer is None:
        raise HTTPException(status_code=409, detail="This folder is not inside another registered folder.")
    gateway = fl.egeria_gateway()
    state = fl.pair_state(inner, outer, gateway)
    if state.state in (fl.HIDDEN, fl.UNREADABLE, fl.NOT_KNOWN, fl.NOT_IN_EGERIA):
        raise HTTPException(status_code=409, detail=state.words)      # before the outer folder's own checks, which name it
    require_resource_write(registry, "filesystem", outer.slug, "decision")
    blocked = _folder_links_blocked(registry, outer)
    if blocked:
        raise HTTPException(status_code=409, detail=blocked)
    paths = fl.levels(inner, outer)
    plan = fl.plan(inner.egeria_asset_guid.strip(), outer.egeria_asset_guid.strip(), paths, gateway, known=fl.known_entries(registry),
                   elsewhere=fl.registered_elsewhere(registry, inner))
    if plan.refused:
        raise HTTPException(status_code=409, detail=plan.refused)
    zones: list[str] = []
    if any(s.kind == "entry" for s in plan.steps):
        reader = EgeriaAccessReader()
        try:
            zones = _layout_folder_zones(inner.egeria_asset_guid.strip(), reader)
        except AccessUnreadable as exc:
            raise HTTPException(status_code=409, detail=f"the folder's zones could not be read ({exc}); nothing was written") from exc
        refused = lp.zone_refusal(author, zones, what="an entry for a folder in between", control_for=reader.control,
                                  account_for=lambda: reader.account(author))
        if refused:
            raise HTTPException(status_code=403, detail=refused)
    return inner, outer, paths, gateway, plan, zones


@router.get("/{slug}/folder-links/plan")
def get_filesystem_folder_links_plan(slug: str, request: Request) -> dict:
    """Exactly what linking this folder to the one it is inside would add to Egeria, for the person to agree to: each
    entry for a folder in between, with its zones, and each link. The same refusals as the press. Writes nothing."""
    from resource_explorer.web.routes.catalogue_scope import _require_author

    inner, outer, _, _, plan, zones = _folder_links_checked(ProjectRegistry(), slug, _require_author(request, "link folders in Egeria"))
    return {"slug": slug, "inner": inner.display_name or inner.slug, "outer": outer.display_name or outer.slug,
            "zones": zones, "note": FOLDER_LINKS_HIDDEN_NOTE, **plan.as_dict()}


@router.post("/{slug}/folder-links")
@decision_log.route("publish", "publish", entity_type="filesystem", stage="layout")
@_logged_press("Link folders in Egeria", publish=True,
               outcome=lambda r: ("ok" if r.get("state") == "done" else "error", str(r.get("words") or "")[:200]))
def link_filesystem_folders(slug: str, body: FolderLinksBody, request: Request) -> dict:
    """WRITES TO EGERIA, on the person's press only: links this file system's folder to the registered folder it is
    inside, one FolderHierarchy link per level, making an entry for a folder in between that has none. Only what the
    person agreed to (`steps`); each thing is found before it is made and read back after. Signed out 401, unknown 404, no
    write permission on either file system 403; 409 when the folders can't be linked (with why) or a press is running.
    A press that stops part way answers "stopped" and says what exists; pressing again goes on from there."""
    from resource_explorer import folder_links as fl
    from resource_explorer.web.routes.catalogue_scope import _require_author

    author = _require_author(request, "link folders in Egeria")
    registry = ProjectRegistry()
    inner, outer, paths, gateway, plan, zones = _folder_links_checked(registry, slug, author)
    agreed = {fl.Step(**s.model_dump()) for s in body.steps}

    def made(step: dict) -> None:
        registry.append_resource_scope_events("filesystem", slug, author=author, events=[
            {"locator": step["path"], "kind": fl.RECORD_KIND, "choice": step["kind"], "action": "set",
             "reason": step["guid"] or f"inside {step['parent']}"}])

    try:
        out = fl.link(inner.egeria_asset_guid.strip(), outer.egeria_asset_guid.strip(), paths, gateway,
                      # Only what was both agreed to and covered by the zone check just made.
                      agreed=[s for s in plan.steps if s in agreed], zones=zones,
                      file_system=outer.slug, known=fl.known_entries(registry),
                      elsewhere=fl.registered_elsewhere(registry, inner), made=made)
    except fl.Busy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"slug": slug, **out.as_dict()}


# ── Compare Egeria's layout findings with Resource Explorer's (RE layout L5) ───────────────────────────────────────

class LayoutCompareBody(BaseModel):
    profile_id: str
    #: Queue the comparison as one run (the card always does); false runs it in the request.
    queued: bool = False


#: What the card says for a chosen profile that has no stored comparison.
NOT_COMPARED_YET_WORDS = "Not compared yet: press Compare with Egeria"


def _layout_compare_checked(registry: ProjectRegistry, slug: str, body: LayoutCompareBody) -> None:
    """The refusals of a comparison, before anything runs: unknown 404, no permission 403, a profile that is not
    chosen 400."""
    from resource_explorer import layout_profile_choice as lpc
    from resource_explorer.web.routes.curate import require_resource_write

    if not registry.filesystem_exists(slug):
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    require_resource_write(registry, "filesystem", slug, "start_action")
    if body.profile_id not in lpc.chosen(registry, slug):
        raise HTTPException(status_code=400, detail=f"{body.profile_id} is not a chosen layout profile of {slug}")


def _layout_compare_run(registry: ProjectRegistry, slug: str, body: LayoutCompareBody, progress=None) -> dict:
    from resource_explorer import layout_compare_run as lcr

    _layout_compare_checked(registry, slug, body)
    try:
        return lcr.gather_and_compare(registry, slug, body.profile_id, progress=progress)
    except lcr.NotChosen as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _layout_compare_words(r: dict):
    from resource_explorer import layout_compare_run as lcr

    return lcr.outcome_words(r)


@router.get("/{slug}/layout-compare")
def get_filesystem_layout_compare(slug: str) -> dict:
    """The stored comparison of each chosen profile: a past result, as of its `compared_at`, never a walk and never an
    Egeria call. A chosen profile with no stored comparison says "not compared yet"; a stored one of a profile no longer
    chosen is left out."""
    from resource_explorer import layout_profile_choice as lpc

    registry = ProjectRegistry()
    if not registry.filesystem_exists(slug):
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    from resource_explorer import step_prerequisites as sp

    stored = {r["profile_id"]: r for r in registry.layout_comparisons(slug)}
    rows = []
    for pid in lpc.chosen(registry, slug):
        r = stored.get(pid)
        row = ({**r, "stored": True} if r else
               {"profile_id": pid, "stored": False, "state": "not_compared_yet", "words": NOT_COMPARED_YET_WORDS})
        try:
            if sp.missing(registry, slug, "layout-compare", profile_id=pid):
                steps = sp.chain_steps(registry, slug, "layout-compare", profile_id=pid)
                # The rule for a press whose input is missing: say which, and offer the steps that make it, as ONE run.
                row["prerequisite"] = {"why": sp.SURVEY_BEFORE_PUBLISH_WORDS, "words": sp.words(steps)}
        except Exception:   # noqa: BLE001 - never fails the read: Compare is then offered on its own, as before
            log.warning("%s: could not read Compare's prerequisites for %s", slug, pid, exc_info=True)
            # Said on the row, so "not read" is never taken for "nothing missing" (test_no_silent_success).
            row["prerequisite_unread"] = PREREQUISITE_UNREAD_WORDS
        rows.append(row)
    return {"slug": slug, "profiles": rows}


PREREQUISITE_UNREAD_WORDS = ("Could not tell whether Egeria's newest folder survey ran after this layout was "
                             "published: Compare reads it as it is")


@router.post("/{slug}/layout-compare")
@_logged_press("Compare layout with Egeria", outcome=_layout_compare_words)
def compare_filesystem_layout(slug: str, body: LayoutCompareBody) -> dict:
    """Compare Egeria's layout findings for the folder with Resource Explorer's, for one chosen profile, and keep the
    result (`layout_compare_run`). WRITES NOTHING TO EGERIA and calls none: it reads RE's stored copy of Egeria's newest
    folder survey report and walks the folder. Unknown 404, no permission 403, a profile that is not chosen 400; a
    comparison that cannot run is stored and answered with its state's own words, never as "0 disagreements".

    `queued: true` (the card's press): the checks run now, then the comparison is ONE queued run (the walk of a large
    folder takes a while), answering `{status: started, activity_id}`."""
    registry = ProjectRegistry()
    if body.queued:
        from resource_explorer import filesystem_press

        _layout_compare_checked(registry, slug, body)
        queued = filesystem_press.enqueue(registry, slug, "layout-compare", extra={"profile_id": body.profile_id})
        if queued is not None:
            return queued
    return _layout_compare_run(registry, slug, body)


def queued_layout_compare(slug: str, req: LayoutCompareBody) -> dict:
    """The queued run of a comparison (`filesystem_press.run`), as the person who pressed: the checks again, then the
    comparison, its progress said on the run's activity row."""
    from resource_explorer import filesystem_press

    return _layout_compare_run(ProjectRegistry(), slug, req, progress=filesystem_press.say_progress)


queued_layout_compare.press_meta = ("Compare layout with Egeria", _layout_compare_words, False)


@router.post("/{slug}/layout-withdraw")
@decision_log.route("publish", "withhold", entity_type="filesystem", stage="layout")
@_logged_press("Withdraw layout from Egeria", publish=True,
               outcome=lambda r: ("ok", str(r.get("words") or "")[:200]))
def withdraw_filesystem_layout(slug: str, body: LayoutWithdrawBody, request: Request) -> dict:
    """WRITES TO EGERIA, on the press only: detaches the root folder's GovernedBy from the profile's layout-standard
    rule(s), and nothing else: no rule is deprecated or deleted (project owner, 2026-12-10). 409 in Lab or with no root folder in Egeria (never for its reach), 502 when Egeria fails
    part way (the words say what was done)."""
    from resource_explorer import layout_publish as lp
    from resource_explorer.web.routes.catalogue_scope import _require_author
    from resource_explorer.web.routes.curate import require_resource_write

    author = _require_author(request, "withdraw a layout from Egeria")
    registry = ProjectRegistry()
    if not registry.filesystem_exists(slug):
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    require_resource_write(registry, "filesystem", slug, "decision")
    fs = registry.get_filesystem(slug)
    blocked = _layout_withdraw_blocked(registry, fs)
    if blocked:
        raise HTTPException(status_code=409, detail=blocked)
    try:
        out = lp.withdraw(body.profile_id, folder_guid=fs.egeria_asset_guid.strip(), gateway=lp.egeria_gateway())
    except lp.LayoutGatewayError as exc:
        raise HTTPException(status_code=502, detail=f"the withdraw stopped part way: {exc}") from exc
    if out["state"] == lp.WITHDRAWN:
        lp.record(registry, slug, body.profile_id, lp.RECORD_WITHDRAWN, author=author)
    return {"slug": slug, **out}


@router.post("/{slug}/findings/request-action")
@_logged_press("Request action", publish=True, outcome=lambda r: _request_action_words(r))
def request_action_for_finding(slug: str, body: FindingRequestBody) -> dict:
    """File ONE RequestForActionAnnotation for ONE finding of ONE step run (`request_action_for_finding`), once.
    Its own endpoint: it never reads or writes the publish table's Publish / Keep in RE choice. Order: the permission
    check; the allowlist (400); the re-read of the stored result (409); the file system must be in Egeria (409); then the
    Egeria write and, only after it, the local row. Identity is always the caller's."""
    from resource_explorer import fs_findings
    from resource_explorer.activity_logger import log_rfa
    from resource_explorer.egeria_clients import Caller
    from resource_explorer.egeria_clients import refusal as egeria_refusal
    from resource_explorer.run_queue import requested_by
    from resource_explorer.surveyors.filesystem.egeria_filesystem_surveyor import EgeriaFileSystemSurveyor
    from resource_explorer.web.routes.curate import require_resource_write

    registry = ProjectRegistry()
    fs = registry.get_filesystem(slug)
    if not fs:
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    require_resource_write(registry, "filesystem", slug, "publish")
    _refuse_lab(fs, "request for action")
    try:
        fs_findings.spec_for(body.step, body.finding)
        found = fs_findings.reread(registry, slug, body.step, body.finding, body.run_id)
    except fs_findings.FindingRefused as exc:
        raise HTTPException(status_code=exc.status, detail=exc.words) from exc
    if not fs.egeria_asset_guid:
        raise HTTPException(status_code=409, detail="publish the file system to Egeria first")
    surveyor = EgeriaFileSystemSurveyor(platform_url=fs.egeria_url or None, view_server=fs.egeria_server or None,
                                        identity=Caller())
    who = requested_by() or ""
    try:
        proof = surveyor.request_action_for_finding(fs, found, who, registry)
    except PermissionError:
        raise
    except Exception as exc:  # noqa: BLE001 -- nothing local is written; the failure is said
        refused = egeria_refusal(exc)
        if refused is not None:
            raise refused from exc
        log.exception("Request action failed for %s (%s)", slug, found["key"])
        raise HTTPException(status_code=502, detail=f"not sent · {exc}")
    if not _local_rfa_row_exists(registry, slug, found["key"]):
        spec = found["spec"]
        log_rfa(registry, "filesystem", slug, fs.display_name or slug, "local", proof["summary"],
                detail=f"{spec.action} · requested by {who} from {spec.step} run {found['run_id']}",
                analysis_name=spec.step_name, items=[{"type": "filesystem", "slug": slug}],
                extra={"finding_key": found["key"], "egeria_annotation_guid": proof["annotation_guid"]})
    return {**{k: v for k, v in proof.items() if k != "summary"}, "words": _request_action_words(proof)}


# ── Files build step 6: the derived steps (Analytic Library steps over the walk's kept per-file rows) ───────────────

@router.post("/{slug}/analyses/{analysis_id}/run")
def run_filesystem_analysis(slug: str, analysis_id: str, pressed_on: str = "", chain_stage: str = "",
                            chain_n: int = 0, chain_m: int = 0) -> dict:
    """Run ONE file system analysis that is an Analytic Library step (fs_change_rates, fs_duplicates, fs_activity,
    fs_permissions, fs_layout_signals): validated here (an unknown id, or a step whose package is not installed, is a 400 naming why),
    then queued, as every step is (a step never runs in the web process). Zero-fetch: the step reads the walk's kept
    rows, opens no file and takes no credential. The answer is `{status: "started", activity_id, run_id}`; the result
    is stored, not published. The folder survey, the walk extensions and file_profiles keep their own presses."""
    from resource_explorer.activity_logger import log_analysis_run
    from resource_explorer.run_queue import requested_by
    from resource_explorer.surveyors import survey_step_host
    from resource_explorer.web.routes.curate import require_resource_write
    from resource_explorer.workflows.analysis import filesystem_library_step_key

    registry = ProjectRegistry()
    fs = registry.get_filesystem(slug)
    if not fs:
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    require_resource_write(registry, "filesystem", slug, "start_action")
    step = filesystem_library_step_key(analysis_id)
    if not step:
        raise HTTPException(status_code=400, detail=(
            f"Analysis '{analysis_id}' is not a file system analysis this route runs: it runs the Analytic Library "
            "steps over the walk's rows (the folder survey, walk extensions and data-file profiles have their own presses)."))
    missing = survey_step_host.library_step_missing_reason(step, "filesystem")
    if missing:
        raise HTTPException(status_code=400, detail=missing)
    from resource_explorer.filesystem_stage_surveys import chain_label, chain_of

    # A step of a stage survey: its entry says "(<Stage> survey, step n of m)" from the start to its end.
    chain = chain_of({"stage": chain_stage, "n": chain_n, "m": chain_m}) if chain_stage else None
    tail = f" {chain_label(chain['stage'], chain['n'], chain['m'])}" if chain else ""
    activity_id = log_analysis_run(registry, "filesystem", slug, fs.display_name, "running",
                                   f"Running '{analysis_id}' on {slug}…{tail}", analysis_id, published=None,
                                   **({"extra": {"chain": chain}} if chain else {}))
    run_id = registry.enqueue_run("filesystem_analysis_run", {"slug": slug, "analysis_id": analysis_id,
                                                              **({"pressed_on": pressed_on[:40]} if pressed_on else {}),
                                                              **({"chain": chain} if chain else {})},
                                  result_ref=activity_id, requested_by=requested_by())
    log.info("enqueued filesystem_analysis_run %s for %s/%s (activity %s)", run_id, slug, analysis_id, activity_id)
    return {"status": "started", "slug": slug, "analysis_id": analysis_id, "activity_id": activity_id, "run_id": run_id}


# ── T71-1: the multi-step presses, each ONE queued server run (a stage's survey, Derive) ──────────────────────────────

class StageSurveyBody(BaseModel):
    #: scouting | discovery | assessment | analysis
    stage: str
    #: W2b part 3: one of the stage's own steps (its plan id, e.g. "duplicates") to run on its own; "" runs them all.
    step: str = ""
    #: The quick overview of a file system not in Egeria yet: attach its root folder first, in the same run (Scouting only).
    attach_first: bool = False


def _queue_chain(slug: str, press: str, steps: list[dict], extra: dict | None = None) -> dict:
    from resource_explorer import filesystem_press

    registry = ProjectRegistry()
    if not steps:
        raise HTTPException(status_code=409, detail="There is nothing to run: none of its steps can run on this file system yet.")
    out = filesystem_press.enqueue(registry, slug, press, extra={**(extra or {}), "steps": steps})
    return out if out is not None else {"status": "not_queued"}


@router.post("/{slug}/stage-survey")
def run_filesystem_stage_survey(slug: str, body: StageSurveyBody) -> dict:
    """One stage's survey as ONE queued run: its steps (as the card shows them now) run in turn in the worker, each with
    its own activity row, so leaving the page stops nothing (filesystem_chain). Answers `{status: "started", activity_id,
    run_id}`; the page follows that row. The same survey already going answers that run (`status: "running"`).

    `attach_first`: the root folder is attached in the same run, before the steps, and nothing is surveyed when it is not
    confirmed or nobody can read the path. `{status: "not_queued"}` when the person's session cannot be kept for a run
    here: the page then attaches and starts the survey itself."""
    from resource_explorer.filesystem_chain import steps_of_stage
    from resource_explorer.filesystem_stage_surveys import STAGES
    from resource_explorer.web.routes.curate import require_resource_write

    registry = ProjectRegistry()
    if not registry.filesystem_exists(slug):
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    require_resource_write(registry, "filesystem", slug, "start_action")
    if body.stage not in STAGES:
        raise HTTPException(status_code=422, detail=f"stage must be one of: {', '.join(STAGES)}; not {body.stage!r}")
    steps = steps_of_stage(registry, slug, body.stage)
    if body.attach_first:
        if body.stage != "scouting" or body.step:
            raise HTTPException(status_code=422, detail="attach_first goes with the whole scouting survey only")
        require_resource_write(registry, "filesystem", slug, "publish")
        _refuse_lab(registry.get_filesystem(slug), "attach root folder")
        return _queue_chain(slug, "stage-survey", steps, {"stage": body.stage, "attach_first": True})
    if body.step:
        # W2b part 3: a stage's step has its own Run press. Only a step the stage shows now (by who leads) can run.
        one = [s for s in steps if s["id"] == body.step]
        if not one:
            ids = ", ".join(s["id"] for s in steps)
            raise HTTPException(status_code=422, detail=f"{body.step!r} is not a step of the {body.stage} survey here; its steps are: {ids}")
        return _queue_chain(slug, "stage-survey", one, {"stage": body.stage, "step": body.step})
    return _queue_chain(slug, "stage-survey", steps, {"stage": body.stage})


class WithPrerequisitesBody(BaseModel):
    #: The press to run after its missing prerequisites (step_prerequisites.PREREQUISITES): "match-classes",
    #: "profile", "layout-compare" or "duplicates".
    press: str
    #: The chosen layout profile, for "layout-compare".
    profile_id: str = ""


@router.post("/{slug}/with-prerequisites")
def run_filesystem_with_prerequisites(slug: str, body: WithPrerequisitesBody) -> dict:
    """T71-8a: a press with its missing prerequisites first, as ONE queued run (filesystem_chain): "Profile data files,
    then Match data classes". A prerequisite that does not finish stops the rest (`stop_on_fail`): the press after it would
    only be refused. Nothing missing: the press alone, the same way. Answers as the stage survey does, plus `words`."""
    from resource_explorer import step_prerequisites as sp
    from resource_explorer.web.routes.curate import require_resource_write

    registry = ProjectRegistry()
    if not registry.filesystem_exists(slug):
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    require_resource_write(registry, "filesystem", slug, "start_action")
    if body.press not in sp.PREREQUISITES:
        raise HTTPException(status_code=422, detail=f"press must be one of: {', '.join(sp.PREREQUISITES)}; not {body.press!r}")
    if body.press == "layout-compare":
        _layout_compare_checked(registry, slug, LayoutCompareBody(profile_id=body.profile_id))
    try:
        steps = sp.chain_steps(registry, slug, body.press, profile_id=body.profile_id)
    except sp.CannotWalkHere as exc:
        # S8g B1: the chain's first step would be a walk nobody can take here: refused before anything is queued.
        raise HTTPException(status_code=409, detail=f"{body.press}: needs every file detailed first, and that cannot be "
                                                    f"done here · {exc}")
    out = _queue_chain(slug, "with-prerequisites", steps, {"for": body.press, "stop_on_fail": True})
    return {**out, "words": sp.words(steps)} if isinstance(out, dict) else out


@router.get("/{slug}/hash-beyond-limits")
def filesystem_hash_beyond_limits_offer(slug: str) -> dict:
    """S8g C2: what "Go beyond the limits…" would do here, said before any press: the files and bytes the newest pass did
    not hash for want of budget, the time it would take (measured here, or not), what it reads, the administrator's
    ceiling, whether this caller may press it and why not, and the pass running now. Reads stored rows only."""
    from resource_explorer import hash_override
    from resource_explorer.a2a_auth import caller

    registry = ProjectRegistry()
    if not registry.filesystem_exists(slug):
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    return hash_override.offer(registry, slug, caller())


@router.post("/{slug}/hash-beyond-limits")
def start_filesystem_hash_beyond_limits(slug: str) -> dict:
    """S8g C2: one hash pass past the caps, for this run only, queued in the background (hash_override.start). The
    owner of an investigation holding it, or an RE admin or curator; never past the administrator's ceiling."""
    from resource_explorer import hash_override
    from resource_explorer.a2a_auth import caller
    from resource_explorer.run_queue import requested_by

    registry = ProjectRegistry()
    if not registry.filesystem_exists(slug):
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    return hash_override.start(registry, slug, caller(), requested_by())


@router.post("/{slug}/hash-beyond-limits/cancel")
def cancel_filesystem_hash_beyond_limits(slug: str) -> dict:
    """S8g C2: stop the running pass at its next file; the walk keeps what it hashed, and a later pass continues it."""
    from resource_explorer import hash_override
    from resource_explorer.a2a_auth import caller
    from resource_explorer.run_queue import requested_by

    registry = ProjectRegistry()
    if not registry.filesystem_exists(slug):
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    return hash_override.cancel(registry, slug, caller(), requested_by())


@router.post("/{slug}/derive")
def run_filesystem_derive(slug: str) -> dict:
    """Derive as ONE queued run: every installed derived step over the newest walk's kept rows, in turn, in the worker
    (filesystem_chain). Answers as the stage survey does."""
    from resource_explorer.filesystem_chain import steps_of_derive
    from resource_explorer.web.routes.curate import require_resource_write

    registry = ProjectRegistry()
    if not registry.filesystem_exists(slug):
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    require_resource_write(registry, "filesystem", slug, "start_action")
    return _queue_chain(slug, "derive", steps_of_derive(registry, slug))


@router.get("/{slug}/derived")
def get_filesystem_derived(slug: str) -> dict:
    """The derived steps' stored results (Files build step 6) and the price line before the Survey press (F12).
    Registry-only. Also in the folder survey's own read (`price`, `derived`)."""
    from resource_explorer import file_reach
    from resource_explorer.surveyors.filesystem import walk_derived

    registry = ProjectRegistry()
    fs = registry.get_filesystem(slug)
    if not fs:
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    fork = file_reach.fork_for(registry, fs)
    return {"slug": slug, "price": walk_derived.price(registry, slug, egeria_leads=fork.surveyor == file_reach.SURVEYOR_EGERIA),
            **walk_derived.derived_view(registry, slug)}


# ── Files build step 7: the narrative files read in full, chunked by section into RE's search index (F11's long form) ─

@router.get("/{slug}/narrative-docs")
def get_filesystem_narrative_docs(slug: str) -> dict:
    """The price (the narrative files the newest walk found, their bytes) and the newest run. Registry-only."""
    from resource_explorer.surveyors.filesystem import narrative_docs

    registry = ProjectRegistry()
    if not registry.filesystem_exists(slug):
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    return narrative_docs.view(registry, slug)


@router.post("/{slug}/narrative-docs")
@_logged_press("Read narrative files", outcome=_run_words, cost_press="read-narratives")
def run_filesystem_narrative_docs(slug: str, req: QueuedPress = QueuedPress()) -> dict:
    """The press (consent is this press; the card showed the price before it): read the narrative files the newest walk
    found, whole and size-capped, chunk them by section and replace this file system's collection in Resource Explorer's
    search index. Opens no other file, writes nothing into the path, publishes nothing to Egeria. 409 when no walk has
    found narrative files, while a run for this file system is in flight, when the mount cannot be reached, or when the
    passages could not be stored (the previous index is kept)."""
    from resource_explorer.surveyors.filesystem import narrative_docs
    from resource_explorer.web.routes.curate import require_resource_write

    registry = ProjectRegistry()
    fs = registry.get_filesystem(slug)
    if not fs:
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    require_resource_write(registry, "filesystem", slug, "start_action")
    if req.queued:
        from resource_explorer import filesystem_press

        return filesystem_press.enqueue(registry, slug, "read-narratives", chain=req.chain)      # TR-71
    try:
        summary = narrative_docs.run_narrative_docs(fs, registry)
    except (narrative_docs.NothingToRead, narrative_docs.AlreadyRunning, narrative_docs.NotReachable,
            narrative_docs.NotStored) as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return _press_answer(summary, NARRATIVE_ANSWER_KEYS, narrative_docs.view(registry, slug))


# ── T71-8d: Discovery's "what is in here?", from the walk's names only ─────────────────────────────────────────────

def _contents_words(r: dict) -> str:
    return str(r.get("words") or "done")[:200]


@router.post("/{slug}/discovery-contents")
@_logged_press("Kinds of content and layouts", outcome=_contents_words, cost_press="discovery-contents")
def run_filesystem_discovery_contents(slug: str, req: QueuedPress = QueuedPress()) -> dict:
    """The press: read the newest walk's stored names and sizes once, and keep the kinds of content (by extension), the
    heaviest folders and the layout profiles the top folder and its notable sub-folders resemble. Opens no file, writes
    nothing into the path, publishes nothing. 409 when no walk has kept per-file rows."""
    from resource_explorer import discovery_contents
    from resource_explorer.web.routes.curate import require_resource_write

    registry = ProjectRegistry()
    if not registry.filesystem_exists(slug):
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    require_resource_write(registry, "filesystem", slug, "start_action")
    if req.queued:
        from resource_explorer import filesystem_press

        return filesystem_press.enqueue(registry, slug, "discovery-contents", chain=req.chain)
    try:
        return discovery_contents.run(registry, slug)
    except discovery_contents.NothingToRead as exc:
        raise HTTPException(status_code=409, detail=str(exc))


# ── Files build step 8: data_class_match over the file profiles (F7), proposals only ─────────────────────────────────

@router.get("/{slug}/class-match")
def get_filesystem_class_match(slug: str) -> dict:
    """The price (the newest profile run's columns and files) and the newest run. Registry-only."""
    from resource_explorer.surveyors.filesystem import file_class_match

    registry = ProjectRegistry()
    if not registry.filesystem_exists(slug):
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    return file_class_match.view(registry, slug)


@router.post("/{slug}/class-match")
@_logged_press("Match data classes", outcome=lambda r: f"{r.get('columns')} columns examined · {r.get('established')} matched a data class",
               cost_press="match-classes")
def run_filesystem_class_match(slug: str, req: QueuedPress = QueuedPress()) -> dict:
    """The press (consent is this press; the card showed what it reads before it): match every column of the newest
    profile run against the data classes Egeria holds (read as the signed-in person, read-only), with values from the
    head of each file Resource Explorer profiled, and the file names against the personal-data words. Every match is a
    proposal; nothing is published or created in Egeria, nothing is written into the path. 409 when nothing is
    profiled, while a run for this file system is in flight, or when the mount cannot be reached."""
    from resource_explorer.surveyors.filesystem import file_class_match
    from resource_explorer.web.routes.curate import require_resource_write

    registry = ProjectRegistry()
    fs = registry.get_filesystem(slug)
    if not fs:
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    require_resource_write(registry, "filesystem", slug, "start_action")
    if req.queued:
        from resource_explorer import filesystem_press

        queued = filesystem_press.enqueue(registry, slug, "match-classes", chain=req.chain)       # TR-71: None = cannot hold the session here
        if queued is not None:
            return queued
    try:
        summary = file_class_match.run_file_class_match(fs, registry)
    except (file_class_match.NothingToMatch, file_class_match.AlreadyRunning, file_class_match.NotReachable) as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return {"columns": summary["columns"], "established": summary["established"],
            "view": file_class_match.view(registry, slug)}


@router.post("/{slug}/glossary-terms")
@_logged_press("Suggest glossary terms", outcome=lambda r: r.get("words") or "", cost_press="suggest-terms")
def run_filesystem_glossary_terms(slug: str, req: QueuedPress = QueuedPress()) -> dict:
    """Compare the newest profiled columns with the glossary terms Egeria holds, read as the signed-in person. Every
    suggestion waits for a person to confirm it in Curate; opens no file and writes nothing to Egeria."""
    from resource_explorer import glossary_terms
    from resource_explorer.web.routes.curate import require_resource_write

    registry = ProjectRegistry()
    fs = registry.get_filesystem(slug)
    if not fs:
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    require_resource_write(registry, "filesystem", slug, "start_action")
    if req.queued:
        from resource_explorer import filesystem_press

        queued = filesystem_press.enqueue(registry, slug, "suggest-terms", chain=req.chain)
        if queued is not None:
            return queued
    out = glossary_terms.run("filesystem", fs, registry)
    return {k: out[k] for k in ("columns", "terms", "found", "words")}


@router.get("/{slug}/glossary-review")
def get_filesystem_glossary_review(slug: str) -> dict:
    """The suggested glossary terms, each with its signed verdict and what Egeria holds for it. RE's own rows."""
    from resource_explorer import glossary_terms

    registry = ProjectRegistry()
    if not registry.filesystem_exists(slug):
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    return glossary_terms.build_review(registry, "filesystem", slug)


@router.put("/{slug}/glossary-review/verdict")
@decision_log.route("proposal", lambda kw: decision_log.verdict_action(kw["body"].verdict),
                    entity_type="filesystem", stage="review", choice=lambda kw, r: decision_log.body_of(kw))
def put_filesystem_glossary_verdict(slug: str, body: ReviewVerdictBody, request: Request) -> dict:
    """One signed confirm or reject on one suggested glossary term. Nothing leaves Resource Explorer until Publish."""
    from resource_explorer import glossary_terms
    from resource_explorer.web.routes.catalogue_scope import _require_author
    from resource_explorer.web.routes.curate import require_resource_write

    author = _require_author(request, "confirm or reject a glossary term")
    registry = ProjectRegistry()
    if not registry.filesystem_exists(slug):
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    require_resource_write(registry, "filesystem", slug, "decision")
    try:
        return glossary_terms.save_verdict(registry, "filesystem", slug, key=body.key, verdict=body.verdict, author=author)
    except glossary_terms.ReviewRefused as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


# ── Files build step 5: file_profiles (column profiles of the walk's data files, priced before the run) ──────────────

@router.get("/{slug}/file-profiles")
def get_filesystem_file_profiles(slug: str) -> dict:
    """The cost line (from the walk rows and this machine's last measured rate) and the newest profile run, every count
    from the stored rows. Registry-only."""
    from resource_explorer.surveyors.filesystem import file_profiles as fp

    registry = ProjectRegistry()
    if not registry.filesystem_exists(slug):
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    return fp.profiles_view(registry, slug)


@router.post("/{slug}/file-profiles")
@_logged_press("Profile data files", outcome=_run_words, cost_press="profile")
def run_filesystem_file_profiles(slug: str, req: QueuedPress = QueuedPress()) -> dict:
    """The press (consent is this press; the card showed the cost line before it). Profiles every data file of the newest
    walk: a `.csv` on an Egeria-led file system goes to Egeria's CSV Survey Service, every other readable file is profiled
    here. Writes nothing into the path. 409 when there is no walk yet, and 409 while a run for this file system is in
    flight (server-side claim: a second press submits nothing). 409 too when the files could not be read and an earlier
    profile would be lost: nothing is stored and the words say the earlier one was kept. F58: when Egeria refuses the signed-in person's token
    on the run's first call as them (Egeria restarted since they signed in), the whole run is refused — 401 with the
    `egeria_token_refused` marker and "… sign in again · nothing was profiled" (`egeria_clients.EgeriaTokenRefused`,
    answered by the app's handler), no run row stored, the previous run's card kept."""
    from resource_explorer.surveyors.filesystem import file_profiles as fp
    from resource_explorer.web.routes.curate import require_resource_write

    registry = ProjectRegistry()
    fs = registry.get_filesystem(slug)
    if not fs:
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    require_resource_write(registry, "filesystem", slug, "start_action")
    if req.queued:
        from resource_explorer import filesystem_press

        queued = filesystem_press.enqueue(registry, slug, "profile", chain=req.chain)       # TR-71: None = cannot hold the session here
        if queued is not None:
            return queued
    from resource_explorer.egeria_clients import Caller

    try:
        summary = fp.run_file_profiles(fs, registry, port_factory=lambda: fp.make_port(identity=Caller()))
        if isinstance(req, ProfileInAChain):
            from resource_explorer.filesystem_press import say_progress

            fp.finish_egeria_half(fs, registry, summary, lambda: fp.make_port(identity=Caller()), progress=say_progress)
    except (fp.NothingToProfile, fp.AlreadyRunning, fp.ClaimLost, fp.EarlierProfileKept, fp.EgeriaResultsMissing) as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return _press_answer(summary, PROFILE_ANSWER_KEYS, fp.profiles_view(registry, slug))


@router.post("/{slug}/file-profiles/read-egeria")
@_logged_press("Read Egeria's reports", outcome=lambda r: f"read {r.get('read')} · waiting {r.get('waiting')} · failed {r.get('failed')}")
def read_filesystem_file_profiles_from_egeria(slug: str) -> dict:
    """Read Egeria's CSV reports back by GUID for the newest run's submitted files (read-only in Egeria)."""
    from resource_explorer.surveyors.filesystem import file_profiles as fp
    from resource_explorer.web.routes.curate import require_resource_write

    registry = ProjectRegistry()
    fs = registry.get_filesystem(slug)
    if not fs:
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    require_resource_write(registry, "filesystem", slug, "start_action")
    from resource_explorer import native_survey_run as nsr
    from resource_explorer.egeria_clients import Caller

    with nsr.port_session(fp.make_port(identity=Caller())) as port:
        counts = fp.read_back_egeria(fs, registry, port)
    return {**counts, "view": fp.profiles_view(registry, slug)}


@router.post("/{slug}/file-profiles/publish")
@decision_log.route("publish", "publish", entity_type="filesystem", stage="analysis")
@_logged_press("Publish profiles", publish=True, outcome=lambda r: f"published {r.get('columns')} columns")
def publish_filesystem_file_profiles(slug: str) -> dict:
    """Publish Resource Explorer's column profiles of the newest run, only the columns whose profile differs from the last
    run (until the profile-publish reshape lands). Egeria's own reports stay Egeria's. 409 when nothing is to publish, or when this run's publish is
    complete. A partial publish is resumed: the same report, only the missing annotations. One publish per file system
    at a time (a `file_profiles_publish:<slug>` claim): a second press while one runs is 409 and publishes nothing."""
    import os

    from resource_explorer.surveyors.filesystem import file_profiles as fp
    from resource_explorer.web.routes.curate import require_resource_write

    registry = ProjectRegistry()
    fs = registry.get_filesystem(slug)
    if not fs:
        raise HTTPException(status_code=404, detail=f"FileSystem '{slug}' not found.")
    require_resource_write(registry, "filesystem", slug, "publish")
    _refuse_lab(fs, "file profiles")
    claim_key = f"{fp.PUBLISH_STEP_KEY}:{registry._normalize_slug(slug)}"
    holder = f"{fp.machine()}:{os.getpid()}:{fp._now()}"
    if not registry.take_claim(claim_key, holder, stale_after_seconds=fp.CLAIM_STALE_SECONDS):
        raise HTTPException(status_code=409, detail=fp.PUBLISH_ALREADY_RUNNING_WORDS.format(slug=slug))
    try:
        return _publish_file_profiles_claimed(registry, fs, slug)
    finally:
        registry.release_claim(claim_key, holder)


def _publish_file_profiles_claimed(registry: ProjectRegistry, fs, slug: str) -> dict:
    """The publish itself, run only while this press holds the publish claim."""
    from resource_explorer.surveyors.filesystem import file_profiles as fp

    runs = registry.list_filesystem_file_column_runs(slug)
    if not runs:
        raise HTTPException(status_code=409, detail="No data-file profiles to publish. Run them first.")
    run_id = runs[0]
    if (fp.latest_publish_proof(registry, slug, run_id) or {}).get("complete"):
        raise HTTPException(status_code=409, detail="These profiles are already published to Egeria. Run them again to "
                            "publish newer ones.")
    try:
        rows = fp.changed_rows(registry, slug, run_id)
    except Exception as exc:  # noqa: BLE001 - logged; without the reset record the diff baseline is unknown
        raise HTTPException(status_code=503, detail="Could not check whether Egeria was reset, so nothing was "
                            f"published · the record of Egeria resets could not be read: {exc}")
    if not rows:
        raise HTTPException(status_code=409, detail="No profile Resource Explorer measured differs from the last run · "
                            "nothing new to publish")
    from resource_explorer.egeria_clients import Caller
    from resource_explorer.egeria_clients import refusal as egeria_refusal
    from resource_explorer.surveyors.filesystem.egeria_filesystem_surveyor import EgeriaFileSystemSurveyor

    canonical = (fs.canonical_mount_point or fs.local_mount_point).rstrip("/")
    surveyor = EgeriaFileSystemSurveyor(platform_url=fs.egeria_url or None, view_server=fs.egeria_server or None,
                                        identity=Caller())
    try:
        proof = surveyor.publish_file_profiles(fs, run_id, fp.publish_specs(rows, canonical), registry)
    except PermissionError:
        raise
    except Exception as exc:  # noqa: BLE001 -- the profiles stand; the publish failure is said
        refused = egeria_refusal(exc)
        if refused is not None:
            raise refused from exc
        log.exception("Publishing the file profiles failed for %s", slug)
        raise HTTPException(status_code=502, detail=f"not published · {exc}")
    return {**proof, "columns": len(rows), "view": fp.profiles_view(registry, slug)}
