from __future__ import annotations

import logging
import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any
from resource_explorer.config import egeria_platform_url, egeria_view_server  # noqa: E402,F401
from resource_explorer.lab_mode import refuse_if_lab as _refuse_if_lab  # every Egeria write below refuses a lab fs
from resource_explorer.survey_time import egeria_name_time

if TYPE_CHECKING:
    from resource_explorer.registry import FileSystemEntity, ProjectRegistry

log = logging.getLogger(__name__)


#: Why a confirmed match is not created under its DataFile: it is already in the report under its relative path.
PUBLISHED_UNDER_PATH = "published before its data file was cataloged; it stays under its path"


class EgeriaFileSystemSurveyorError(RuntimeError):
    """Raised when Egeria filesystem operations fail."""


# Investigated 2026-09-20 alongside the database-side "catalog_and_survey never
# refreshes an existing element's connection" fix (CATALOG-AND-SURVEY-REFRESH-FIX.md) — this
# surveyor does NOT have the same
# bug, verified rather than assumed symmetric:
#
# catalog_and_survey() below takes no db_user/db_pwd (or any credential) at
# all, and create_folder_element_from_template() doesn't accept any — a local
# filesystem mount has nothing to authenticate with. There is no credentials-
# carrying create call being skipped on repeat runs the way the PostgreSQL
# create_postgres_*_element_from_template calls are, so "corrected credentials
# never get applied" cannot happen here. It also creates no Connection at
# all — the FileFolder/DataFile templates it uses have no attached Connection
# subgraph the way the PostgreSQL templates do, so the deepCopy gap fixed on
# the database side doesn't apply either. See trigger_survey_by_guid's own
# docstring below for the separate, still-open question of whether the
# *native* FileDirectory survey needs a Connection on the FileFolder asset —
# that's a different, unverified concern from the one this fix addresses.


#: RE's content fingerprint of one data file (a FingerprintAnnotation on the DataFile). Egeria's folder survey writes a
#: "Content Fingerprint" too, but of a whole directory, as a measure on the folder: a different measure of a different
#: element, so RE's has its own annotationType (one measure, one history: project owner, 2026-12-08).
DATA_FILE_CONTENT_FINGERPRINT = "Data File Content Fingerprint"


def not_walked_words(limits: dict) -> str:
    """"12 directories not walked: .git, node_modules, .venv": the noise folders the walk met and skipped, counted and
    named (the names are the walk's fixed noise list, not names found in the tree). '' when none were skipped."""
    n = int((limits or {}).get("not_walked_directories") or 0)
    if not n:
        return ""
    names = ", ".join((limits or {}).get("not_walked_names_found") or [])
    return f"{n} director{'y' if n == 1 else 'ies'} not walked" + (f": {names}" if names else "")


def walk_scope(limits: dict, envelope: dict | None = None) -> str:
    """How much of the tree a walk measured, as a measurementScope: "whole tree" only when it skipped no folder and
    was not capped; otherwise what it skipped and where it stopped ("capped walk: ... · 12 directories not walked:
    .git, node_modules"). A walk that recorded no limits (older stored survey data) says "not recorded", as the
    envelope's walkLimits does: `whole_walk` does not count it as whole either."""
    if not limits:
        return "not recorded"
    envelope = envelope or {}
    parts = []
    if limits.get("capped"):
        parts.append(f"capped walk: {limits.get('capped_words') or envelope.get('walkLimits') or 'capped'}"
                     + (f" ({envelope['walkCappedBy']})" if envelope.get("walkCappedBy") else ""))
    skipped = not_walked_words(limits)
    if skipped:
        parts.append(skipped)
    return " · ".join(parts) if parts else "whole tree"


def _published_count(made):
    """How many annotations Egeria returned a GUID for; None when no per-annotation answer came back."""
    return sum(1 for g in made if g) if isinstance(made, list) else None


#: Said once, when the folder is made beside an entry lineage had already made for it.
LISTED_BY_LINEAGE_WORDS = ("Lineage already listed this folder in Egeria as {what}. Resource Explorer added a folder entry with the "
                           "same names. A steward can decide what to do with the two.")


def _class_item(c: dict, where: str) -> str:
    return f"{where} › {c['column']}"


def _term_item(c: dict, where: str) -> str:
    return f"{where} › {c['column']} › {c['term_qn']}"          # a column can have more than one term


def _class_annotation(c: dict, data_file: str, run_id: str):
    from resource_explorer.surveyors.survey_report import DataClassAnnotation

    v = c.get("verdict") or {}
    where = data_file or c["file"]
    props = {"column": c["column"], "dataClass": c["data_class"],
             "matchVerdict": c.get("match_verdict") or "",
             "sampledConformance": c.get("conformance"), "valueCoverage": c.get("coverage"),
             "sample": c.get("sample") or {}, "confirmedAt": v.get("at", ""), "matchRun": run_id,
             # the values were read by Resource Explorer for matching only, not Egeria's profile
             **({"readNote": c["read_note"]} if c.get("read_note") else {}),
             **({} if data_file else {"file": c["file"]})}
    return DataClassAnnotation(
        summary=(f"column {c['column']} matches the data class {c['data_class']}" if data_file
                 else f"{c['file']} › {c['column']} matches the data class {c['data_class']}"),
        analysis_step="data_class_match", annotation_type_name="DataClassMatch",
        confidence=int(c.get("confidence") or 0), check_name="data_class_match",
        item_key=_class_item(c, where), label="confirmed",
        candidate_data_class_names=[c["data_class_guid"]], described_element_guid=data_file or "",
        explanation=(f"Confirmed on {v.get('at', '')} from Resource Explorer's match run {run_id}."
                     + (f" {c['read_note'][:1].upper()}{c['read_note'][1:]}." if c.get("read_note") else "")),
        json_properties={k: val for k, val in props.items() if val not in (None, "", {})})


def _term_annotation(c: dict, data_file: str, run_id: str):
    from resource_explorer.surveyors.survey_report import SemanticAnnotation

    at = (c.get("verdict") or {}).get("at", "")
    said = f"column {c['column']} means the glossary term {c['term']}"
    return SemanticAnnotation(
        summary=said if data_file else f"{c['file']}: {said}", analysis_step="glossary_term_suggestions", annotation_type_name="GlossaryTermMatch",
        confidence=None, check_name="glossary_term", item_key=_term_item(c, data_file or c["file"]), label="confirmed",
        candidate_glossary_term_guids=[c["term_guid"]], described_element_guid=data_file,
        explanation=f"Confirmed on {at}. Suggested by Resource Explorer's run {run_id}: {'; '.join(c['reasons'])}.",
        json_properties={"column": c["column"], "glossaryTerm": c["term"], "reasons": list(c["reasons"]), "confirmedAt": at,
                         "suggestionRun": run_id, **({} if data_file else {"file": c["file"]})})


@dataclass(frozen=True)
class ConfirmedColumns:
    """What differs between the two things a person can confirm about a file's column."""
    what: str
    guid_field: str
    no_guid_words: str
    report_part: str
    title: str
    one: str
    run_word: str
    step: str
    check: str
    link_label: str
    link_what: str
    item_key: Callable[[dict, str], str]
    annotation: Callable[[dict, str, str], object]
    #: Whether the answer names the data file each annotation is on.


DATA_CLASS_COLUMNS = ConfirmedColumns(
    what="data classes", guid_field="data_class_guid", no_guid_words="no data class GUID was recorded for this match",
    report_part="class_match", title="Data-class matches", one="A data-class match", run_word="match run", step="file_data_class_match",
    check="data_class_match", link_label="data class match", link_what="data-class match", item_key=_class_item, annotation=_class_annotation)
TERM_COLUMNS = ConfirmedColumns(
    what="glossary terms", guid_field="term_guid", no_guid_words="no GUID was recorded for this term", report_part="glossary_terms",
    title="Glossary terms", one="A glossary term", run_word="run", step="glossary_term_suggestions", check="glossary_term",
    link_label="glossary term", link_what="glossary term", item_key=_term_item, annotation=_term_annotation)


