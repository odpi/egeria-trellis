"""A database server's engine and version: read from the database, and recorded on the server's entry in Egeria.

**Where it goes.** Egeria's SoftwareServer has a `versionIdentifier` (from `ReferenceableProperties`), its PostgreSQL server
template takes one, and Egeria's own JDBC cataloguer puts the product version in the same property of a database
(`JDBCIntegrationCatalogTargetProcessor.buildDatabaseProperties`). The engine is already there as
`deployedImplementationType`. Egeria has no property for a server's installed extensions, so they are not written there.

**What is replaced.** Publish makes the server with `versionIdentifier` "not recorded". That, an empty value and an earlier
version number are replaced by the one measured. Anything else is a person's words and is left as it is. The entry is read
first, so a version that is already right is not written again, and read back after.
"""
from __future__ import annotations

import json
import logging
import re

log = logging.getLogger(__name__)

NOT_RECORDED = "not recorded"
#: "PostgreSQL 16.4 (Debian 16.4-1.pgdg120+1) on aarch64-unknown-linux-gnu, compiled by gcc ..., 64-bit"
_VERSION = re.compile(r"^\s*(?P<engine>[A-Za-z][A-Za-z .+_-]*?)\s+v?(?P<version>\d[\w.]*)")
_NUMBER = re.compile(r"^[vV]?\d+(?:\.\d+)*(?:[a-z]+\d*)?$")


def parse_version(text: str) -> dict:
    """{engine, version, major_version} from the engine's own `version()` sentence; {} when it is not in that form. The rest of
    the sentence (the machine and the compiler) is not kept."""
    m = _VERSION.match(text or "")
    if not m:
        return {}
    version = m["version"].rstrip(".")
    return {"engine": m["engine"].strip(), "version": version, "major_version": int(re.match(r"\d+", version)[0])}


def latest_version(registry, slug: str) -> str:
    """The version the database's newest survey read, or ""."""
    survey = registry.get_latest_database_survey(slug)
    try:
        data = json.loads((survey or {}).get("survey_data") or "{}")
    except (TypeError, ValueError):
        return ""
    return str(((data.get("operations") or {}).get("server_version") or {}).get("version") or "")


def _held(maker, guid: str) -> str:
    element = maker.get_asset_by_guid(guid, output_format="JSON")
    if not isinstance(element, dict) or (element.get("elementHeader") or {}).get("guid") != guid:
        raise ValueError("Egeria's answer did not name the server")
    return str((element.get("properties") or {}).get("versionIdentifier") or "").strip()


def record_on_server(maker, server_guid: str, version: str) -> str:
    """Put `version` on the server's entry, and say what happened. Never raises: a version is not worth failing a publish."""
    if not version:
        return "server version not measured yet"
    try:
        held = _held(maker, server_guid)
        if held == version:
            return f"server version {version} already recorded"
        if held and held != NOT_RECORDED and not _NUMBER.match(held):
            return f"server version {version} not recorded: Egeria already says '{held[:60]}', which was left as it is"
        maker.update_asset(server_guid, {"class": "UpdateElementRequestBody", "mergeUpdate": True,
                                         "properties": {"class": "SoftwareServerProperties", "versionIdentifier": version}})
        now = _held(maker, server_guid)
    except Exception as exc:  # noqa: BLE001 -- said in the step's words; the next Publish tries again
        log.warning("the version of server %s was not recorded: %s", server_guid, exc)
        return f"server version not recorded ({type(exc).__name__})"
    return f"server version {version} recorded" if now == version else "server version sent, but not read back"