class EgeriaFileSystemSurveyor:
    """Catalog filesystems and files in Egeria and publish survey reports."""

    def __init__(
        self,
        platform_url: str | None = None,
        view_server: str | None = None,
        user_id: str | None = None,
        user_password: str | None = None,
        *,
        identity=None,
    ) -> None:
        self.platform_url = platform_url or egeria_platform_url()
        self.view_server = view_server or egeria_view_server()
        # Not used to sign in: who acts is the signed-in person or a declared RE job.
        self.user_id = user_id or ""
        self.user_password = user_password or ""   # not used to authenticate (Brief I)
        self._identity = identity
        self._automated_curation = None
        self._metadata_expert = None
        self._asset_maker = None
        self._discovery = None
        self._clients_for_run = None
        self._metadata_expert = None

    def connect(self) -> None:
        """Initialize connection bearer tokens for Egeria services."""
        if self._automated_curation is not None:
            return

        if not self.platform_url:
            raise EgeriaFileSystemSurveyorError(
                "EGERIA_PLATFORM_URL is not set. "
                "Set it in .env or pass platform_url= to EgeriaFileSystemSurveyor."
            )

        try:
            from pyegeria import AutomatedCuration, AssetMaker, MetadataExpert
            from pyegeria.omvs.data_discovery import DataDiscovery

            from resource_explorer.egeria_clients import current_principal, egeria_client

            # Who (Brief I): the identity handed in, else the signed-in Caller on a route or the
            # declared daemon job in the worker — never the entity's stored credential.
            clients = egeria_client(self._identity or current_principal(), purpose="file system survey",
                                    view_server=self.view_server, platform_url=self.platform_url)
            self._automated_curation = clients.of(AutomatedCuration)
            self._metadata_expert = clients.of(MetadataExpert)   # exact qualifiedName reads (egeria_lookup.py)
            self._asset_maker = clients.of(AssetMaker)
            self._discovery = clients.of(DataDiscovery)
            self._clients_for_run = clients
        except PermissionError:
            raise
        except ImportError as exc:
            raise EgeriaFileSystemSurveyorError("pyegeria is not installed.") from exc
        except Exception as exc:
            raise EgeriaFileSystemSurveyorError(
                f"Could not connect to Egeria at {self.platform_url}: {exc}"
            ) from exc

    #: The type the "File System Directory" template creates (DataAssetTemplateDefinition.FILE_FOLDER_TEMPLATE
    #: -> DeployedImplementationType.FILE_SYSTEM_DIRECTORY.getAssociatedTypeName()). It is a FileFolder, not a
    #: other folder type.
    ROOT_FOLDER_TYPE = "FileFolder"
    #: Every data file template's element (CSVFile, ParquetFile, SpreadsheetFile ...) is a DataFile or a subtype.
    DATA_FILE_TYPE = "DataFile"

    @staticmethod
    def root_folder_qualified_name(fs_slug: str, canonical_mount: str) -> str:
        """The qualifiedName the template gives the root folder: `FileFolder::<file system name>:<directory path>`
        (DataAssetTemplateDefinition.java:285-289). The file system name is the `file_system` argument of the
        create call, which is the slug."""
        return f"{EgeriaFileSystemSurveyor.ROOT_FOLDER_TYPE}::{fs_slug}:{canonical_mount}"

    #: Technology type whose catalog template makes the root FileFolder.
    FOLDER_TECHNOLOGY_TYPE = "File System Directory"

    # The root FileFolder is made with pyegeria's create_folder_element_from_template. Since pyegeria 6.2.8
    # (ISSUE-160) it sends all seven placeholders the "File System Directory" template declares
    # (PlaceholderProperty.getFolderPlaceholderPropertyTypes(): fileSystemName, directoryPathName, directoryName,
    # directoryAddress, versionIdentifier, description, deployedImplementationType), so the Endpoint address is
    # no longer the literal "~{directoryAddress}~" that made Egeria's Folder Survey fail BASIC-FILE-CONNECTOR-404-001
    # (live test 2026-10-21). tests/test_files_placeholder_workaround.py pins that all seven reach the request.
    # path_name stays the canonical mount, so the qualifiedName (FileFolder::<fs>:<canonical>) is unchanged.

    #: Egeria's template for a folder in S3 storage (FileStoreTemplateType.AMAZON_S3_FOLDER_TEMPLATE, Egeria 6.4). It makes a
    #: DataFolder, a subtype of FileFolder, named `Amazon S3 Folder::<namespacePath>::<resourceName>`.
    S3_FOLDER_TECHNOLOGY = "Amazon S3 Folder"
    S3_FOLDER_TEMPLATE_GUID = "edfff2d9-3b4a-4908-8cd1-193dce4069b1"
    #: What a root folder may be when it is read back. A bucket attached before the S3 template is a FileFolder, and stays.
    ROOT_FOLDER_TYPES = (ROOT_FOLDER_TYPE, "DataFolder")

    @staticmethod
    def _s3(fs_entity: FileSystemEntity):
        """The S3 settings of a file system in S3 storage, else None."""
        if (getattr(fs_entity, "protocol", "") or "") != "s3":
            return None
        from resource_explorer.reach_mechanisms.s3 import S3Settings

        return S3Settings.from_filesystem(fs_entity)

    @classmethod
    def s3_folder_qualified_name(cls, s3) -> str:
        return f"{cls.S3_FOLDER_TECHNOLOGY}::{s3.namespace}::{s3.resource_name}"

    def _refuse_same_bucket_elsewhere(self, fs_entity: FileSystemEntity, s3, registry: ProjectRegistry | None) -> None:
        """One entry in Egeria stands for a bucket and folder, with no place for the server that holds it. So when another
        file system of ours with that bucket and folder, on a different server, is already in Egeria, its entry would be
        taken for this one's: refused, before anything is looked up. An entry no file system of ours explains (a lineage
        event made it, say) is used."""
        if registry is None:
            from resource_explorer.registry import ProjectRegistry as Registry

            registry = Registry()
        for other in registry.list_filesystems():
            theirs = self._s3(other)
            if (other.slug != fs_entity.slug and theirs and (other.egeria_asset_guid or "").strip()
                    and (theirs.bucket, theirs.resource_name) == (s3.bucket, s3.resource_name) and theirs.store != s3.store):
                raise EgeriaFileSystemSurveyorError(
                    f"{s3.location} is already in Egeria for the file system '{other.display_name or other.slug}', which is on a "
                    "different server. Egeria names a bucket without its server, so the two could not be told apart. "
                    "Nothing was sent.")

    def _find_root_folder(self, fs_entity: FileSystemEntity, registry: ProjectRegistry | None = None) -> str:
        """The GUID of the file system's root folder in Egeria, or "" when it is not there. See
        `_find_or_create_root_folder` for the order. Only looks."""
        canonical_mount = (fs_entity.canonical_mount_point or fs_entity.local_mount_point).rstrip("/")
        s3 = self._s3(fs_entity)
        found = ""
        if s3:
            self._refuse_same_bucket_elsewhere(fs_entity, s3, registry)
            found = self._find_element_guid(self.s3_folder_qualified_name(s3), type_name=self.ROOT_FOLDER_TYPE, qualified_name=True)
        found = found or self._find_element_guid(self.root_folder_qualified_name(fs_entity.slug, canonical_mount),
                                                 type_name=self.ROOT_FOLDER_TYPE, qualified_name=True)
        found = found or self._find_element_guid(canonical_mount, type_name=self.ROOT_FOLDER_TYPE)
        if s3 and not found:
            found = self._find_element_guid(s3.resource_name, type_name=self.ROOT_FOLDER_TYPE, property_name="resourceName",
                                            where={"namespacePath": s3.namespace})
        return found

    def _root_folder_name(self, fs_entity: FileSystemEntity, guid: str) -> str:
        """The qualifiedName of the root folder RE holds. A bucket's entry may have any of three names (its template's, the one
        given before that template, or lineage's own), so Egeria is asked; a name that could not be read is refused, not guessed."""
        s3 = self._s3(fs_entity)
        if s3:
            read = self._read_back_by_guid(guid)
            if not read["qualified_name"]:
                raise EgeriaFileSystemSurveyorError(f"The name of {s3.location} in Egeria could not be read ({read['why']}). Nothing was sent.")
            return read["qualified_name"]
        return self.root_folder_qualified_name(
            fs_entity.slug, (fs_entity.canonical_mount_point or fs_entity.local_mount_point or "").rstrip("/"))

    def _listed_by_lineage(self, s3) -> str:
        """The type of an entry that is not a folder and holds this folder's two names, or "". Egeria's lineage cataloguer uses
        its folder template only for a name that ends with "/", and OpenLineage takes that slash off, so a folder under a bucket
        is listed as a DataFile. That entry is never changed. A look-up that fails raises: nothing is created."""
        guid = self._find_element_guid(s3.resource_name, type_name="Asset", property_name="resourceName",
                                       where={"namespacePath": s3.namespace})
        return (self._read_back_by_guid(guid)["type_name"] or "Asset") if guid else ""

    def _create_s3_folder(self, fs_entity: FileSystemEntity, s3) -> str:
        return self._automated_curation.create_element_from_generic_template(
            self.S3_FOLDER_TECHNOLOGY, self.S3_FOLDER_TEMPLATE_GUID,
            {"displayName": fs_entity.display_name or fs_entity.slug, "resourceName": s3.resource_name,
             "namespacePath": s3.namespace, "directoryPathName": s3.location,
             "description": fs_entity.description or f"The folder {s3.location} in S3 storage", "versionIdentifier": "1.0"},
            is_own_anchor=True)

    def _find_or_create_root_folder(self, fs_entity: FileSystemEntity, registry: ProjectRegistry | None = None) -> tuple[str, bool]:
        """Find the file system's root folder in Egeria, else create it from the "File System Directory"
        template. The one place this is done: `catalog_and_survey` and `attach_root_folder` both call it.
        Returns `(guid, created)`; `created` is True only when this call made the element.

        Found means, in order: the template's qualifiedName (type FileFolder, what RE itself creates), then a
        FileFolder whose `pathName` is the canonical mount (the typed exact search the publish path already
        uses). The second finds a folder made outside RE, by hand, by Dr.Egeria or by another tool, whose
        qualifiedName is its own: reusing it keeps one element per folder, where creating would add a second
        one for the same path (found on the laz trial folders, 2026-12-07). Two FileFolders with that
        pathName, or a look-up that could not be made, raise: nothing is created.

        A folder in S3 storage is made from the "Amazon S3 Folder" template instead. Its own name is looked for first, then
        the two above (a bucket attached before keeps its entry), then an entry with its resourceName and namespacePath,
        which is how Egeria's OpenLineage cataloguer knows a dataset."""
        from resource_explorer.egeria_ids import is_guid_reference

        local_mount = fs_entity.local_mount_point.rstrip("/")
        canonical_mount = (fs_entity.canonical_mount_point or local_mount).rstrip("/")
        if not canonical_mount:
            raise EgeriaFileSystemSurveyorError(
                "The file system's mount point is the root of the file system ('/'); register the folder to "
                "catalog, not the root.")
        fs_name = fs_entity.display_name or fs_entity.slug

        log.info(f"Cataloging FileSystem root folder in Egeria: name={fs_name}, path={canonical_mount}")
        s3 = self._s3(fs_entity)
        fs_guid = self._find_root_folder(fs_entity, registry)
        if fs_guid:
            log.info(f"Reusing the folder already in Egeria for {canonical_mount}: {fs_guid}")
        created = False
        self._attach_note = ""
        if not fs_guid:
            listed = self._listed_by_lineage(s3) if s3 else ""
            if listed:
                self._attach_note = LISTED_BY_LINEAGE_WORDS.format(what={"DataFile": "a file", "Asset": "another kind of entry"}.get(listed, f"a {listed}"))
            try:
                fs_guid = self._create_s3_folder(fs_entity, s3) if s3 else self._automated_curation.create_folder_element_from_template(
                    canonical_mount, fs_name, fs_entity.slug,
                    description=fs_entity.description or f"FileSystem root mapping: {local_mount} -> {canonical_mount}",
                    version="1.0",
                )
            except Exception as exc:
                raise EgeriaFileSystemSurveyorError(
                    f"Could not create FileSystem root folder element for {canonical_mount}: {exc}"
                ) from exc
            if not is_guid_reference(fs_guid):
                # pyegeria can return the string "None" for a create that made nothing: never cache that.
                raise EgeriaFileSystemSurveyorError(
                    f"Egeria did not return an element GUID for the root folder of {canonical_mount} "
                    f"(it answered {fs_guid!r:.60}); nothing was recorded.")
            created = True
            log.info(f"Created the file system's root folder in Egeria: {fs_guid}")
        return fs_guid, created

    def attach_root_folder(self, fs_entity: FileSystemEntity, registry: ProjectRegistry | None = None) -> dict:
        """Attach the file system's ROOT FOLDER as an Egeria asset and read it back by GUID. Nothing else: no data
        file, no SurveyReport, no annotation (Files step 1; `catalog_and_survey` is unchanged and still does those).

        Idempotent by the GUID RE already holds for this file system: a GUID-shaped cached GUID is read back and
        never looked up by name or created again. With none cached (or a cached value that is not a GUID), the
        look-up-then-create runs once and the GUID is cached. When the read-back says Egeria holds NO element with
        the cached GUID, the cache is stale: the same look-up-then-create runs and its GUID replaces it, so a bad
        cache cannot keep the next press failing. Returns `{guid, created, matched, why, qualified_name,
        type_name}`; `matched` is True only when Egeria's answer for that GUID names that GUID and is a folder.
        A read-back that raised (Egeria down, or the GUID unknown) is `matched: False` with `why`, never an
        exception, so the caller records what was observed.
        """
        _refuse_if_lab(fs_entity, "attach root folder", registry)
        from resource_explorer.egeria_ids import is_guid_reference
        from resource_explorer.private_publish import refuse_unsupported_private

        refuse_unsupported_private(registry, "filesystem", fs_entity.slug,
                                   name=fs_entity.display_name or fs_entity.slug)
        self.connect()

        cached = (fs_entity.egeria_asset_guid or "").strip()
        created = False
        if cached and is_guid_reference(cached):
            guid = cached
            read = self._read_back_by_guid(guid, expect_type=self.ROOT_FOLDER_TYPES)
            if not read["matched"] and read.get("unknown_guid"):
                guid, created = self._find_or_create_root_folder(fs_entity, registry)
                if registry and guid:
                    registry.set_filesystem_egeria_guid(fs_entity.slug, guid)
                read = self._read_back_by_guid(guid, expect_type=self.ROOT_FOLDER_TYPES)
        else:
            guid, created = self._find_or_create_root_folder(fs_entity, registry)
            if registry and guid:
                registry.set_filesystem_egeria_guid(fs_entity.slug, guid)
            read = self._read_back_by_guid(guid, expect_type=self.ROOT_FOLDER_TYPES)
        return {"guid": guid, "created": created, "note": self._attach_note if created else "", **read}

    def _read_back_by_guid(self, guid: str, expect_type: str | tuple[str, ...] | None = None) -> dict:
        """Read one element back from Egeria BY GUID. `matched` only when the answer's own header names that GUID
        and, when `expect_type` is given, its type is exactly that, or one of those. `unknown_guid` is True when Egeria said it
        holds no such element."""
        from resource_explorer.egeria_linkage import is_unknown_guid_error

        try:
            result = self._asset_maker.get_asset_by_guid(
                guid, body={"class": "GetRequestBody", "graphQueryDepth": 0}, output_format="JSON")
        except Exception as exc:  # noqa: BLE001 - what Egeria said is the observation
            unknown = is_unknown_guid_error(exc)
            why = ("Egeria does not hold an element with that GUID" if unknown
                   else f"the read-back could not be made: {exc}")
            return {"matched": False, "why": why, "qualified_name": "", "type_name": "", "unknown_guid": unknown}
        header = (result.get("elementHeader") or {}) if isinstance(result, dict) else {}
        props = (result.get("properties") or {}) if isinstance(result, dict) else {}
        got = header.get("guid", "")
        type_name = ((header.get("type") or {}).get("typeName") or "")
        base = {"qualified_name": props.get("qualifiedName", ""), "type_name": type_name, "unknown_guid": False}
        if got != guid:
            return {**base, "matched": False,
                    "why": (f"Egeria answered with a different element ({got})" if got
                            else "Egeria's answer did not name an element")}
        wanted = (expect_type,) if isinstance(expect_type, str) else expect_type
        if wanted and type_name not in wanted:
            return {**base, "matched": False,
                    "why": f"the element in Egeria is a {type_name or 'unnamed type'}, not a {wanted[0]}"}
        return {**base, "matched": True, "why": ""}

    def catalog_and_survey(
        self,
        fs_entity: FileSystemEntity,
        survey_data: dict,
        registry: ProjectRegistry | None = None,
    ) -> dict:
        """Catalog the filesystem root folder and data files in Egeria, then publish the survey report."""
        _refuse_if_lab(fs_entity, "catalog and survey", registry)
        # Interim (2026-10-13 review): no private (born-private) publish exists for file systems yet, so a file system
        # in a private investigation is refused here, before anything is written, recorded once per state.
        from resource_explorer.private_publish import refuse_unsupported_private

        refuse_unsupported_private(registry, "filesystem", fs_entity.slug,
                                   name=fs_entity.display_name or fs_entity.slug)
        self.connect()

        local_mount = fs_entity.local_mount_point.rstrip("/")
        canonical_mount = (fs_entity.canonical_mount_point or local_mount).rstrip("/")
        fs_name = fs_entity.display_name or fs_entity.slug

        # 1. Catalog/find the filesystem root folder (the File System Directory template; a FileFolder)
        fs_guid, _created = self._find_or_create_root_folder(fs_entity, registry)

        # Update registry GUID
        if registry and fs_guid:
            registry.set_filesystem_egeria_guid(fs_entity.slug, fs_guid)

        # 2. Catalog data files
        file_guids = {}
        #: rel_path -> why its look-up could not be made, so nothing was created for it. One file that
        #: cannot be checked is skipped and listed; it does not end the run (as `publish_sub_resources`).
        files_not_checked: dict[str, str] = {}
        inventory = survey_data.get("inventory", [])
        for file_info in inventory:
            if not file_info.get("is_data_file"):
                continue

            rel_path = file_info["file_path"]
            canonical_path = f"{canonical_mount}/{rel_path}"
            
            # Catalog/find the file asset
            try:
                file_guid = self._find_element_guid(canonical_path, type_name=self.DATA_FILE_TYPE)
            except EgeriaFileSystemSurveyorError as exc:
                files_not_checked[rel_path] = str(exc)
                log.warning("Data file %s not cataloged: %s", rel_path, exc)
                continue
            if not file_guid:
                try:
                    file_guid = self._create_data_file_asset(file_info, canonical_path, fs_entity.slug)
                    log.info(f"Created DataFile asset in Egeria for {rel_path}: {file_guid}")
                except Exception as exc:
                    log.warning(f"Could not catalog data file {rel_path} in Egeria: {exc}")
                    continue
            
            if file_guid:
                file_guids[rel_path] = file_guid

        # 3. Build local Annotation objects for SurveyReport
        annotations = []
        
        # Add ResourceMeasureAnnotation for filesystem walk stats
        from resource_explorer.surveyors.survey_report import (
            AnnotationType,
            ResourceMeasureAnnotation,
            SchemaAnalysisAnnotation,
        )
        
        annotations.append(
            ResourceMeasureAnnotation(
                summary=(
                    f"FileSystem scan: {survey_data['total_files']} files "
                    f"({survey_data['total_data_files']} data files), "
                    f"total size: {survey_data['total_size']}"
                ),
                analysis_step="FileSystemWalk",
                confidence=95,
                resource_properties={
                    "total_files": survey_data["total_files"],
                    "total_data_files": survey_data["total_data_files"],
                    "total_size_bytes": survey_data["total_size_bytes"],
                    "total_size": survey_data["total_size"],
                    "formats": survey_data.get("formats", {}),
                },
                json_properties={"source": "local-scan"},
            )
        )

        # Add SchemaAnalysisAnnotation for each profiled file
        for file_info in inventory:
            if not file_info.get("is_data_file") or "row_count" not in file_info:
                continue

            rel_path = file_info["file_path"]
            canonical_path = f"{canonical_mount}/{rel_path}"

            annotations.append(
                SchemaAnalysisAnnotation(
                    summary=(
                        f"{rel_path}: "
                        f"{file_info['row_count']:,} rows × {file_info['col_count']} columns"
                    ),
                    analysis_step="DataProfiling",
                    confidence=95,
                    schema_name=canonical_path,
                    schema_type=file_info["format"],
                    explanation=file_info.get("null_summary", ""),
                    json_properties={
                        "row_count": file_info["row_count"],
                        "col_count": file_info["col_count"],
                        "columns": file_info.get("columns", []),
                        "file_size": file_info["file_size"],
                    },
                )
            )

        # 4. Create and publish the SurveyReport
        surveyed_at = survey_data.get("surveyed_at") or datetime.utcnow().isoformat()
        qualified_name = f"SurveyReport::FileSystem::{fs_entity.slug}::{egeria_name_time(surveyed_at)}"
        body = {
            "class": "NewElementRequestBody",
            "parentGUID": fs_guid,
            "parentRelationshipTypeName": "ReportSubject",
            "properties": {
                "class": "AssetProperties",
                "typeName": "SurveyReport",
                "qualifiedName": qualified_name,
                "displayName": f"Survey: {fs_name}",
                "description": f"Automated walk and profile of filesystem {fs_name} at local mount {local_mount} run at {surveyed_at}.",
                "additionalProperties": {
                    "annotation_count": str(len(annotations)),
                    "file_count": str(survey_data["total_files"]),
                    "data_file_count": str(survey_data["total_data_files"]),
                    "total_size": str(survey_data["total_size"]),
                },
            },
        }

        report_guid = ""
        made = []
        try:
            report_guid = self._asset_maker.create_asset(body=body)
            log.info(f"Published SurveyReport in Egeria: {report_guid}")
            
            # Push annotations under the SurveyReport
            made = self._create_annotations(annotations, report_guid, fs_entity.slug, surveyed_at)
        except Exception as exc:
            log.warning(f"Failed to publish SurveyReport to Egeria: {exc}")

        effective_report_guid = report_guid or "local-only"

        # Update registry with Egeria published survey
        if registry:
            registry.add_filesystem_survey(
                fs_slug=fs_entity.slug,
                surveyed_at=surveyed_at,
                survey_data=survey_data,
                egeria_report_guid=effective_report_guid,
                source="egeria-published",
            )

        return {
            "filesystem_guid": fs_guid,
            "report_guid": effective_report_guid,
            "file_guids": file_guids,
            "files_not_checked": files_not_checked,
            # RE's own count (built and sent); Egeria's is `annotations_in_egeria` (GUIDs returned, None
            # when RE cannot tell), the same two names every producer uses.
            "annotation_count": len(annotations),
            "annotations_in_egeria": _published_count(made),
        }

    def publish_step_annotations(
        self,
        fs_entity: FileSystemEntity,
        survey_data: dict,
        registry: ProjectRegistry | None = None,
        *,
        declared_measures: dict | None = None,
    ) -> dict:
        """Guarded front door — see _publish_step_annotations for what this does.

        Everything below depends on the Egeria GUID RE cached for this
        filesystem. If Egeria no longer knows it, guard_linkage records the
        divergence and raises a named error naming the entity and the three
        resolutions, instead of the opaque SERVER_ERROR_500 that reached the UI
        verbatim before. See resource_explorer/egeria_linkage.py.
        """
        _refuse_if_lab(fs_entity, "survey annotations", registry)
        from resource_explorer.egeria_linkage import guard_linkage

        with guard_linkage(registry, "filesystem", fs_entity.slug,
                           fs_entity.display_name or fs_entity.slug,
                           fs_entity.egeria_asset_guid or ""):
            return self._publish_step_annotations(fs_entity, survey_data, registry,
                                                  declared_measures=declared_measures)

    def _publish_step_annotations(
        self,
        fs_entity: FileSystemEntity,
        survey_data: dict,
        registry: ProjectRegistry | None = None,
        *,
        declared_measures: dict | None = None,
    ) -> dict:
        """Publish RE-computed annotations to Egeria WITHOUT cataloging the filesystem
        root or any data files as a side effect.

        This is Resource Explorer's own file-system survey report (the project owner's ruling, 2026-10-28: a file
        system's chosen measures publish through it, not the root-folder publish). After the report's own annotations,
        so their indices and published names never move, it carries:

        * the derived steps' stored results for THIS walk (Files build steps 6 and 7: fs_change_rates, fs_duplicates,
          fs_activity, fs_permissions, fs_layout_signals; `walk_derived.report_annotations`), counts only. A result
          derived from another walk, or not measured, is not sent and is said in `derived.not_sent`;
        * then `declared_measures`, when a caller passes one: the publish table's chosen measures in
          `publish_table.annotations_for`'s shape (`{state, rows, annotations}`, index-aligned). Only the press that
          records proofs passes it; by default nothing is appended.

        The report is then read back by name (`_read_back_guids`): `read_back_guids` ({index: GUID}) is every
        annotation of this publish the read found, None when the report could not be read; `derived.sent` and
        `declared_measures.sent` each carry their annotation's qualifiedName and that GUID, or "" with why.

        Narrower counterpart to catalog_and_survey: that method also auto-catalogs
        the filesystem root folder and every data file it finds as new Egeria
        assets — not appropriate when a Survey Definition has already explicitly
        declared this step runs in RE. The filesystem must already be cataloged in
        Egeria (fs_entity.egeria_asset_guid set, or findable by canonical mount
        point); this method does not auto-catalog it.
        """
        # Interim (2026-10-13 review): no private (born-private) publish exists for file systems yet, so a file system
        # in a private investigation is refused here, before anything is written, recorded once per state.
        from resource_explorer.private_publish import refuse_unsupported_private

        refuse_unsupported_private(registry, "filesystem", fs_entity.slug,
                                   name=fs_entity.display_name or fs_entity.slug)
        self.connect()

        canonical_mount = (fs_entity.canonical_mount_point or fs_entity.local_mount_point).rstrip("/")
        fs_name = fs_entity.display_name or fs_entity.slug
        # The GUID RE holds first; else the root folder's own qualifiedName (the unique-name read, exact for THIS
        # file system); else a FileFolder whose pathName is the mount (a typed search). Two folders = unreadable.
        fs_guid = fs_entity.egeria_asset_guid or self._find_root_folder(fs_entity, registry)
        if not fs_guid:
            raise EgeriaFileSystemSurveyorError(
                f"FileSystem '{fs_name}' is not yet published to Egeria — cannot "
                "publish a Survey Definition step's results without an existing "
                "asset to attach the SurveyReport to."
            )

        from resource_explorer.surveyors.survey_report import (
            RequestForActionAnnotation,
            SchemaAnalysisAnnotation,
        )

        inventory = survey_data.get("inventory", [])

        # Files step 2: Resource Explorer's walk is published under Egeria's OWN folder-survey annotation types and
        # names ("Capture File Counts", "Profile File Types", "Inaccessible files" ...), so Egeria's folder survey and
        # this one read the same way. "Profile File Names to External Log" is never built. See
        # folder_survey_annotations.py for where every name was read in Egeria's source.
        from resource_explorer import file_reach
        from resource_explorer.surveyors.filesystem.folder_survey_annotations import folder_specs, to_annotations

        limits = survey_data.get("walk_limits") or {}
        reach = (survey_data.get("surveyed_by") or {}).get("reach") or {}
        report_sentence = survey_data.get("report_sentence") or reach.get("report_sentence") or "surveyed by Resource Explorer"
        envelope = {
            "surveyor": file_reach.SURVEYOR_RE,
            "reachChecked": reach.get("checked_at", ""),
            "walkCapped": str(bool(limits.get("capped"))).lower(),
            "walkLimits": (f"max depth {limits.get('max_depth')}, max entries {limits.get('max_entries')}"
                           if limits else "not recorded"),
        }
        if limits.get("capped"):
            envelope["walkCappedBy"] = ", ".join(limits.get("capped_reasons") or [])
        skipped_words = not_walked_words(limits)
        if skipped_words:
            envelope["notWalked"] = skipped_words
        # Files build step 1: the walk's extensions (folder bulk and depth, owner and mode, hashes, narratives) publish beside
        # Egeria's own types, as COUNTS ONLY (walk_extensions.extension_specs). A run that measured ONLY the extensions (beside an
        # Egeria-led folder survey) has none of the counts Egeria keeps, so the folder-survey specs are not built for it.
        from resource_explorer import walk_mount
        from resource_explorer.surveyors.filesystem.walk_extensions import extension_specs

        extensions_only = bool(survey_data.get("walk_extensions")) and not survey_data.get("surveyed_by")
        if survey_data.get("walk_extensions"):
            envelope["walkExtensions"] = "true"
            envelope["hashAlgorithm"] = (survey_data["walk_extensions"].get("hashing") or {}).get("algorithm", "")
            if limits.get("capped_words"):
                envelope["walkCappedAt"] = limits["capped_words"]
        specs = ([] if extensions_only else folder_specs(survey_data, directory_name=canonical_mount)) + extension_specs(
            survey_data, walk_mount.of_walk(survey_data, registry, fs_entity.slug))
        # measurementScope: how much of the tree this walk measured. On RE's own annotations and on the report; never
        # on a measure Egeria's folder survey also writes (`to_annotations`).
        scope = walk_scope(limits, envelope)
        envelope["measurementScope"] = scope
        annotations = to_annotations(specs, additional=envelope, scope=scope, root_path=canonical_mount)

        # Data profiling failures — RE-specific (no Egeria native equivalent),
        # surfaced so a run with many malformed files doesn't read as silent.
        # A folder survey (Files step 2) publishes counts only: no path or name leaves for Egeria, so the per-file
        # schema profiles and the profiling-failure paths below belong to the older walk that opened files.
        folder_survey = bool(survey_data.get("surveyed_by")) or extensions_only
        profiling_errors = [] if folder_survey else survey_data.get("profiling_errors", [])
        if profiling_errors:
            annotations.append(
                RequestForActionAnnotation(
                    summary=f"{len(profiling_errors)} data file(s) could not be schema-profiled",
                    analysis_step="DataProfiling",
                    confidence=95,
                    action_requested="Review the listed files — commonly malformed delimiters, missing optional parser dependencies (e.g. xlrd for legacy .xls), or empty files.",
                    json_properties={"errors": profiling_errors[:20]},
                )
            )

        for file_info in ([] if folder_survey else inventory):
            if not file_info.get("is_data_file") or "row_count" not in file_info:
                continue
            rel_path = file_info["file_path"]
            canonical_path = f"{canonical_mount}/{rel_path}"
            annotations.append(
                SchemaAnalysisAnnotation(
                    summary=(
                        f"{rel_path}: {file_info['row_count']:,} rows × {file_info['col_count']} columns"
                    ),
                    analysis_step="DataProfiling",
                    confidence=95,
                    schema_name=canonical_path,
                    schema_type=file_info["format"],
                    explanation=file_info.get("null_summary", ""),
                    json_properties={
                        "row_count": file_info["row_count"],
                        "col_count": file_info["col_count"],
                        "columns": file_info.get("columns", []),
                        "file_size": file_info["file_size"],
                    },
                )
            )

        # After the report's own annotations (their indices, and so their published names, do not move): the derived
        # steps' results for this walk, then the caller's declared measures.
        walk_run = (survey_data.get("walk_extensions") or {}).get("run_id") or survey_data.get("surveyed_at") or ""
        derived: dict = {"state": "not_read", "reason": "no registry", "annotations": [], "sent": [], "not_sent": []}
        if registry is not None:
            from resource_explorer.surveyors.filesystem.walk_derived import report_annotations

            derived = report_annotations(registry, fs_entity.slug, walk_run)
        derived_start = len(annotations)
        annotations.extend(derived["annotations"])
        declared = declared_measures if declared_measures is not None else {"state": "not_asked", "rows": [],
                                                                            "annotations": []}
        declared_start = len(annotations)
        annotations.extend(declared.get("annotations") or [])

        surveyed_at = survey_data.get("surveyed_at") or datetime.utcnow().isoformat()
        qualified_name = f"SurveyReport::FileSystem::{fs_entity.slug}::{egeria_name_time(surveyed_at)}"
        body = {
            "class": "NewElementRequestBody",
            "parentGUID": fs_guid,
            "parentRelationshipTypeName": "ReportSubject",
            "properties": {
                "class": "AssetProperties",
                "typeName": "SurveyReport",
                "qualifiedName": qualified_name,
                "displayName": f"Survey: {fs_name}",
                "description": (
                    (f"Resource Explorer's measures of {fs_name} run at {surveyed_at} · {report_sentence}" if extensions_only
                     else f"Folder survey of {fs_name} run at {surveyed_at} · {report_sentence}")
                    + (f" · {limits.get('capped_words') or 'capped'} ({envelope['walkCappedBy']}): not the whole tree"
                       if limits.get("capped") else "")
                    + (f" · {skipped_words}" if skipped_words else "")
                ),
                "additionalProperties": {
                    "annotation_count": str(len(annotations)),
                    "file_count": str(survey_data["total_files"]),
                    "data_file_count": str(survey_data["total_data_files"]),
                    **{k: str(v) for k, v in envelope.items()},
                },
            },
        }
        # Resumable (C3), the pattern of `publish_file_profiles`: this walk's report is read FIRST by its qualifiedName
        # and reused when it is there, created only when it is absent. Each annotation has a stable name of its own
        # (`annotation_qualified_name`), so the report's annotations are read once and only those it does not hold are
        # created; a press with nothing new creates nothing. A report that cannot be read is not "empty": every
        # annotation is then looked up by name (`publish_annotations`) and none is created blind.
        report_guid = self._find_element_guid(qualified_name, type_name="SurveyReport", qualified_name=True)
        reused = bool(report_guid)
        if not reused:
            report_guid = self._asset_maker.create_asset(body=body)
            log.info(f"Published SurveyReport in Egeria: {report_guid}")
        else:
            log.info(f"Reusing the SurveyReport already in Egeria for this walk: {report_guid}")
        names = self._annotation_names(annotations, fs_entity.slug, surveyed_at)
        # What a reused report already holds of this publish, by name or by subject (`match_read_back`): an
        # annotation Egeria updated keeps its first survey's name, so a name alone would read it as missing.
        held = self._held_annotations(report_guid, annotations, names) if reused else None
        pending = len(annotations) if held is None else sum(1 for i in range(len(annotations)) if i not in held)
        stale = self._stale_layout_results(report_guid, annotations, held) if held else {}
        nothing_new = reused and held is not None and pending == 0 and not stale
        if nothing_new:
            made = [held[i] for i in range(len(annotations))]
        else:
            made = (self._create_annotations(annotations, report_guid, fs_entity.slug, surveyed_at)
                    if pending or not stale else [held.get(i) for i in range(len(annotations))])
            self._update_layout_results(annotations, names, stale)
        landed = _published_count(made)
        # "Published" is what landed, read back: the SurveyReport must read back from Egeria by its GUID, and the count is
        # the GUIDs Egeria returned (`annotations_in_egeria`), not the number RE built.
        read_back = self._read_back_by_guid(report_guid, expect_type="SurveyReport")
        guids = self._read_back_guids(report_guid, annotations, fs_entity.slug, surveyed_at, created=made)
        if guids:
            # A layout result is updated in place, so finding it is not proof: it must say what was sent (paths taken back
            # are really gone). One that does not is not read back.
            for i in self._stale_layout_results(report_guid, annotations, guids):
                guids.pop(i)
        proof = {"report_guid": report_guid, "report_reused": reused, "nothing_new": nothing_new,
                 # what this press asked Egeria to add: all of it for a new report; None when a reused report could not be read
                 "added": len(annotations) if not reused else (0 if nothing_new else (None if held is None else pending)),
                 "annotation_count": len(annotations), "annotations_in_egeria": landed,
                 "report_read_back": bool(read_back.get("matched")),
                 "read_back_why": read_back.get("why", ""), "at": datetime.utcnow().isoformat(),
                 "read_back_guids": guids,
                 "derived": {"state": derived["state"], **({"reason": derived["reason"]} if derived.get("reason") else {}),
                             "sent": self._with_guids(derived["sent"], derived["annotations"], derived_start, guids,
                                                      fs_entity.slug, surveyed_at),
                             "not_sent": derived["not_sent"]},
                 "declared_measures": {"state": declared.get("state", ""),
                                       **({"reason": declared["reason"]} if declared.get("reason") else {}),
                                       **({"not_built": declared["not_built"]} if declared.get("not_built") else {}),
                                       # the route and type the row writes as: the proof row keeps them
                                       "sent": self._with_guids([{**r, "route": (r.get("writes_as") or {}).get("route", ""),
                                                                  "type": (r.get("writes_as") or {}).get("type", "")}
                                                                 for r in declared.get("rows") or []],
                                                                declared.get("annotations") or [],
                                                                declared_start, guids, fs_entity.slug, surveyed_at)}}

        if registry and not nothing_new:
            # A press that sent nothing leaves the stored proof of the press that did: it is still the truth.
            registry.add_filesystem_survey(
                fs_slug=fs_entity.slug,
                surveyed_at=surveyed_at,
                survey_data={**survey_data, "published_to_egeria": proof},
                egeria_report_guid=report_guid,
                source="egeria-published",
            )

        return {"filesystem_guid": fs_guid, **proof}

    def _stale_layout_results(self, report_guid: str, annotations: list, held: dict[int, str]) -> dict[int, str]:
        """{index: GUID} of the layout results the report holds that do not say what this publish says. A report that
        cannot be read makes every one of them stale: unknown is not "up to date"."""
        from resource_explorer.surveyors.survey_report import AnnotationType

        mine = {i: g for i, g in held.items()
                if getattr(annotations[i], "annotation_type", None) == AnnotationType.DIRECTORY_STRUCTURE}
        if not mine:
            return {}
        there = {a.get("guid"): a for a in self._report_annotations(report_guid) or []}
        return {i: g for i, g in mine.items()
                if (there.get(g) or {}).get("json_properties") != annotations[i].json_properties
                or (there.get(g) or {}).get("conformance_score") != annotations[i].conformance_score}

    def _update_layout_results(self, annotations: list, names: list[str], stale: dict[int, str]) -> None:
        """Bring each stale layout result up to date where it is, by GUID: the next Publish applies the current choice, for
        the same walk too. The qualifiedName stays the one it was created with."""
        for i, guid in stale.items():
            props = {k: v for k, v in self._build_annotation_props(annotations[i], names[i]).items() if k != "qualifiedName"}
            try:
                self._discovery.update_annotation(guid, {"class": "UpdateElementRequestBody", "mergeUpdate": True,
                                                         "properties": props})
            except Exception as exc:  # noqa: BLE001 -- the read-back that follows finds it unchanged and says so
                log.warning("layout result %s could not be updated: %s", guid, exc)

    def _annotation_names(self, annotations: list, fs_slug: str, surveyed_at: str) -> list[str]:
        """The published name of each annotation, in order: the names `_create_annotations` gives them."""
        from resource_explorer.surveyors.survey_report import annotation_qualified_name

        prefix = f"Annotation::FileSystem::{fs_slug}::{egeria_name_time(surveyed_at)}"
        return [annotation_qualified_name(prefix, i, a) for i, a in enumerate(annotations)]

    def _held_annotation_names(self, report_guid: str) -> dict[str, str] | None:
        """{qualifiedName: GUID} of every annotation the report holds, or None when it could not be read to its end
        (unknown, never "holds none"). A press that finds one of its names missing creates it again; when Egeria already
        holds that measure or finding under an earlier name, #9500 updates it, so nothing is duplicated."""
        every = self._report_annotations(report_guid)
        if every is None:
            return None
        return {a.get("qualified_name"): a.get("guid") or "" for a in every}

    def _held_annotations(self, report_guid: str, annotations: list, names: list[str]) -> dict[int, str] | None:
        """{index: GUID} of each of these annotations the report already holds, by name or by subject
        (`annotation_props.match_read_back`), or None when it could not be read to its end (unknown, never "holds
        none")."""
        from resource_explorer.surveyors.annotation_props import match_read_back

        every = self._report_annotations(report_guid)
        if every is None:
            return None
        return match_read_back(every, annotations, names)

    def _report_annotations(self, report_guid: str) -> list[dict] | None:
        """Every annotation under the report (`egeria_survey_reader.reported_annotations`), paged to its end, or None
        when the read could not be made to the end (unknown, never zero)."""
        from resource_explorer.surveyors.egeria_survey_reader import reported_annotations

        try:
            return reported_annotations(self._metadata_expert_client(), report_guid)
        except Exception as exc:  # noqa: BLE001 -- unknown, said as unknown
            log.warning("could not read every annotation under report %s: %s", report_guid, exc)
            return None

    def _read_back_guids(self, report_guid: str, annotations: list, fs_slug: str, surveyed_at: str, *,
                         created: list | None = None) -> dict | None:
        """{index: GUID} for every annotation of this publish a READ of the report found: by its published name, by the
        GUID its create returned when the report holds it, or by its annotationType and subject
        (`annotation_props.match_read_back`); None when the report could not be read. A GUID a create returned counts
        only when the report read holds it: a create that answered has not proved the element is there. By name alone,
        an annotation Egeria updated (one measure, one history) would read as missing: it keeps its first name."""
        from resource_explorer.surveyors.annotation_props import match_read_back

        every = self._report_annotations(report_guid) if report_guid else None
        if every is None:
            return None
        return match_read_back(every, annotations, self._annotation_names(annotations, fs_slug, surveyed_at),
                               created=created)

    @staticmethod
    def _with_guids(rows: list[dict], annotations: list, start: int, guids: dict | None, fs_slug: str,
                    surveyed_at: str) -> list[dict]:
        """Each appended row with its annotation's qualifiedName and the GUID the report read found ("" with why)."""
        from resource_explorer.surveyors.survey_report import annotation_qualified_name

        prefix = f"Annotation::FileSystem::{fs_slug}::{egeria_name_time(surveyed_at)}"
        out = []
        for i, (row, ann) in enumerate(zip(rows, annotations)):
            idx = start + i
            guid = (guids or {}).get(idx, "")
            out.append({**{k: v for k, v in row.items() if isinstance(v, (str, int, float, bool)) or v is None},
                        "qualified_name": annotation_qualified_name(prefix, idx, ann), "guid": guid,
                        "why": "" if guid else ("the report could not be read back" if guids is None
                                                else "not found on the report when it was read back")})
        return out

    def publish_file_profiles(self, fs_entity: FileSystemEntity, run_id: str, specs: list[dict],
                              registry: ProjectRegistry | None = None) -> dict:
        """Files build step 5: Resource Explorer's column profiles as one ResourceProfileAnnotation per column under RE's own
        SurveyReport, "surveyed by Resource Explorer". Egeria's own CSV reports are Egeria's and are never republished here.
        `specs` come from `file_profiles.publish_specs` (each carries its own `additional`: file, column, sampleRatio,
        statsSource). The proof (what landed, read back) is kept on a `file_profiles_publish` step_runs row for `run_id`.

        Resumable: the report is read FIRST by its qualifiedName (the unique-name read, typed SurveyReport) and reused
        when it is there, and each annotation is read first by its own qualifiedName (`publish_annotations`), so a
        second press after a partial publish adds only the missing annotations and never a second report. The proof
        names, per annotation, the column and the GUID Egeria holds for it ('' when it did not land), and is
        `complete` only when every annotation is in Egeria and the report was read back."""
        _refuse_if_lab(fs_entity, "file profiles", registry)
        from resource_explorer.egeria_linkage import guard_linkage
        from resource_explorer.private_publish import refuse_unsupported_private
        from resource_explorer.surveyors.filesystem import file_profiles as fp
        from resource_explorer.surveyors.survey_report import ResourceProfileAnnotation

        refuse_unsupported_private(registry, "filesystem", fs_entity.slug, name=fs_entity.display_name or fs_entity.slug)
        with guard_linkage(registry, "filesystem", fs_entity.slug, fs_entity.display_name or fs_entity.slug,
                           fs_entity.egeria_asset_guid or ""):
            self.connect()
            fs_name = fs_entity.display_name or fs_entity.slug
            fs_guid = fs_entity.egeria_asset_guid
            if not fs_guid:
                raise EgeriaFileSystemSurveyorError(
                    f"FileSystem '{fs_name}' is not yet published to Egeria — there is no asset to attach the report to.")
            annotations = [ResourceProfileAnnotation(
                summary=s["summary"], analysis_step=s["analysis_step"], annotation_type_name=s["annotation_type_name"],
                explanation=s["explanation"], value_count=dict(s["value_count"]),
                additional_properties={"surveyor": "Resource Explorer", **s["additional"]}) for s in specs]
            qualified_name = f"SurveyReport::FileSystem::{fs_entity.slug}::file_profiles::{run_id}"
            body = {
                "class": "NewElementRequestBody", "parentGUID": fs_guid, "parentRelationshipTypeName": "ReportSubject",
                "properties": {
                    "class": "AssetProperties", "typeName": "SurveyReport", "qualifiedName": qualified_name,
                    "displayName": f"Data-file profiles: {fs_name}",
                    "description": f"Data-file column profiles of {fs_name} run at {run_id} · surveyed by Resource Explorer",
                    "additionalProperties": {"annotation_count": str(len(annotations)), "step": fp.STEP_KEY,
                                             "surveyor": "Resource Explorer"},
                },
            }
            report_guid = self._find_element_guid(qualified_name, type_name="SurveyReport", qualified_name=True)
            reused = bool(report_guid)
            if not reused:
                report_guid = self._asset_maker.create_asset(body=body)
            made = self._create_annotations(annotations, report_guid, fs_entity.slug, f"file_profiles::{run_id}")
            read_back = self._read_back_by_guid(report_guid, expect_type="SurveyReport")
            landed = _published_count(made)
            per = [{"file": s["additional"].get("filePath", ""), "column": s["additional"].get("columnName", ""),
                    "guid": (made[i] or "") if isinstance(made, list) and i < len(made) else ""}
                   for i, s in enumerate(specs)]
            proof = {"report_guid": report_guid, "report_reused": reused, "annotation_count": len(annotations),
                     "annotations_in_egeria": landed, "report_read_back": bool(read_back.get("matched")),
                     "read_back_why": read_back.get("why", ""), "annotations": per,
                     "complete": bool(read_back.get("matched")) and landed == len(annotations),
                     "at": datetime.utcnow().isoformat()}
        if registry:
            registry.record_step_run(fs_entity.slug, fp.PUBLISH_STEP_KEY, run_id, entity_type="filesystem",
                                     source="egeria-published", executor="local", metrics=proof)
        return proof

    def publish_fingerprints(self, fs_entity: FileSystemEntity, registry: ProjectRegistry | None = None, *,
                             limit: int | None = None) -> dict:
        """The content hashes of the newest walk that kept hashes (T71-3a: the default walk keeps none) as Egeria FingerprintAnnotations (`fingerprint`, `fingerprintAlgorithm`
        "SHA-256"), each attached to its file's DataFile element (`AssociatedAnnotation`), under RE's own SurveyReport
        for the walk, `SurveyReport::FileSystem::<slug>::fingerprints::<walk>`, "surveyed by Resource Explorer".

        What is sent is `walk_fingerprints.candidates` (never an object store's checksum, never a hash older than its
        file, data files only) whose DataFile element Egeria holds, looked up by the file's path as the data-file
        catalog writes it. No path, name or folder goes into Egeria: the annotation's name is the check and the
        DataFile's GUID, and its link says which file. A file with no DataFile element is counted, not sent.

        Resumable: the report is read by its qualifiedName first and reused, the annotations it holds are read once and
        not created again, and at most `limit` (`walk_fingerprints.MAX_PER_PRESS`) are created per press, in path order;
        the next press continues. Every annotation the report holds is linked once (`link_once`), so a press that was
        interrupted between a create and its link links it next time."""
        _refuse_if_lab(fs_entity, "fingerprints", registry)
        from resource_explorer.egeria_linkage import guard_linkage
        from resource_explorer.private_publish import refuse_unsupported_private
        from resource_explorer.surveyors.filesystem import walk_fingerprints as wf
        from resource_explorer.surveyors.survey_report import FingerprintAnnotation

        limit = wf.MAX_PER_PRESS if limit is None else int(limit)
        fs_name = fs_entity.display_name or fs_entity.slug
        refuse_unsupported_private(registry, "filesystem", fs_entity.slug, name=fs_name)
        picked = wf.candidates(registry, fs_entity.slug)
        with guard_linkage(registry, "filesystem", fs_entity.slug, fs_name, fs_entity.egeria_asset_guid or ""):
            self.connect()
            fs_guid = fs_entity.egeria_asset_guid
            if not fs_guid:
                raise EgeriaFileSystemSurveyorError(
                    f"FileSystem '{fs_name}' is not yet published to Egeria — there is no asset to attach the report to.")
            run_id = picked["run_id"]
            canonical_mount = (fs_entity.canonical_mount_point or fs_entity.local_mount_point).rstrip("/")
            not_sent: dict[str, int] = dict(picked["refused"])
            when = f"fingerprints::{run_id}"
            qualified_name = f"SurveyReport::FileSystem::{fs_entity.slug}::{when}"
            report_guid = (self._find_element_guid(qualified_name, type_name="SurveyReport", qualified_name=True)
                           if picked["files"] else "")
            reused = bool(report_guid)
            held = self._held_annotation_names(report_guid) if reused else {}

            def fingerprint(f: dict, data_file: str):
                return FingerprintAnnotation(
                    summary="SHA-256 fingerprint of a data file's content", analysis_step="content_hash",
                    annotation_type_name=DATA_FILE_CONTENT_FINGERPRINT, confidence=100, check_name="content_hash",
                    item_key=data_file, fingerprint=f["fingerprint"], fingerprint_algorithm=wf.ALGORITHM,
                    explanation=wf.BASIS, described_element_guid=data_file,
                    additional_properties={"surveyor": "Resource Explorer", "derivedFromWalk": run_id, "hashAsOf": run_id})

            # The Egeria look-ups are bounded to the files this press will create (`limit`), in path order: a file whose
            # fingerprint the report already holds costs its look-up and is passed; once `limit` are to be created, the
            # rest are counted "not looked at this press" and the next press continues (never every hashed file).
            found: list[tuple[dict, str]] = []
            annotations: list = []
            todo: list[int] = []
            files = picked["files"]
            for k, f in enumerate(files):
                if len(todo) >= limit:
                    not_sent[wf.NOT_LOOKED] = len(files) - k
                    break
                try:
                    data_file = self._find_element_guid(f"{canonical_mount}/{f['path']}", type_name=self.DATA_FILE_TYPE)
                except EgeriaFileSystemSurveyorError:
                    not_sent[wf.NOT_CHECKED] = not_sent.get(wf.NOT_CHECKED, 0) + 1
                    continue
                if not data_file:
                    not_sent[wf.NO_DATA_FILE] = not_sent.get(wf.NO_DATA_FILE, 0) + 1
                    continue
                found.append((f, data_file))
                annotations.append(fingerprint(f, data_file))
                name = self._annotation_names([annotations[-1]], fs_entity.slug, when)[0]
                if held is None or name not in held:
                    todo.append(len(annotations) - 1)
            if todo and not reused:
                report_guid = self._asset_maker.create_asset(body={
                    "class": "NewElementRequestBody", "parentGUID": fs_guid, "parentRelationshipTypeName": "ReportSubject",
                    "properties": {
                        "class": "AssetProperties", "typeName": "SurveyReport", "qualifiedName": qualified_name,
                        "displayName": f"Content fingerprints: {fs_name}",
                        "description": (f"SHA-256 fingerprints of {fs_name}'s cataloged data files from the walk of "
                                        f"{run_id} · surveyed by Resource Explorer"),
                        "additionalProperties": {"step": "file_fingerprints", "surveyor": "Resource Explorer",
                                                 "derivedFromWalk": run_id}}})
            names = self._annotation_names(annotations, fs_entity.slug, when)
            made = self._create_annotations([annotations[i] for i in todo], report_guid, fs_entity.slug, when) if todo else []
            guid_of = {i: (held or {}).get(n, "") for i, n in enumerate(names)}
            for k, i in enumerate(todo):
                guid_of[i] = (made[k] or "") if isinstance(made, list) and k < len(made) else ""
            links = self._link_to_data_files(
                [(guid_of[i], data_file) for i, (_, data_file) in enumerate(found) if guid_of.get(i)],
                label="content fingerprint", description="SHA-256 fingerprint of this data file's content",
                what="from a data file to its content fingerprint")
            added = _published_count(made) or 0
            proof = {"run_id": run_id, "state": picked["state"], "newest_run_id": picked.get("newest_run_id", run_id),
                     "older_than_newest": bool(picked.get("older_than_newest")),
                     "report_guid": report_guid, "report_reused": reused,
                     "hashed_data_files": len(picked["files"]), "sent": len(found), "added": added,
                     "already_in_egeria": len(annotations) - len(todo),
                     "not_looked_at": not_sent.get(wf.NOT_LOOKED, 0),
                     "nothing_new": bool(annotations) and not todo,
                     "annotations_in_egeria": sum(1 for g in guid_of.values() if g), "links": links,
                     "not_sent": not_sent, "not_sent_paths": picked["refused_paths"],
                     "at": datetime.utcnow().isoformat()}
            proof["words"] = wf.words(proof)
        if registry and run_id:
            registry.record_step_run(fs_entity.slug, "file_fingerprints_publish", run_id, entity_type="filesystem",
                                     source="egeria-published", executor="local", metrics=proof)
        return proof

    def publish_confirmed_data_classes(self, fs_entity: FileSystemEntity, run_id: str, confirmed: list[dict],
                                       registry: ProjectRegistry | None = None) -> dict:
        """Each data-class match a person confirmed on Curate is one `DataClassAnnotation`
        (`DataClassAnnotationProperties.candidateDataClassGUIDs`, the type and builder shape
        `database/column_profile_step._data_class_annotation` writes for a database column, created with pyegeria's
        `DataDiscovery.create_annotation`) under RE's own SurveyReport for the match run,
        `SurveyReport::FileSystem::<slug>::class_match::<run>`, "surveyed by Resource Explorer". It is NOT a
        classification or a DataClassDefinition link: the link from the column itself, once Egeria lists it, is
        `file_column_links`'.

        The annotation's shape:

        * the file is named by its DataFile element when Egeria holds one: the annotation is linked to it
          (`AssociatedAnnotation`, once) and carries no path. Otherwise by its path relative to the file system's root,
          never an absolute path (an absolute one is not sent). A file whose look-up could not be made is not sent;
        * `jsonProperties` carry the column, the data class, the match's verdict, its sampled conformance and value
          coverage (fractions), how it sampled (strategy, rows, when), when it was confirmed and the match run. Never a
          sampled value, and never the person who confirmed it;
        * no `matchingValues` or `nonMatchingValues`: Resource Explorer holds fractions, not counts.

        Resumable exactly as the walk publish is: the report is read by its qualifiedName first and reused; each
        annotation has a stable name (`data_class_match` + the DataFile's GUID or the relative path, + the column), the
        report's annotations are read once, and only those it does not hold are created. A match the report already
        holds under its relative path, whose file has since been cataloged, is not created again under the DataFile:
        it is counted ("published before its data file was cataloged") and stays as it is. A rejected, unreviewed or
        no-longer-proposed match is never in `confirmed`; a confirmed match with no data-class GUID is said in
        `not_sent`, never sent blind."""
        proof = self._publish_confirmed_columns(fs_entity, run_id, confirmed, registry, DATA_CLASS_COLUMNS)
        if registry:
            registry.record_step_run(fs_entity.slug, "file_data_class_match_publish", run_id, entity_type="filesystem",
                                     source="egeria-published", executor="local", metrics=proof)
        return proof

    def publish_confirmed_terms(self, fs_entity: FileSystemEntity, run_id: str, confirmed: list[dict], registry) -> dict:
        """Publish confirmed glossary terms the same way, as `SemanticAnnotation`s. `glossary_terms` keeps the proof."""
        return self._publish_confirmed_columns(fs_entity, run_id, confirmed, registry, TERM_COLUMNS)

    def _publish_confirmed_columns(self, fs_entity: FileSystemEntity, run_id: str, confirmed: list[dict],
                                   registry: ProjectRegistry | None, kind: ConfirmedColumns) -> dict:
        """What a person confirmed about columns of files, one annotation each. `kind` says what: data classes or glossary
        terms. `publish_confirmed_data_classes` says how each is written, named and resumed."""
        _refuse_if_lab(fs_entity, kind.what, registry)
        from pathlib import PurePosixPath

        from resource_explorer.egeria_linkage import guard_linkage
        from resource_explorer.private_publish import refuse_unsupported_private

        refuse_unsupported_private(registry, "filesystem", fs_entity.slug, name=fs_entity.display_name or fs_entity.slug)
        with guard_linkage(registry, "filesystem", fs_entity.slug, fs_entity.display_name or fs_entity.slug,
                           fs_entity.egeria_asset_guid or ""):
            self.connect()
            fs_name = fs_entity.display_name or fs_entity.slug
            fs_guid = fs_entity.egeria_asset_guid
            if not fs_guid:
                raise EgeriaFileSystemSurveyorError(
                    f"FileSystem '{fs_name}' is not yet published to Egeria — there is no asset to attach the report to.")
            canonical_mount = (fs_entity.canonical_mount_point or fs_entity.local_mount_point).rstrip("/")
            not_sent, sendable, data_files = [], [], {}
            for c in confirmed:
                if not c.get(kind.guid_field):
                    not_sent.append({"key": c["key"], "why": kind.no_guid_words})
                    continue
                if PurePosixPath(c["file"]).is_absolute():
                    not_sent.append({"key": c["key"], "why": "the file's path is not relative to the file system's root"})
                    continue
                if c["file"] not in data_files:
                    try:
                        data_files[c["file"]] = self._find_element_guid(f"{canonical_mount}/{c['file']}",
                                                                        type_name=self.DATA_FILE_TYPE)
                    except EgeriaFileSystemSurveyorError:
                        data_files[c["file"]] = None
                if data_files[c["file"]] is None:
                    not_sent.append({"key": c["key"], "why": "the file's data-file entry in Egeria could not be looked up"})
                    continue
                sendable.append(c)
            annotations, linked_to = [], []
            for c in sendable:
                data_file = data_files[c["file"]]
                annotations.append(kind.annotation(c, data_file or "", run_id))
                linked_to.append(data_file or "")
            qualified_name = f"SurveyReport::FileSystem::{fs_entity.slug}::{kind.report_part}::{run_id}"
            report_guid = self._find_element_guid(qualified_name, type_name="SurveyReport", qualified_name=True)
            reused = bool(report_guid)
            if annotations and not reused:
                report_guid = self._asset_maker.create_asset(body={
                    "class": "NewElementRequestBody", "parentGUID": fs_guid, "parentRelationshipTypeName": "ReportSubject",
                    "properties": {
                        "class": "AssetProperties", "typeName": "SurveyReport", "qualifiedName": qualified_name,
                        "displayName": f"{kind.title}: {fs_name}",
                        "description": f"{kind.title} a person confirmed for {fs_name}, {kind.run_word} {run_id} · surveyed by Resource Explorer",
                        "additionalProperties": {"annotation_count": str(len(annotations)), "step": kind.step,
                                                 "surveyor": "Resource Explorer"}}})
            held = self._held_annotation_names(report_guid) if (annotations and reused) else {}
            names = self._annotation_names(annotations, fs_entity.slug, f"{kind.report_part}::{run_id}")
            earlier, unknown = self._published_under_path(sendable, linked_to, names, held, reused, fs_entity.slug, run_id, kind)
            for i in sorted(unknown):
                not_sent.append({"key": sendable[i]["key"],
                                 "why": "whether it was published under its path before could not be read"})
            keep = [i for i in range(len(sendable)) if i not in earlier and i not in unknown]
            todo = [i for i in keep if held is None or names[i] not in held]
            made_kept = (self._create_annotations([annotations[i] for i in keep], report_guid, fs_entity.slug,
                                                  f"{kind.report_part}::{run_id}")
                         if todo else [(held or {}).get(names[i]) for i in keep])
            made = [""] * len(sendable)
            for k, i in enumerate(keep):
                made[i] = (made_kept[k] or "") if isinstance(made_kept, list) and k < len(made_kept) else ""
            guids = list(made)
            links = self._link_to_data_files(
                [(g, f) for g, f in zip(guids, linked_to) if g and f], label=kind.link_label,
                description=f"{kind.one} a person confirmed for a column of this data file",
                what=f"from a data file to its confirmed {kind.link_what}")
            per = [{"key": sendable[i]["key"], "guid": guids[i], "data_file": linked_to[i],
                    **({"why": PUBLISHED_UNDER_PATH} if i in earlier else {})} for i in range(len(sendable))]
            n_earlier = len(earlier)
            proof = {"report_guid": report_guid, "report_reused": reused, "confirmed": len(confirmed),
                     "sent": len(keep), "added": len(todo), "nothing_new": bool(sendable) and not todo,
                     "annotations_in_egeria": _published_count([made[i] for i in keep]) if keep else 0,
                     "annotations": per, "attached_to_data_files": sum(1 for i in keep if linked_to[i]),
                     "links": links, "published_under_path": n_earlier,
                     "words": (f"{n_earlier:,} match was published before its data file was cataloged; it stays under "
                               "its path" if n_earlier == 1 else
                               f"{n_earlier:,} matches were published before their data file was cataloged; they stay "
                               "under their path") if n_earlier else "",
                     "not_sent": not_sent, "at": datetime.utcnow().isoformat()}
        return proof

    def _published_under_path(self, sendable: list[dict], linked_to: list[str], names: list[str],
                              held: dict | None, reused: bool, fs_slug: str, run_id: str, kind: ConfirmedColumns) -> tuple[set[int], set[int]]:
        """(the matches now named by a DataFile that this report already holds under their relative path, the ones for
        which that could not be read). Such a match was published before its file was cataloged: it is not created a
        second time under the DataFile's identity, and the old one is not removed (deletes are not part of a publish).
        A new report holds nothing, so nothing is read for it."""
        from types import SimpleNamespace

        earlier: set[int] = set()
        unknown: set[int] = set()
        if not reused:
            return earlier, unknown
        by_path = self._annotation_names(
            [SimpleNamespace(check_name=kind.check, item_key=kind.item_key(c, c["file"])) for c in sendable],
            fs_slug, f"{kind.report_part}::{run_id}")
        for i, data_file in enumerate(linked_to):
            if not data_file or (held is not None and names[i] in held):
                continue
            if held is not None:
                if by_path[i] in held:
                    earlier.add(i)
                continue
            try:
                if self._find_element_guid(by_path[i], qualified_name=True):
                    earlier.add(i)
            except EgeriaFileSystemSurveyorError:
                unknown.add(i)
        return earlier, unknown

    def _link_to_data_files(self, pairs: list[tuple[str, str]], *, label: str, description: str, what: str) -> dict:
        """One `AssociatedAnnotation` from each annotation to its DataFile element ((annotation GUID, DataFile GUID)
        pairs), made once (`link_once`: a link that exists is not made again). Counts by outcome; never raises. The
        body names no file: the link itself says which."""
        from resource_explorer.egeria_link_once import ALREADY_LINKED, COULD_NOT_CHECK, LINKED, link_once
        from resource_explorer.surveyors.database.egeria_reference_catalog import build_associated_annotation_body

        counts = {"linked": 0, "already_linked": 0, "not_checked": 0, "failed": 0}
        if not pairs:
            return counts
        expert = self._metadata_expert_client()
        body = build_associated_annotation_body(label=label, description=description)
        for ann_guid, data_file in pairs:
            outcome = link_once(
                expert, relationship_type="AssociatedAnnotation", read_guid=ann_guid, read_end=2, far_guid=data_file,
                what=what, create=lambda a=ann_guid, c=data_file: self._discovery.link_annotation_to_described_element(
                    a, c, body=body))
            counts[{LINKED: "linked", ALREADY_LINKED: "already_linked",
                    COULD_NOT_CHECK: "not_checked"}.get(outcome.outcome, "failed")] += 1
        return counts

    def request_action_for_finding(self, fs_entity: FileSystemEntity, found: dict, requested_by: str,
                                   registry: ProjectRegistry | None = None) -> dict:
        """TR-87: ONE RequestForActionAnnotation for ONE file-system finding, pressed by a person (`found` is
        `fs_findings.reread`'s answer: the finding as the stored result of that step run holds it).

        The report is RE's own, one per step run: `SurveyReport::FileSystem::<slug>::<step>::<step run>`, found by its
        qualifiedName and reused, ReportSubject -> the file system's asset. The annotation has a stable name from the
        finding key; the report's annotations are read once (`_held_annotation_names`) and a held one is never created
        again: `nothing_new` and the existing GUID. A held list that could not be read to its end is unknown, and an
        unknown list creates nothing. Same `refuse_unsupported_private` and `guard_linkage` as the TR-86 publish."""
        _refuse_if_lab(fs_entity, "request for action", registry)
        from resource_explorer.egeria_linkage import guard_linkage
        from resource_explorer.private_publish import refuse_unsupported_private
        from resource_explorer.surveyors.survey_report import RequestForActionAnnotation

        spec, key, run, count = found["spec"], found["key"], found["run_id"], found["count"]
        fs_name = fs_entity.display_name or fs_entity.slug
        refuse_unsupported_private(registry, "filesystem", fs_entity.slug, name=fs_name)
        with guard_linkage(registry, "filesystem", fs_entity.slug, fs_name, fs_entity.egeria_asset_guid or ""):
            self.connect()
            fs_guid = fs_entity.egeria_asset_guid
            if not fs_guid:
                raise EgeriaFileSystemSurveyorError(
                    f"FileSystem '{fs_name}' is not yet published to Egeria — there is no asset to attach the report to.")
            at = datetime.now(timezone.utc).isoformat()
            props = {"step": spec.step, "finding": spec.finding, "run": run, "asOf": found.get("as_of", ""),
                     "count": count, "requestedBy": requested_by, "requestedAt": at}
            if spec.publishes_names and found.get("files"):     # TR-109 W1: the sender's own guard, whatever the caller handed it
                props["files"] = list(found["files"])
                if found.get("more"):
                    props["files"].append(f"and {found['more']} more")
            annotation = RequestForActionAnnotation(
                summary=f"{count:,} {spec.unit} on {fs_name} ({spec.step_name}, run {run})",
                analysis_step=spec.step, annotation_type_name="FileSystemFindingRequest", confidence=100,
                check_name=f"fs_finding_rfa::{spec.finding}", item_key=key,
                action_requested=spec.action, action_target_name=self._root_folder_name(fs_entity, fs_guid),
                explanation=(f"Requested by {requested_by} on {at} from Resource Explorer's {spec.step} run {run}"
                             + (f"; {spec.list_words}" if spec.list_words else "")),
                json_properties=props)
            qualified_name = f"SurveyReport::FileSystem::{fs_entity.slug}::{spec.step}::{run}"
            report_guid = self._find_element_guid(qualified_name, type_name="SurveyReport", qualified_name=True)
            reused = bool(report_guid)
            if not reused:
                report_guid = self._asset_maker.create_asset(body={
                    "class": "NewElementRequestBody", "parentGUID": fs_guid, "parentRelationshipTypeName": "ReportSubject",
                    "properties": {
                        "class": "AssetProperties", "typeName": "SurveyReport", "qualifiedName": qualified_name,
                        "displayName": f"{spec.step_name}: {fs_name}",
                        "description": f"{spec.step_name} findings for {fs_name}, step run {run} · surveyed by Resource Explorer",
                        "additionalProperties": {"step": spec.step, "surveyor": "Resource Explorer"}}})   # no annotation_count: a second finding on this report would make it stale
            held = self._held_annotation_names(report_guid) if reused else {}
            if held is None:
                raise EgeriaFileSystemSurveyorError(
                    "the report's annotations could not be read to the end, so nothing was created (unknown, never none)")
            stamp = f"{spec.step}::{run}"
            name = self._annotation_names([annotation], fs_entity.slug, stamp)[0]
            nothing_new = name in held
            if nothing_new:
                annotation_guid = held[name]
            else:
                made = self._create_annotations([annotation], report_guid, fs_entity.slug, stamp)
                annotation_guid = (made[0] if isinstance(made, list) and made else "") or ""
                if not annotation_guid:
                    # the shared publisher keeps going past a failed create and hands back no GUID: never "sent"
                    raise EgeriaFileSystemSurveyorError("Egeria did not confirm the request (no annotation GUID came back)")
            proof = {"report_guid": report_guid, "report_reused": reused, "annotation_guid": annotation_guid,
                     "nothing_new": nothing_new, "key": key, "summary": annotation.summary, "at": at}
        if registry:
            registry.record_step_run(fs_entity.slug, "fs_finding_rfa", f"{key}", entity_type="filesystem",
                                     source="egeria-published", executor="local", metrics=proof)
        return proof

    def signed_in_clients(self):
        """The clients `connect` opened, for a manager this surveyor does not hold itself: the same person, one sign-in."""
        self.connect()
        return self._clients_for_run

    def _metadata_expert_client(self):
        """The MetadataExpert for the paged read of a report's annotations."""
        if self._metadata_expert is None:
            from pyegeria import MetadataExpert

            self._metadata_expert = self._clients_for_run.of(MetadataExpert)
        return self._metadata_expert

    def get_survey_reports_by_guid(self, fs_guid: str) -> list[dict]:
        """All SurveyReports linked to this filesystem's asset GUID via the real
        ReportSubject relationship — regardless of which engine created them.
        Thin wrapper over the engine-agnostic reader shared with
        EgeriaDatabaseSurveyor/EgeriaPublisher (egeria_survey_reader.py)."""
        from resource_explorer.surveyors.egeria_survey_reader import get_survey_reports_by_guid

        self.connect()
        return get_survey_reports_by_guid(self._asset_maker, fs_guid)

    def get_annotations_by_report_guid(self, report_guid: str) -> list[dict]:
        """All annotations attached to a specific SurveyReport via the real
        ReportedAnnotation relationship. Thin wrapper over the engine-agnostic
        reader in egeria_survey_reader.py."""
        from resource_explorer.surveyors.egeria_survey_reader import get_annotations_by_report_guid

        self.connect()
        return get_annotations_by_report_guid(self._metadata_expert_client(), report_guid)

    def trigger_survey_by_guid(self, fs_guid: str) -> str:
        """Initiate Egeria's native FileDirectory survey using a stored GUID —
        the filesystem equivalent of EgeriaDatabaseSurveyor.trigger_survey_by_guid,
        added 2026-08-24 to close survey_definition_executor.py's Egeria-trigger
        stub for entity_type="filesystem" (see filesystem/survey_definition_
        adapter.py's other_engine_handlers registration).

        Use this when the filesystem is already cataloged in Egeria (fs_guid
        known) — Egeria surveys the already-cataloged FileFolder, it does not
        create one as a side effect (unlike catalog_and_survey() above).

        Confirmed live (2026-08-24) against a real Egeria instance via
        GovernanceOfficer.find_governance_definitions(search_string='survey-folder',
        metadata_element_type='GovernanceActionType'): the real, registered
        process is qualifiedName "FileSurvey::survey-folder" (double colon —
        NOT pyegeria's own AutomatedCuration.initiate_file_folder_survey()
        default of "FileSurveys:survey-folder", which is both a different
        prefix ("FileSurveys" vs "FileSurvey") and a single colon — the same
        class of pyegeria default-string bug already worked around for
        PostgreSQL in _initiate_native_survey below (OMAG-GENERIC-HANDLERS-
        400-013 "name is not recognized" is the failure mode if you rely on
        the default). Passed explicitly here rather than trusting the default.
        Its one required action target is named "fileToSurvey" (also
        confirmed live, from the GovernanceActionType's own supportedActionTarget
        specification), but initiate_file_folder_survey's own signature only
        takes a bare GUID — it builds that action-target wiring internally,
        not exposed as a parameter here.

        NOT yet exercised end-to-end against a real cataloged filesystem —
        this environment has zero filesystem resources registered to test
        against (confirmed: GET /api/filesystems/ returns []). The process/
        target-name discovery above is real and live-verified; the actual
        trigger call itself is not. Verify against a real cataloged
        filesystem before relying on this."""
        self.connect()
        try:
            engine_action_guid = self._automated_curation.initiate_file_folder_survey(
                file_folder_guid=fs_guid, survey_name="FileSurvey::survey-folder",
            )
            log.info(f"Egeria filesystem survey initiated: {engine_action_guid}")
            return engine_action_guid
        except Exception as exc:
            raise EgeriaFileSystemSurveyorError(
                f"Failed to initiate Egeria survey for fs_guid={fs_guid}: {exc}"
            ) from exc

    def close(self) -> None:
        """Close the Egeria clients this surveyor holds (their HTTP sessions). Best effort; safe to call twice."""
        for client in (self._automated_curation, self._metadata_expert, self._asset_maker, self._discovery):
            closer = getattr(client, "close_session", None)
            if callable(closer):
                try:
                    closer()
                except Exception:  # noqa: BLE001 -- closing never fails the caller
                    log.debug("closing an Egeria client failed", exc_info=True)
        self._automated_curation = self._metadata_expert = self._asset_maker = self._discovery = None
        self._clients_for_run = None

    def _create_data_file_asset(self, file_info: dict, canonical_path: str, fs_name: str, *,
                                fallback: bool = True) -> str:
        """Create a data file element in Egeria using template metadata values. `fallback=False` never falls back to the
        generic Data File template (whose element has another type and qualifiedName than the one asked for)."""
        ext = Path(file_info["file_path"]).suffix.lstrip(".").lower()
        fmt = file_info["format"]
        
        # Select correct template GUID
        if fmt == "CSV":
            template_guid = "13770f93-13c8-42be-9bb8-e0b1b1e52b1f" # CSV Data File template
        elif fmt == "Parquet":
            template_guid = "7f6cd744-79c3-4d25-a056-eeb1a91574c3" # Parquet Data File template
        elif fmt == "Excel":
            template_guid = "e4fabff5-2ba9-4050-9076-6ed917970b4c" # Spreadsheet Data File template
        else:
            template_guid = "66d8dda9-00cf-4e59-938c-4b0583596b1e" # Data File template (FilesTemplateType.DATA_FILE_TEMPLATE; ae3067c7 was never an Egeria template)
            
        body = {
            "class": "TemplateRequestBody",
            "templateGUID": template_guid,
            "isOwnAnchor": True,
            "placeholderPropertyValues": {
                "fileName": file_info["file_name"],
                "fileType": f"{fmt} File",
                "filePathName": canonical_path,
                # Template declares fileAddress (the endpoint address) and fileEncoding too
                # (PlaceholderProperty.java:629-642; DataAssetTemplateDefinition.java:324-340): without them the
                # element carries the literal "~{fileAddress}~". Encoding is not measured by the walk.
                "fileAddress": canonical_path,
                "fileEncoding": "unknown",
                "deployedImplementationType": f"{fmt} File",
                "fileExtension": ext or "none",     # an empty value is dropped and lands as a literal ~{fileExtension}~
                "fileSystemName": fs_name,
                "description": f"Scanned {fmt} data file on filesystem {fs_name}",
                "versionIdentifier": "1.0"
            }
        }
        try:
            return self._automated_curation.create_elem_from_template(body)
        except Exception as exc:
            if not fallback:
                raise
            log.warning(f"Failed to create asset using template {fmt}: {exc}. Trying fallback to generic File...")
            if template_guid != "66d8dda9-00cf-4e59-938c-4b0583596b1e":
                body["templateGUID"] = "66d8dda9-00cf-4e59-938c-4b0583596b1e"
                body["placeholderPropertyValues"]["fileType"] = "File"
                try:
                    return self._automated_curation.create_elem_from_template(body)
                except Exception as inner_exc:
                    log.warning(f"Generic File template fallback failed: {inner_exc}")
            raise

    def _create_annotations(
        self,
        annotations: list,
        report_guid: str,
        fs_slug: str,
        surveyed_at: str,
    ) -> None:
        """Push a list of local Annotation objects to Egeria.

        Delegates to the shared implementation — see annotation_props.py.
        Kept as a method because tests reach for it by name. `surveyed_at` is
        this run's own timestamp (this run's identity, part of the
        qualifiedName) — do not recompute it here."""
        from resource_explorer.surveyors.annotation_props import publish_annotations

        qualified_name_prefix = f"Annotation::FileSystem::{fs_slug}::{egeria_name_time(surveyed_at)}"
        return publish_annotations(
            self._discovery, lambda qn: self._find_element_guid(qn, qualified_name=True),
            annotations, report_guid, qualified_name_prefix,
        )

    def _build_annotation_props(self, ann, qualified_name: str) -> dict:
        """Delegates to the shared implementation — see annotation_props.py.

        Kept as a method because tests and call sites reach for it by name."""
        from resource_explorer.surveyors.annotation_props import build_annotation_props

        return build_annotation_props(ann, qualified_name)
    @staticmethod
    def _to_string_map(d: dict) -> dict[str, str]:
        """Delegates to the shared implementation — see annotation_props.py."""
        from resource_explorer.surveyors.annotation_props import to_string_map

        return to_string_map(d)
    def _find_element_guid(self, name: str, type_name: str | None = None, *, qualified_name: bool = False,
                           property_name: str = "pathName", where: dict[str, str] | None = None) -> str:
        """Return the GUID of an existing Egeria element by qualifiedName or by pathName, or '' if not found.

        '' is the callers' cue to create, so only a real miss returns it ("No elements found", or a typed
        not-found: `egeria_absence.is_absent`). A look-up that raised for any other reason, gave no answer, or
        found two elements could not be checked: `EgeriaFileSystemSurveyorError` says so and nothing is created.

        `qualified_name=True`: `name` IS a qualifiedName by construction, so the unique-name read. Otherwise
        `name` is a file system path, Egeria's `pathName` (DataAssetTemplateDefinition: the folder and data file
        templates set pathName to the path and resourceName to `<file system>:<path>`), read by a TYPED string
        search, exact (architect ruling 2026-10-22). Neither is the exact-value search, which timed out on a
        large repository (egeria_lookup.py)."""
        from resource_explorer.egeria_absence import lookup_could_not_be_made, lookup_exception_is_absent
        from resource_explorer.egeria_lookup import guid_by_exact_value, guid_by_qualified_name

        if not qualified_name and not type_name:
            raise ValueError("a pathName look-up is typed: pass type_name")
        try:
            if qualified_name:
                return guid_by_qualified_name(self._metadata_expert, name, type_name=type_name) or ""
            return guid_by_exact_value(self._metadata_expert, name, property_name=property_name,
                                       type_name=type_name, where=where) or ""
        except Exception as exc:
            if lookup_exception_is_absent(exc):
                return ""
            raise EgeriaFileSystemSurveyorError(lookup_could_not_be_made(name, exc)) from exc
